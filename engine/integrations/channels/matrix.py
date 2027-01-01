"""
Matrix adapter of the remote channels (opt-in): talk to CarlEgid in a direct room on any Matrix homeserver.

Setup
  Create an account for CarlEgid on a homeserver (matrix.org or your own), get its access token (Element:
  Settings > Help & About > Access token) and paste homeserver URL + token in Settings > Integrations (the token
  can also come from the environment variable integrations.matrix.token_env_var). Then start a direct chat with
  that account WITHOUT end-to-end encryption (encrypted rooms cannot be read without a crypto library) and send
  it the one-time pairing code. Only that account in that room is answered.
  A homeserver with the OAuth 2.0 API (the Matrix Authentication Service) can instead be signed in from the same
  panel ("Sign in with the homeserver", CN-8 2026-12-01): its short-lived access token is then renewed by itself
  with a refresh token (engine/integrations/channels/matrix_oauth.py).

Network
  Client-server API over HTTPS, /sync long polling made BY CarlEgid (with a since token); nothing listens.
  While a pairing code is pending, invitations are accepted (the code decides who pairs); once paired, only the
  owner's invitations are.

Answers are plain text with the Markdown of the answer (Element shows it as is); images and files are uploaded
to the media repository and sent as m.image / m.file. The first sync after pairing skips the old history.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

import httpx

from engine.core.i18n import msg
from engine.integrations.channels.base import (
    ChannelAdapter, ChannelApiError, Inbound, InboundFile, PeerState, SecretStore,
)
from engine.integrations.channels.cards import OutgoingFile
from engine.integrations.channels.matrix_oauth import (
    DEFAULT_INTERVAL_S, DEVICE_GRANT, REFRESH_FILE_NAME, SLOW_DOWN_S, MatrixAuthError, OAuthClient, OAuthSession,
    check_client_uri, expiry, new_device_id,
)
from engine.core.platform.http_client import make_client
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

TOKEN_FILE_NAME = "matrix_access_token"
MESSAGE_LIMIT = 16000
MAX_FILE_BYTES = 20 * 1024 * 1024
SYNC_TIMEOUT_MS = 30000
WEB_ADDRESS = re.compile(r"^https?://[^\s\"'<>]+$")   # a sign-in address shown to the owner as a link
MXC = re.compile(r"^mxc://([A-Za-z0-9.:_-]+)/([A-Za-z0-9_-]+)$")
SYNC_FILTER = {"room": {"timeline": {"limit": 20, "types": ["m.room.message", "m.room.encrypted"]},
                        "state": {"types": ["m.room.member"]}, "ephemeral": {"types": []}},
               "presence": {"types": []}, "account_data": {"types": []}}


def _invalid_token() -> str:
    return msg("This does not look like a Matrix access token")


def normalize_homeserver(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not re.fullmatch(r"[A-Za-z0-9.-]+|[0-9A-Fa-f:]+", parts.hostname or ""):
        raise ValueError(msg("Write the address of the homeserver, e.g. https://matrix.org"))
    return url


def _body(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class MatrixApi:
    """The client-server API calls the adapter uses (httpx; the token never reaches the logs).

    With a renewer (an OAuth session, matrix_oauth.py) every call first asks it for a token that is not about to
    expire, and a 401 M_UNKNOWN_TOKEN is answered by one forced renewal and one retry of the same call."""

    def __init__(self, homeserver: str, token: str, transport: httpx.AsyncBaseTransport | None = None, timeout_s: float = 60):
        self._base = homeserver.rstrip("/")
        self._token = token
        self._used: list[str] = [token] if token else []
        self._renew: Callable[[str, bool], Awaitable[str]] | None = None
        self._client = make_client("stream", timeout=timeout_s, transport=transport,   # /sync long polling
                                   headers={"Authorization": f"Bearer {token}"})

    def set_renewer(self, renew: Callable[[str, bool], Awaitable[str]] | None) -> None:
        self._renew = renew

    def set_token(self, token: str) -> None:
        if token and token != self._token:
            self._token = token
            self._used = [*self._used[-7:], token]      # the last few, hidden from error texts (no growth over days)
            self._client.headers["Authorization"] = f"Bearer {token}"

    def _hide(self, text: str) -> str:
        for token in self._used:
            text = text.replace(token, "<token>")
        return text

    async def _send(self, method: str, path: str, timeout_s: float | None, kwargs: dict) -> httpx.Response:
        try:
            return await self._client.request(method, f"{self._base}{path}",
                                              timeout=timeout_s if timeout_s is not None else httpx.USE_CLIENT_DEFAULT,
                                              **kwargs)
        except httpx.HTTPError as exc:
            raise ChannelApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None

    async def call(self, method: str, path: str, timeout_s: float | None = None, **kwargs: Any) -> Any:
        if self._renew is not None:
            self.set_token(await self._renew(self._token, False))      # renewed before it expires
        used = self._token
        response = await self._send(method, path, timeout_s, kwargs)
        if response.status_code == 401 and self._renew is not None and \
                _body(response).get("errcode") == "M_UNKNOWN_TOKEN":
            fresh = await self._renew(used, True)                       # expired anyway: renewed once, sent again
            if fresh and fresh != used:
                self.set_token(fresh)
                response = await self._send(method, path, timeout_s, kwargs)
        if response.status_code >= 400:
            body = _body(response)
            detail = body.get("error") or body.get("errcode") or f"HTTP {response.status_code}"
            raise ChannelApiError(self._hide(str(detail)), response.status_code,
                                  fatal=body.get("errcode") in ("M_UNKNOWN_TOKEN", "M_MISSING_TOKEN"))
        return response

    async def whoami(self) -> dict:
        return (await self.call("GET", "/_matrix/client/v3/account/whoami")).json()

    async def sync(self, since: str, timeout_ms: int) -> dict:
        import json
        params = {"timeout": str(timeout_ms), "filter": json.dumps(SYNC_FILTER, separators=(",", ":"))}
        if since:
            params["since"] = since
        return (await self.call("GET", "/_matrix/client/v3/sync", params=params, timeout_s=timeout_ms / 1000 + 30)).json()

    async def join(self, room_id: str) -> None:
        await self.call("POST", f"/_matrix/client/v3/join/{quote(room_id, safe='')}", json={})

    async def send_event(self, room_id: str, content: dict) -> dict:
        path = f"/_matrix/client/v3/rooms/{quote(room_id, safe='')}/send/m.room.message/{uuid.uuid4().hex}"
        return (await self.call("PUT", path, json=content)).json()

    async def typing(self, room_id: str, user_id: str, on: bool = True) -> None:
        path = f"/_matrix/client/v3/rooms/{quote(room_id, safe='')}/typing/{quote(user_id, safe='')}"
        await self.call("PUT", path, json={"typing": on, "timeout": 30000} if on else {"typing": False})

    async def upload(self, name: str, data: bytes, mime: str) -> str:
        response = await self.call("POST", "/_matrix/media/v3/upload", params={"filename": name}, content=data,
                                   headers={"Content-Type": mime})
        return str(response.json().get("content_uri") or "")

    async def download(self, mxc: str, limit: int) -> bytes:
        match = MXC.match(mxc or "")
        if not match:
            raise ChannelApiError("invalid media address")
        server, media = match.groups()
        try:                                     # authenticated media (Matrix 1.11), then the legacy endpoint
            response = await self.call("GET", f"/_matrix/client/v1/media/download/{server}/{media}")
        except ChannelApiError as exc:
            if exc.status_code not in (400, 404, 405):
                raise
            response = await self.call("GET", f"/_matrix/media/v3/download/{server}/{media}")
        if len(response.content) > limit:
            raise ChannelApiError("file too large")
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()


class MatrixChannel(ChannelAdapter):
    name = "matrix"
    label = "Matrix"
    message_limit = MESSAGE_LIMIT
    supports_files = True
    supports_typing = True
    max_file_bytes = MAX_FILE_BYTES

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 api_factory: Callable[[str, str], MatrixApi] | None = None, clock: Callable[[], float] = time.time,
                 oauth_factory: Callable[[], OAuthClient] | None = None):
        super().__init__(services, runner, clock)
        self._api_factory = api_factory or (lambda homeserver, token: MatrixApi(homeserver, token))
        self.tokens = SecretStore(services.settings.paths.data_dir / "secrets", TOKEN_FILE_NAME,
                                  self.config.get("token_env_var") or "CARLEGID_MATRIX_TOKEN", None, _invalid_token)
        self.refresh_tokens = SecretStore(services.settings.paths.data_dir / "secrets", REFRESH_FILE_NAME, "",
                                          None, _invalid_token)
        self._oauth_factory: Callable[[], OAuthClient] = oauth_factory or OAuthClient
        self._sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep
        self._api: MatrixApi | None = None
        self._members: dict[str, int] = {}          # room -> joined members (from the sync summaries)
        self._session: OAuthSession | None = None   # the OAuth session of the running api (None: a pasted token)
        self._access_token = ""                     # the latest access token of that session
        self._renew_lock = asyncio.Lock()
        self._login: dict[str, Any] | None = None   # a device sign-in waiting for the owner's approval
        self._login_error = ""
        self._login_task: asyncio.Task | None = None

    def homeserver(self, state: PeerState | None = None) -> str:
        state = state or self.load_state()
        return str(state.options.get("homeserver") or self.config.get("homeserver") or "")

    def access_token(self, state: PeerState | None = None) -> str:
        """The token the channel uses: an OAuth session's own (renewed) file first, otherwise as before."""
        state = state or self.load_state()
        stored = self.tokens.stored() if OAuthSession.of(state.options) else ""
        return stored or self.tokens.token()

    def configured(self) -> bool:
        state = self.load_state()
        return bool(self.access_token(state) and self.homeserver(state))

    def setup_info(self, state: PeerState) -> dict[str, Any]:
        login = None
        if self._login is not None:
            login = {key: self._login[key] for key in ("user_code", "verification_uri", "verification_uri_complete",
                                                       "expires_at")}
        return {"secret_source": self.tokens.source(), "secret_env_var": self.tokens.env_var,
                "account_name": state.account_name, "options": {"homeserver": self.homeserver(state)},
                "auth": "oauth" if OAuthSession.of(state.options) else "token",
                "login": login, "login_error": self._login_error}

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        state = self.load_state()
        homeserver = normalize_homeserver(str(options.get("homeserver") or self.homeserver(state)))
        if str(options.get("login") or "") == "oauth" and not secret:
            return await self.start_login(homeserver)
        token = self.tokens.validate(secret or self.access_token(state))
        session = None if secret or homeserver != self.homeserver(state) else OAuthSession.of(state.options)
        api = self._api_factory(homeserver, token)
        if session is not None:                       # the stored OAuth session: renewed if it expired meanwhile
            self._session, self._access_token = session, token
            api.set_renewer(self.renew)
        try:
            me = await api.whoami()
        except ChannelApiError as exc:
            raise ValueError(msg("{channel} refused the credentials: {error}", channel=self.label, error=exc.description)) from None
        finally:
            await api.aclose()
        if secret:
            self.tokens.save(token)
        await self.stop()
        state = self.load_state()
        if session is None:
            await self._end_session(state)            # a pasted token replaces an OAuth session
        self.clear_peer(state)
        state.options = {**{k: v for k, v in state.options.items() if k != "oauth" or session is not None},
                         "homeserver": homeserver}
        state.account_name, state.last_error, state.cursor = str(me.get("user_id") or ""), "", ""
        state.paired_at, state.enabled = "", False
        self.save_state(state)
        self._login_error = ""
        return self.status()

    async def forget(self) -> None:
        await self._cancel_login()
        await self.unpair()
        await self._end_session(self.load_state())
        self.tokens.delete()
        state = self.load_state()
        state.options, state.account_name, state.cursor = {}, "", ""
        self.save_state(state)
        self._login_error = ""

    # ------------------------------------------------------------------ #
    # OAuth 2.0 sign-in and renewal (matrix_oauth.py)
    # ------------------------------------------------------------------ #

    async def start_login(self, homeserver: str) -> dict:
        """Starts a device sign-in: the status then carries the address and the code the owner approves."""
        client_uri = check_client_uri(str(self.config.get("oauth_client_uri") or ""))
        if not client_uri:
            raise ValueError(msg("Write in integrations.matrix.oauth_client_uri the https address of a page about "
                                 "CarlEgid (the homeserver shows it when you approve the sign-in), then try again."))
        await self._cancel_login()
        self._login_error = ""
        oauth = self._oauth_factory()
        try:
            metadata, stable = await oauth.metadata(homeserver)
            if not metadata.get("device_authorization_endpoint") or not metadata.get("registration_endpoint"):
                raise MatrixAuthError("no device sign-in", "unsupported")
            client_id = await oauth.register(metadata, client_uri)
            device_id = new_device_id()
            grant = await oauth.device_authorization(metadata, client_id, device_id, stable)
            if not WEB_ADDRESS.match(str(grant["verification_uri"])):
                raise MatrixAuthError("invalid verification address")
        except MatrixAuthError as exc:
            await oauth.aclose()
            if exc.code == "unsupported":
                raise ValueError(msg("{homeserver} does not offer the Matrix OAuth 2.0 sign-in: paste an access token "
                                     "instead.", homeserver=homeserver)) from None
            raise ValueError(msg("{channel} refused the credentials: {error}", channel=self.label,
                                 error=exc.description)) from None
        except BaseException:
            await oauth.aclose()
            raise
        session = OAuthSession(client_id, str(metadata["token_endpoint"]),
                               str(metadata.get("revocation_endpoint") or ""), device_id)
        try:
            lifetime = max(30.0, float(grant.get("expires_in") or 600))
        except (TypeError, ValueError):
            lifetime = 600.0
        complete = str(grant.get("verification_uri_complete") or "")
        self._login = {"user_code": str(grant["user_code"]), "verification_uri": str(grant["verification_uri"]),
                       "verification_uri_complete": complete if WEB_ADDRESS.match(complete) else "",
                       "expires_at": self._clock() + lifetime}
        self._login_task = asyncio.create_task(self._poll_login(oauth, homeserver, session, grant))
        return self.status()

    async def _poll_login(self, oauth: OAuthClient, homeserver: str, session: OAuthSession, grant: dict) -> None:
        try:
            interval = max(1.0, float(grant.get("interval") or DEFAULT_INTERVAL_S))
        except (TypeError, ValueError):
            interval = float(DEFAULT_INTERVAL_S)
        deadline = float((self._login or {}).get("expires_at") or 0)
        form = {"grant_type": DEVICE_GRANT, "device_code": str(grant["device_code"]), "client_id": session.client_id}
        try:
            while True:
                await self._sleep(interval)
                if self._clock() >= deadline:
                    self._end_login("expired_token")
                    return
                try:
                    tokens = await oauth.token(session.token_endpoint, form)
                except MatrixAuthError as exc:
                    if exc.code == "authorization_pending":
                        continue
                    if exc.code == "slow_down":
                        interval += SLOW_DOWN_S
                        continue
                    if exc.refused or (exc.status_code and exc.status_code < 500 and exc.status_code != 429):
                        self._end_login(exc.code or exc.description)
                        return
                    continue                    # the network, 429 or a 5xx: tried again until the code expires
                await self._finish_login(homeserver, session, tokens)
                self._end_login("")
                return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the sign-in task ends with a readable reason, never silently
            reason = oauth.scrub(exc.description if isinstance(exc, ChannelApiError) else f"{type(exc).__name__}: {exc}")
            logger.warning("Matrix sign-in not completed: %s", reason)
            self._end_login(reason)
        finally:
            await oauth.aclose()

    async def _finish_login(self, homeserver: str, session: OAuthSession, tokens: dict) -> None:
        access, refresh = str(tokens["access_token"]), str(tokens.get("refresh_token") or "")
        api = self._api_factory(homeserver, access)
        try:
            me = await api.whoami()
        finally:
            await api.aclose()
        await self.stop()
        await self._end_session(self.load_state())   # the previous session, if any, is signed out
        self.tokens.save(access)
        if refresh:
            self.refresh_tokens.save(refresh)
        session.expires_at = expiry(tokens, self._clock())
        state = self.load_state()
        self.clear_peer(state)
        state.options = {**{k: v for k, v in state.options.items() if k != "oauth"}, "homeserver": homeserver,
                         "oauth": session.as_option()}
        state.account_name, state.last_error, state.cursor = str(me.get("user_id") or ""), "", ""
        state.paired_at, state.enabled = "", False
        self.save_state(state)
        self._session, self._access_token = session, access

    def _end_login(self, reason: str) -> None:
        self._login = None
        self._login_error = msg("The sign-in was not completed ({reason}): start it again.", reason=reason) \
            if reason else ""

    async def _cancel_login(self) -> None:
        task, self._login_task = self._login_task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            await asyncio.wait([task], timeout=5)
        self._login = None

    async def _end_session(self, state: PeerState) -> None:
        """Signs out the stored OAuth session (revocation, best effort) and deletes its refresh token."""
        session, refresh = OAuthSession.of(state.options), self.refresh_tokens.stored()
        if session is not None and refresh:
            oauth = self._oauth_factory()
            try:
                await oauth.revoke(session, refresh)
            except MatrixAuthError as exc:
                logger.info("Matrix sign-out: the refresh token was not revoked: %s", exc.description)
            finally:
                await oauth.aclose()
        self.refresh_tokens.delete()
        self._session = None

    async def renew(self, used: str, force: bool) -> str:
        """The access token to use instead of `used`: renewed with the refresh token when it is about to expire
        (or, force, after the homeserver refused it). One renewal at a time; a caller that waited gets its result."""
        session = self._session
        if session is None:
            return used
        if not force and not session.due(self._clock()):
            return self._access_token or used
        async with self._renew_lock:
            session = self._session
            if self._access_token and self._access_token != used:
                return self._access_token                 # renewed by another call meanwhile
            if session is None or (not force and not session.due(self._clock())):
                return used
            refresh = self.refresh_tokens.stored()
            if not refresh:
                return used
            oauth = self._oauth_factory()
            try:
                tokens = await oauth.refresh(session, refresh)
            except MatrixAuthError as exc:
                if exc.refused:
                    raise ChannelApiError(msg("The Matrix session ended (the refresh token was refused): sign in "
                                              "again."), 401, fatal=True) from None
                raise ChannelApiError(f"token renewal failed: {exc.description}") from None
            finally:
                await oauth.aclose()
            access = str(tokens["access_token"])
            self.tokens.save(access)
            if tokens.get("refresh_token"):            # rotated: the old one is spent
                self.refresh_tokens.save(str(tokens["refresh_token"]))
            session.expires_at = expiry(tokens, self._clock())
            state = self.load_state()
            state.options = {**state.options, "oauth": session.as_option()}
            self.save_state(state)
            self._access_token = access
            logger.info("Matrix channel: access token renewed")
            return access

    async def stop(self) -> None:
        await self._cancel_login()
        await super().stop()

    async def open(self) -> None:
        state = self.load_state()
        self._session = OAuthSession.of(state.options)
        self._access_token = self.access_token(state)
        self._api = self._api_factory(self.homeserver(state), self._access_token)
        if self._session is not None:
            self._api.set_renewer(self.renew)

    async def close(self) -> None:
        if self._api is not None:
            await self._api.aclose()
            self._api = None

    async def fetch(self, state: PeerState) -> list:
        """One /sync: invitations handled here; returns the new messages as (room, event) pairs."""
        first = not state.cursor
        body = await self._api.sync(state.cursor, 0 if first else int(self.config.get("sync_timeout_ms", SYNC_TIMEOUT_MS)))
        rooms = body.get("rooms") or {}
        own = state.account_name
        for room_id, invite in (rooms.get("invite") or {}).items():
            inviter = next((e.get("sender") for e in (invite.get("invite_state") or {}).get("events") or []
                            if e.get("type") == "m.room.member" and e.get("state_key") == own), None)
            if self.pairing_pending(state) or (state.paired and inviter == state.peer_id):
                try:
                    await self._api.join(room_id)
                except ChannelApiError as exc:
                    logger.info("Matrix channel: invitation not accepted: %s", exc.description)
        events = []
        for room_id, room in (rooms.get("join") or {}).items():
            members = (room.get("summary") or {}).get("m.joined_member_count")
            if members is not None:
                self._members[room_id] = int(members)
            if first:
                continue                                  # the history before CarlEgid started listening is skipped
            for event in (room.get("timeline") or {}).get("events") or []:
                if event.get("sender") != own:
                    events.append((room_id, event))
        state = self.load_state()
        state.cursor = str(body.get("next_batch") or state.cursor)
        self.save_state(state)
        return events

    async def process_update(self, update: tuple[str, dict]) -> None:
        room_id, event = update
        content = event.get("content") or {}
        state = self.load_state()
        if event.get("type") == "m.room.encrypted":
            if state.paired and event.get("sender") == state.peer_id and room_id == state.address:
                await self.send_text(room_id, msg("This room is end-to-end encrypted and CarlEgid cannot read it: "
                                                  "start a direct chat without encryption."))
            return
        msgtype = content.get("msgtype")
        files = []
        if msgtype in ("m.image", "m.audio", "m.file", "m.video") and content.get("url"):
            info = content.get("info") or {}
            default_mime = {"m.image": "image/jpeg", "m.audio": "audio/ogg"}.get(msgtype, "application/octet-stream")
            files.append(InboundFile(str(content.get("body") or "matrix-file")[:120], str(info.get("mimetype") or default_mime),
                                     self._downloader(str(content["url"])), int(info.get("size") or 0)))
        text = str(content.get("body") or "") if msgtype in ("m.text", "m.notice") else ""
        inbound = Inbound(sender_id=str(event.get("sender") or ""), address=room_id, text=text,
                          sender_name=str(event.get("sender") or ""),
                          direct=self._members.get(room_id, 2) <= 2, files=files, raw=event)
        await self.accept(inbound, state)

    def _downloader(self, mxc: str):
        async def fetch() -> bytes:
            return await self._api.download(mxc, self.max_file_bytes)
        return fetch

    async def typing(self, address: Any) -> None:
        await self._api.typing(address, self.load_state().account_name)

    async def send_text(self, address: Any, text: str) -> None:
        await self._api.send_event(address, {"msgtype": "m.text", "body": text})

    async def send_file(self, address: Any, file: OutgoingFile, caption: str = "") -> None:
        data = file.path.read_bytes()
        uri = await self._api.upload(file.name, data, file.mime)
        msgtype = "m.image" if file.is_image else "m.audio" if file.mime.startswith("audio/") else \
            "m.video" if file.mime.startswith("video/") else "m.file"
        await self._api.send_event(address, {"msgtype": msgtype, "body": file.name, "url": uri,
                                             "info": {"mimetype": file.mime, "size": file.size}})
