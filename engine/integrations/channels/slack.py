"""
Slack adapter of the remote channels (opt-in): CarlEgid as a Slack app of the owner's workspace.

Setup
  Create an app at https://api.slack.com/apps, add a bot user with the scopes chat:write, im:history, im:read,
  channels:history (and groups:history for private channels), files:write, files:read; install it and paste the
  Bot User OAuth Token (xoxb-...) in Settings > Integrations (or set integrations.slack.token_env_var). Send the
  one-time pairing code to the bot in a DIRECT message: that account becomes the owner.

Network (nothing listens)
  Socket Mode when the official slack_sdk package is installed (OPTIONAL) and an app-level token (xapp-..., scope
  connections:write) is set in integrations.slack.app_token_env_var or data/secrets/slack_app_token: a websocket
  OPENED BY CarlEgid. Otherwise polling: conversations.history of the bot's direct chats and of the channels listed
  in the options (integrations.slack.poll_interval_s). HTTPS calls to slack.com only.

Tasks
  "@CarlEgid <task>" (the bot's mention, read as tasks.mention) in a listed channel, or any message of a dedicated
  channel, from an allow-listed sender starts an agent task (agent_tasks.py); its progress and report go to the
  message's thread, its files are uploaded there. Approvals are asked in the owner's direct chat.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

import httpx

from engine.core.i18n import msg
from engine.integrations.channels.base import ChannelAdapter, ChannelApiError, Inbound, InboundFile, PeerState, SecretStore
from engine.integrations.channels.cards import OutgoingFile
from engine.integrations.channels.web_api import ServiceApi
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

API_BASE = "https://slack.com/api"
TOKEN_FILE_NAME = "slack_bot_token"
APP_TOKEN_FILE_NAME = "slack_app_token"
TOKEN_PATTERN = re.compile(r"^xoxb-[A-Za-z0-9-]{10,}$")
APP_TOKEN_PATTERN = re.compile(r"^xapp-[A-Za-z0-9-]{10,}$")
FILE_HOSTS = ("files.slack.com",)
MESSAGE_LIMIT = 4000
FATAL_ERRORS = {"invalid_auth", "not_authed", "account_inactive", "token_revoked", "token_expired"}
HISTORY_LIMIT = 50
SEEN_KEPT = 200

# Socket Mode: a factory (app token, bot token, on_event) -> a client with async connect() and close()
SocketFactory = Callable[[str, str, Callable[[dict], Awaitable[None]]], Awaitable[Any]]


def _invalid_token() -> str:
    return msg("This does not look like a Slack bot token (api.slack.com/apps > your app > OAuth & Permissions: xoxb-...)")


async def sdk_socket(app_token: str, bot_token: str, on_event: Callable[[dict], Awaitable[None]]) -> Any:
    """A Socket Mode client of the official SDK (slack_sdk, optional): every events_api envelope acknowledged."""
    from slack_sdk.socket_mode.response import SocketModeResponse
    from slack_sdk.socket_mode.websockets import SocketModeClient
    from slack_sdk.web.async_client import AsyncWebClient

    client = SocketModeClient(app_token=app_token, web_client=AsyncWebClient(token=bot_token))

    async def listener(socket: Any, request: Any) -> None:
        await socket.send_socket_mode_response(SocketModeResponse(envelope_id=request.envelope_id))
        if request.type == "events_api":
            await on_event(dict((request.payload or {}).get("event") or {}))

    client.socket_mode_request_listeners.append(listener)
    return client


def sdk_installed() -> bool:
    try:
        import slack_sdk  # noqa: F401
    except ImportError:
        return False
    return True


# --------------------------------------------------------------------------- #
# Web API
# --------------------------------------------------------------------------- #

class SlackApi(ServiceApi):
    """The Web API methods the adapter uses (Slack answers HTTP 200 with ok false on errors)."""

    def __init__(self, token: str, api_base: str = API_BASE, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(token, api_base, {"Authorization": f"Bearer {token}"}, transport)

    @staticmethod
    def checked(body: Any) -> dict:
        body = body if isinstance(body, dict) else {}
        if not body.get("ok"):
            error = str(body.get("error") or "unknown_error")
            raise ChannelApiError(error, 401 if error in FATAL_ERRORS else 0, fatal=error in FATAL_ERRORS)
        return body

    async def call(self, method: str, **payload: Any) -> dict:
        return self.checked(await self.json("POST", f"/{method}", json={k: v for k, v in payload.items() if v is not None},
                                            headers={"Content-Type": "application/json; charset=utf-8"}))

    async def read(self, method: str, **params: Any) -> dict:
        return self.checked(await self.json("GET", f"/{method}", params=params))

    async def history(self, channel: str, oldest: str) -> list[dict]:
        body = await self.read("conversations.history", channel=channel, oldest=oldest, limit=HISTORY_LIMIT)
        return [m for m in body.get("messages") or [] if isinstance(m, dict)]

    async def direct_chats(self) -> list[str]:
        body = await self.read("conversations.list", types="im", limit=100)
        return [str(c.get("id")) for c in body.get("channels") or [] if isinstance(c, dict) and c.get("id")]

    async def upload(self, channel: str, thread_ts: str | None, name: str, data: bytes, caption: str = "") -> None:
        """files.getUploadURLExternal -> the bytes -> files.completeUploadExternal (Slack's upload flow)."""
        ticket = await self.read("files.getUploadURLExternal", filename=name, length=len(data))
        await self.request("POST", str(ticket["upload_url"]), content=data, attempts=1)
        await self.call("files.completeUploadExternal", files=[{"id": ticket["file_id"], "title": name}],
                        channel_id=channel, thread_ts=thread_ts, initial_comment=caption or None)


def split_address(address: Any) -> tuple[str, str | None]:
    """"C123/1700000000.000100" -> the channel and the thread; a direct chat has no thread."""
    channel, _, thread = str(address or "").partition("/")
    return channel, thread or None


# --------------------------------------------------------------------------- #
# The adapter
# --------------------------------------------------------------------------- #

class SlackChannel(ChannelAdapter):
    name = "slack"
    label = "Slack"
    message_limit = MESSAGE_LIMIT
    supports_files = True
    supports_edit = True

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 api_factory: Callable[[str], SlackApi] | None = None, socket_factory: SocketFactory | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep):
        super().__init__(services, runner, clock)
        self._api_factory = api_factory or (lambda token: SlackApi(token))
        self._socket_factory = socket_factory
        self._sleep = sleep
        secrets_dir = services.settings.paths.data_dir / "secrets"
        self.tokens = SecretStore(secrets_dir, TOKEN_FILE_NAME, self.config.get("token_env_var") or "CARLEGID_SLACK_TOKEN",
                                  TOKEN_PATTERN, _invalid_token)
        self.app_tokens = SecretStore(secrets_dir, APP_TOKEN_FILE_NAME,
                                      self.config.get("app_token_env_var") or "CARLEGID_SLACK_APP_TOKEN", APP_TOKEN_PATTERN)
        self._api: SlackApi | None = None
        self._socket: Any = None
        self._events: asyncio.Queue | None = None
        self._since = ""
        self._seen: list[str] = []

    def configured(self) -> bool:
        return bool(self.tokens.token())

    def socket_mode(self) -> bool:
        """Socket Mode needs the app-level token and the SDK (or a socket given by a test)."""
        return bool(self.app_tokens.token()) and (self._socket_factory is not None or sdk_installed())

    def setup_info(self, state: PeerState) -> dict[str, Any]:
        return {"secret_source": self.tokens.source(), "secret_env_var": self.tokens.env_var,
                "account_name": state.account_name, "options": {"channels": ", ".join(self.watched(state))},
                "transport": "socket_mode" if self.socket_mode() else "polling",
                "doctor_notice": msg("Socket Mode is off: the slack_sdk package is missing, so CarlEgid polls "
                                     "(pip install slack_sdk for instant messages).")
                if self.app_tokens.token() and not self.socket_mode() else ""}

    def watched(self, state: PeerState) -> list[str]:
        return [str(c) for c in (state.options or {}).get("channels") or [] if str(c).strip()]

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        state = self.load_state()
        token = self.tokens.validate(secret) if secret else self.tokens.token()
        if not token:
            self.tokens.validate("")
        api = self._api_factory(token)
        try:
            me = await api.call("auth.test")
        except ChannelApiError as exc:
            raise ValueError(msg("{channel} refused the credentials: {error}", channel=self.label, error=exc.description)) from None
        finally:
            await api.aclose()
        if secret:
            self.tokens.save(token)
        channels = [c for c in re.split(r"[,\s]+", str(options.get("channels") or "")) if re.fullmatch(r"[CG][A-Z0-9]{6,}", c)]
        state.account_name, state.last_error = str(me.get("user") or ""), ""
        state.options = {**(state.options or {}), "bot_user_id": str(me.get("user_id") or ""),
                         "team": str(me.get("team") or ""), "channels": channels}
        self.save_state(state)
        return self.status()

    async def forget(self) -> None:
        await self.unpair()
        self.tokens.delete()

    # ------------------------------------------------------------------ #
    # Life cycle and receiving
    # ------------------------------------------------------------------ #

    async def open(self) -> None:
        self._api = self._api_factory(self.tokens.token())
        self._since = f"{self._clock():.6f}"          # polling: only what arrives from now on
        self._events = asyncio.Queue()

    async def close(self) -> None:
        if self._socket is not None:
            try:
                await self._socket.close()
            except Exception as exc:
                logger.debug("Slack socket not closed cleanly: %s", exc)
            self._socket = None
        if self._api is not None:
            await self._api.aclose()
            self._api = None

    async def _socket_event(self, event: dict) -> None:
        if self._events is not None:
            self._events.put_nowait(event)

    async def fetch(self, state: PeerState) -> list:
        if self.socket_mode():
            if self._socket is None:
                factory = self._socket_factory or sdk_socket
                self._socket = await factory(self.app_tokens.token(), self.tokens.token(), self._socket_event)
                await self._socket.connect()
            return [await self._events.get()]
        await self._sleep(float(self.config.get("poll_interval_s") or 20))
        return await self._poll(state)

    async def _poll(self, state: PeerState) -> list[dict]:
        cursors = json.loads(state.cursor) if state.cursor.startswith("{") else {}
        found = []
        for channel in dict.fromkeys([*await self._api.direct_chats(), *self.watched(state)]):
            oldest = cursors.get(channel) or self._since
            messages = sorted(await self._api.history(channel, oldest), key=lambda m: float(m.get("ts") or 0))
            for message in messages:
                found.append({**message, "channel": channel,
                              "channel_type": "im" if channel.startswith("D") else "channel"})
            if messages:
                cursors[channel] = str(messages[-1].get("ts") or oldest)
        if found:
            state = self.load_state()
            state.cursor = json.dumps(cursors)
            self.save_state(state)
        return found

    async def process_update(self, event: dict) -> None:
        if event.get("type") not in ("message", "app_mention", None) or event.get("subtype") not in (None, "file_share"):
            return                                    # edits, joins, deletions...
        stamp = str(event.get("ts") or "")
        if stamp in self._seen:                       # "message" and "app_mention" of the same post
            return
        self._seen = (self._seen + [stamp])[-SEEN_KEPT:]
        state = self.load_state()
        bot = str((state.options or {}).get("bot_user_id") or "")
        text = str(event.get("text") or "")
        if bot:
            text = text.replace(f"<@{bot}>", self.tasks().mention)
        channel = str(event.get("channel") or "")
        direct = event.get("channel_type") == "im" or channel.startswith("D")
        thread = str(event.get("thread_ts") or stamp)
        files = [InboundFile(str(f.get("name") or "slack-file"), str(f.get("mimetype") or "application/octet-stream"),
                             self._downloader(str(f.get("url_private_download") or f.get("url_private") or "")),
                             int(f.get("size") or 0))
                 for f in event.get("files") or [] if isinstance(f, dict)]
        await self.accept(Inbound(sender_id=str(event.get("user") or ""), address=channel if direct else f"{channel}/{thread}",
                                  text=text, sender_name=str(event.get("user") or ""), direct=direct,
                                  from_bot=bool(event.get("bot_id")) or (bool(bot) and event.get("user") == bot),
                                  files=files, raw=event), state)

    def _downloader(self, url: str):
        async def fetch() -> bytes:
            return await self._api.download(url, FILE_HOSTS, self.max_file_bytes)
        return fetch

    # ------------------------------------------------------------------ #
    # Sending (threads, edits, files)
    # ------------------------------------------------------------------ #

    async def send_text(self, address: Any, text: str) -> None:
        await self.send_status(address, text)

    async def send_status(self, address: Any, text: str) -> Any:
        channel, thread = split_address(address)
        body = await self._api.call("chat.postMessage", channel=channel, text=text, thread_ts=thread,
                                    unfurl_links=False)
        return str(body.get("ts") or "") or None

    async def edit_status(self, address: Any, handle: Any, text: str) -> None:
        channel, _ = split_address(address)
        await self._api.call("chat.update", channel=channel, ts=handle, text=text[:MESSAGE_LIMIT])

    async def send_file(self, address: Any, file: OutgoingFile, caption: str = "") -> None:
        channel, thread = split_address(address)
        await self._api.upload(channel, thread, file.name, file.path.read_bytes(), caption)
