"""
Matrix adapter of the remote channels (opt-in): talk to CarlEgid in a direct room on any Matrix homeserver.

Setup
  Create an account for CarlEgid on a homeserver (matrix.org or your own), get its access token (Element:
  Settings > Help & About > Access token) and paste homeserver URL + token in Settings > Integrations (the token
  can also come from the environment variable integrations.matrix.token_env_var). Then start a direct chat with
  that account WITHOUT end-to-end encryption (encrypted rooms cannot be read without a crypto library) and send
  it the one-time pairing code. Only that account in that room is answered.

Network
  Client-server API over HTTPS, /sync long polling made BY CarlEgid (with a since token); nothing listens.
  While a pairing code is pending, invitations are accepted (the code decides who pairs); once paired, only the
  owner's invitations are.

Answers are plain text with the Markdown of the answer (Element shows it as is); images and files are uploaded
to the media repository and sent as m.image / m.file. The first sync after pairing skips the old history.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote, urlsplit

import httpx

from engine.core.i18n import msg
from engine.integrations.channels.base import (
    ChannelAdapter, ChannelApiError, Inbound, InboundFile, PeerState, SecretStore,
)
from engine.integrations.channels.cards import OutgoingFile
from engine.core.platform.http_client import make_client
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

TOKEN_FILE_NAME = "matrix_access_token"
MESSAGE_LIMIT = 16000
MAX_FILE_BYTES = 20 * 1024 * 1024
SYNC_TIMEOUT_MS = 30000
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


class MatrixApi:
    """The client-server API calls the adapter uses (httpx; the token never reaches the logs)."""

    def __init__(self, homeserver: str, token: str, transport: httpx.AsyncBaseTransport | None = None, timeout_s: float = 60):
        self._base = homeserver.rstrip("/")
        self._token = token
        self._client = make_client("stream", timeout=timeout_s, transport=transport,   # /sync long polling
                                   headers={"Authorization": f"Bearer {token}"})

    def _hide(self, text: str) -> str:
        return text.replace(self._token, "<token>") if self._token else text

    async def call(self, method: str, path: str, timeout_s: float | None = None, **kwargs: Any) -> Any:
        try:
            response = await self._client.request(method, f"{self._base}{path}",
                                                  timeout=timeout_s if timeout_s is not None else httpx.USE_CLIENT_DEFAULT,
                                                  **kwargs)
        except httpx.HTTPError as exc:
            raise ChannelApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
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
                 api_factory: Callable[[str, str], MatrixApi] | None = None, clock: Callable[[], float] = time.time):
        super().__init__(services, runner, clock)
        self._api_factory = api_factory or (lambda homeserver, token: MatrixApi(homeserver, token))
        self.tokens = SecretStore(services.settings.paths.data_dir / "secrets", TOKEN_FILE_NAME,
                                  self.config.get("token_env_var") or "CARLEGID_MATRIX_TOKEN", None, _invalid_token)
        self._api: MatrixApi | None = None
        self._members: dict[str, int] = {}          # room -> joined members (from the sync summaries)

    def homeserver(self, state: PeerState | None = None) -> str:
        state = state or self.load_state()
        return str(state.options.get("homeserver") or self.config.get("homeserver") or "")

    def configured(self) -> bool:
        return bool(self.tokens.token() and self.homeserver())

    def setup_info(self, state: PeerState) -> dict[str, Any]:
        return {"secret_source": self.tokens.source(), "secret_env_var": self.tokens.env_var,
                "account_name": state.account_name, "options": {"homeserver": self.homeserver(state)}}

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        state = self.load_state()
        homeserver = normalize_homeserver(str(options.get("homeserver") or self.homeserver(state)))
        token = self.tokens.validate(secret or self.tokens.token())
        api = self._api_factory(homeserver, token)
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
        self.clear_peer(state)
        state.options = {**state.options, "homeserver": homeserver}
        state.account_name, state.last_error, state.cursor = str(me.get("user_id") or ""), "", ""
        state.paired_at, state.enabled = "", False
        self.save_state(state)
        return self.status()

    async def forget(self) -> None:
        await self.unpair()
        self.tokens.delete()
        state = self.load_state()
        state.options, state.account_name, state.cursor = {}, "", ""
        self.save_state(state)

    async def open(self) -> None:
        self._api = self._api_factory(self.homeserver(), self.tokens.token())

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
