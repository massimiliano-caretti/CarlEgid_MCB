"""
Discord adapter of the remote channels (opt-in): talk to CarlEgid in a direct message with your own Discord bot.

Setup
  Create an application at https://discord.com/developers/applications, add a Bot, copy its token and paste it
  in Settings > Integrations (or set the environment variable integrations.discord.token_env_var). Invite the bot
  to a server you are in (so that you can write to it), then send it the one-time pairing code in a DIRECT
  message. Only that account, in that direct chat, is answered; server channels are ignored.

Network
  The official Gateway: a websocket OPENED BY CarlEgid to gateway.discord.gg (identify with the DIRECT_MESSAGES
  intent only, heartbeats, reconnect with backoff), plus HTTPS REST calls to discord.com/api. Nothing listens.

Answers are Discord Markdown (Discord renders it), split under the 2000-character limit; images and files of the
answer are uploaded as attachments. Attachments of the owner are downloaded only from Discord's CDN.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from engine.core.i18n import msg
from engine.integrations.channels.base import (
    ChannelAdapter, ChannelApiError, Inbound, InboundFile, PeerState, SecretStore,
)
from engine.integrations.channels.cards import OutgoingFile
from engine.core.platform.http_client import make_client, retry_safe
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

API_BASE = "https://discord.com/api/v10"
GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"
INTENT_DIRECT_MESSAGES = 1 << 12                 # message content of DMs needs no privileged intent
TOKEN_FILE_NAME = "discord_bot_token"
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{20,}$")
MESSAGE_LIMIT = 2000
MARKDOWN_CHUNK_CHARS = 1800
# Upload limit of a bot without boosts: 10 -> 20 MiB on 2026-09-03 (CN-8 2026-10-29:
# https://docs.discord.com/developers/change-log "Default file upload limit increased", reference#uploading-files)
MAX_FILE_BYTES = 20 * 1024 * 1024
CDN_HOSTS = ("cdn.discordapp.com", "media.discordapp.net")
FATAL_CLOSE_CODES = {4004, 4010, 4011, 4012, 4013, 4014}   # auth failed, bad shard, bad / disallowed intents

# A websocket connection: async send(str), async recv() -> str, async close()
ConnectionFactory = Callable[[str], Awaitable[Any]]


async def default_connect(url: str) -> Any:
    from websockets.asyncio.client import connect
    return await connect(url, max_size=4 * 1024 * 1024, open_timeout=20)


def _invalid_token() -> str:
    return msg("This does not look like a Discord bot token (Developer Portal > your application > Bot > Reset Token)")


class DiscordApi:
    """The REST calls the adapter uses (httpx; the token never reaches the logs)."""

    def __init__(self, token: str, api_base: str = API_BASE, transport: httpx.AsyncBaseTransport | None = None,
                 timeout_s: float = 30):
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._client = make_client("online", timeout=timeout_s, transport=transport,
                                   headers={"Authorization": f"Bot {token}",
                                            "User-Agent": "DiscordBot (https://github.com, 1.0) CarlEgid"})

    def _hide(self, text: str) -> str:
        return text.replace(self._token, "<token>") if self._token else text

    async def call(self, method: str, path: str, **kwargs: Any) -> Any:
        async def send() -> httpx.Response:
            return await self._client.request(method, f"{self._api_base}{path}", **kwargs)

        try:          # rate limited (429): once more after its Retry-After, when that is at most 10 s (AR-20 policy)
            response = await retry_safe(send, method=method, attempts=2, cap_s=10.0)
        except httpx.HTTPError as exc:
            raise ChannelApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None
        if response.status_code >= 400:
            try:
                detail = response.json().get("message") or f"HTTP {response.status_code}"
            except ValueError:
                detail = f"HTTP {response.status_code}"
            raise ChannelApiError(self._hide(str(detail)), response.status_code, fatal=response.status_code == 401)
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    async def me(self) -> dict:
        return await self.call("GET", "/users/@me")

    async def send_message(self, channel_id: str, content: str) -> dict:
        return await self.call("POST", f"/channels/{channel_id}/messages",
                               json={"content": content, "allowed_mentions": {"parse": []}})

    async def typing(self, channel_id: str) -> None:
        await self.call("POST", f"/channels/{channel_id}/typing")

    async def send_file(self, channel_id: str, name: str, data: bytes, mime: str, content: str = "") -> dict:
        payload = {"content": content[:MESSAGE_LIMIT], "allowed_mentions": {"parse": []},
                   "attachments": [{"id": 0, "filename": name}]}
        return await self.call("POST", f"/channels/{channel_id}/messages",
                               data={"payload_json": json.dumps(payload)}, files={"files[0]": (name, data, mime)})

    async def download(self, url: str, limit: int) -> bytes:
        parts = urlsplit(url or "")
        if parts.scheme != "https" or parts.hostname not in CDN_HOSTS:
            raise ChannelApiError("attachment not on the Discord CDN")
        try:
            response = await self._client.get(url, headers={"Authorization": ""})
        except httpx.HTTPError as exc:
            raise ChannelApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None
        if response.status_code != 200 or len(response.content) > limit:
            raise ChannelApiError(f"download failed (HTTP {response.status_code})", response.status_code)
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()


class DiscordGateway:
    """One Gateway session: hello -> identify -> heartbeats; yields the MESSAGE_CREATE events."""

    def __init__(self, connect: ConnectionFactory, token: str, intents: int = INTENT_DIRECT_MESSAGES):
        self._connect = connect
        self._token = token
        self._intents = intents
        self._ws: Any = None
        self._sequence: int | None = None
        self._heartbeat: asyncio.Task | None = None
        self.user: dict = {}

    async def open(self, url: str = GATEWAY_URL) -> None:
        self._ws = await self._connect(url)
        hello = json.loads(await self._ws.recv())
        if hello.get("op") != 10:
            raise ChannelApiError("unexpected first Gateway message")
        interval = float((hello.get("d") or {}).get("heartbeat_interval", 41250)) / 1000
        self._heartbeat = asyncio.create_task(self._beat(interval))
        await self._send({"op": 2, "d": {"token": self._token, "intents": self._intents,
                                         "properties": {"os": "linux", "browser": "carlegid", "device": "carlegid"}}})

    async def _send(self, payload: dict) -> None:
        await self._ws.send(json.dumps(payload))

    async def _beat(self, interval: float) -> None:
        await asyncio.sleep(interval * random.random())          # jitter, as the Gateway asks
        while True:
            try:
                await self._send({"op": 1, "d": self._sequence})
            except Exception:
                return
            await asyncio.sleep(interval)

    async def next_messages(self) -> list[dict]:
        """Blocks until at least one MESSAGE_CREATE arrives; raises ChannelApiError when the session ends."""
        while True:
            try:
                raw = await self._ws.recv()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                code = getattr(getattr(exc, "rcvd", None), "code", 0) or getattr(exc, "code", 0) or 0
                raise ChannelApiError(f"Gateway closed ({code or type(exc).__name__})", int(code or 0),
                                      fatal=int(code or 0) in FATAL_CLOSE_CODES) from None
            payload = json.loads(raw)
            op = payload.get("op")
            if payload.get("s") is not None:
                self._sequence = payload["s"]
            if op == 0:
                kind, data = payload.get("t"), payload.get("d") or {}
                if kind == "READY":
                    self.user = data.get("user") or {}
                elif kind == "MESSAGE_CREATE":
                    return [data]
            elif op == 1:
                await self._send({"op": 1, "d": self._sequence})
            elif op in (7, 9):                                   # reconnect requested / invalid session
                raise ChannelApiError("Gateway asked to reconnect")

    async def close(self) -> None:
        if self._heartbeat is not None:
            self._heartbeat.cancel()
            self._heartbeat = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None


class DiscordChannel(ChannelAdapter):
    name = "discord"
    label = "Discord"
    message_limit = MESSAGE_LIMIT
    supports_files = True
    supports_typing = True
    max_file_bytes = MAX_FILE_BYTES

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 api_factory: Callable[[str], DiscordApi] | None = None, connect: ConnectionFactory | None = None,
                 clock: Callable[[], float] = time.time):
        super().__init__(services, runner, clock)
        self._api_factory = api_factory or (lambda token: DiscordApi(token))
        self._connect = connect or default_connect
        self.tokens = SecretStore(services.settings.paths.data_dir / "secrets", TOKEN_FILE_NAME,
                                  self.config.get("token_env_var") or "CARLEGID_DISCORD_TOKEN", TOKEN_PATTERN, _invalid_token)
        self._api: DiscordApi | None = None
        self._gateway: DiscordGateway | None = None

    def availability(self) -> tuple[bool, str]:
        if self._connect is default_connect:
            try:
                import websockets  # noqa: F401
            except ImportError:
                return False, "websockets_missing"
        return True, ""

    def configured(self) -> bool:
        return bool(self.tokens.token())

    def setup_info(self, state: PeerState) -> dict[str, Any]:
        return {"secret_source": self.tokens.source(), "secret_env_var": self.tokens.env_var,
                "account_name": state.account_name}

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        token = self.tokens.validate(secret or "")
        api = self._api_factory(token)
        try:
            me = await api.me()
        except ChannelApiError as exc:
            raise ValueError(msg("{channel} refused the credentials: {error}", channel=self.label, error=exc.description)) from None
        finally:
            await api.aclose()
        self.tokens.save(token)
        await self.stop()
        state = self.load_state()
        self.clear_peer(state)
        state.account_name, state.last_error = str(me.get("username") or ""), ""
        state.paired_at, state.enabled, state.cursor = "", False, ""
        self.save_state(state)
        return self.status()

    async def forget(self) -> None:
        await self.unpair()
        self.tokens.delete()

    async def open(self) -> None:
        self._api = self._api_factory(self.tokens.token())

    async def close(self) -> None:
        await self._drop_gateway()
        if self._api is not None:
            await self._api.aclose()
            self._api = None

    async def _drop_gateway(self) -> None:
        if self._gateway is not None:
            await self._gateway.close()
            self._gateway = None

    async def fetch(self, state: PeerState) -> list:
        try:
            if self._gateway is None:
                gateway = DiscordGateway(self._connect, self.tokens.token())
                self._gateway = gateway
                await gateway.open(str(self.config.get("gateway_url") or GATEWAY_URL))
            return await self._gateway.next_messages()
        except asyncio.CancelledError:
            raise
        except Exception:
            await self._drop_gateway()                    # the next round opens a new session
            raise

    async def process_update(self, data: dict) -> None:
        author = data.get("author") or {}
        files = [InboundFile(str(a.get("filename") or "discord-file"), str(a.get("content_type") or "application/octet-stream"),
                             self._downloader(str(a.get("url") or "")), int(a.get("size") or 0))
                 for a in data.get("attachments") or [] if isinstance(a, dict)]
        inbound = Inbound(sender_id=str(author.get("id") or ""), address=str(data.get("channel_id") or ""),
                          text=str(data.get("content") or ""),
                          sender_name=str(author.get("global_name") or author.get("username") or ""),
                          direct="guild_id" not in data, from_bot=bool(author.get("bot")), files=files, raw=data)
        await self.accept(inbound)

    def _downloader(self, url: str):
        async def fetch() -> bytes:
            return await self._api.download(url, self.max_file_bytes)
        return fetch

    async def typing(self, address: Any) -> None:
        await self._api.typing(address)

    async def send_text(self, address: Any, text: str) -> None:
        await self._api.send_message(address, text)

    async def send_answer(self, address: Any, answer: str) -> None:
        """Discord renders Markdown: the answer is sent as is, in chunks with balanced code fences."""
        from engine.integrations.channels.telegram import split_markdown

        for chunk in split_markdown(answer, MARKDOWN_CHUNK_CHARS):
            await self.send(address, chunk)

    async def send_file(self, address: Any, file: OutgoingFile, caption: str = "") -> None:
        await self._api.send_file(address, file.name, file.path.read_bytes(), file.mime, caption)
