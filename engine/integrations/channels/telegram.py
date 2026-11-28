"""
Telegram adapter of the remote channels (opt-in, off by default): talk to CarlEgid from the phone through a Telegram bot.

Pairing
  The owner creates a bot with @BotFather and pastes its token in Settings > Integrations.
  CarlEgid shows a one-time pairing code (valid 10 minutes); the owner sends it to the bot.
  From then on only THAT Telegram account (user id, private chat) is accepted: messages from
  anybody else get no answer at all.

Network
  Long polling (getUpdates): CarlEgid only makes outgoing HTTPS calls to api.telegram.org.
  No port is opened and nothing listens, so the rule "no requests from the Internet" holds.

What a Telegram message can do
  The common rules of the channels (engine/integrations/channels/base.py): computer access DISABLED,
  the network limits of a remote user, a fixed list of tools, permission requests refused.
  Voice notes go through the speech-to-text of CarlEgid, photos and documents into the chat, a shared
  location becomes a location card. Answers are converted to MarkdownV2 (escaped, split under the
  4096-character limit); when Telegram rejects the formatting the plain text is sent. Images and files
  of the answer are sent as photos / documents.

The bot token is never written in settings.yaml: it comes from an environment variable
(integrations.telegram.token_env_var) or from a protected file (data/secrets, mode 600).
This module is also importable as engine.integrations.telegram_bridge (its former name).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import httpx

from engine.core.i18n import msg
from engine.integrations.browser_extension import normalize_language
from engine.integrations.channels.base import (  # noqa: F401  (re-exported names of the former telegram_bridge)
    CHANNEL_TOOL_NAMES, MAX_INBOUND_CHARS, MAX_PAIRING_FAILURES, PAIRING_ALPHABET, PAIRING_LENGTH,
    PAIRING_TTL_S, TYPING_EVERY_S, ChannelAdapter, ChannelApiError, ChannelState, Inbound, InboundFile, SecretStore,
    ScheduleReminderTool, channel_tools,
)
from engine.integrations.channels.base import ERROR_BACKOFF_S as _DEFAULT_BACKOFF_S
from engine.integrations.channels.base import hash_code as _hash_code, normalize_code as _normalize_code  # noqa: F401
from engine.integrations.channels.base import split_plain as _split_plain
from engine.integrations.channels.cards import OutgoingFile, location_card
from engine.core.platform.http_client import make_client
from engine.core.service_views import Channels, ToolCatalogue

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

API_BASE = "https://api.telegram.org"
STATE_KEY = "telegram_bridge"                    # row of the meta table with the bridge state (JSON)
TOKEN_FILE_NAME = "telegram_bot_token"
TOKEN_PATTERN = re.compile(r"^\d{5,16}:[A-Za-z0-9_-]{30,64}$")
USERNAME_PATTERN = re.compile(r"^[a-z0-9_]{5,32}$")       # a Telegram @username, lower case, without @
MESSAGE_LIMIT = 4096                              # Telegram limit of one message
SOURCE_CHUNK_CHARS = 3000                         # markdown chunk before escaping (escaping makes it longer)
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024             # getFile limit of the bot API
MAX_UPLOAD_BYTES = 50 * 1024 * 1024               # sendDocument limit of the bot API
MAX_PHOTO_BYTES = 10 * 1024 * 1024                # sendPhoto limit of the bot API
ERROR_BACKOFF_S = _DEFAULT_BACKOFF_S
TELEGRAM_NOTE = "[Message sent from Telegram: you cannot use the computer from here. Answer concisely.]\n\n"
CONVERSATION_TITLE = "Telegram"
TELEGRAM_TOOL_NAMES = CHANNEL_TOOL_NAMES


# ---------------------------------------------------------------------------
# Markdown -> Telegram MarkdownV2
# ---------------------------------------------------------------------------

_SPECIAL = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")
_CODE_SPECIAL = re.compile(r"([`\\])")
_LINK_SPECIAL = re.compile(r"([)\\])")
_INLINE = re.compile(
    r"`(?P<code>[^`\n]+)`"
    r"|\[(?P<label>[^\]\n]+)\]\((?P<url>https?://[^)\s]+)\)"
    r"|\*\*(?P<bold>[^*\n]+?)\*\*"
    r"|__(?P<bold2>[^_\n]+?)__"
    r"|~~(?P<strike>[^~\n]+?)~~"
    r"|(?<![\w*])\*(?P<italic>[^*\s](?:[^*\n]*?[^*\s])?)\*(?![\w*])"
    r"|(?<![\w_])_(?P<italic2>[^_\s](?:[^_\n]*?[^_\s])?)_(?![\w_])"
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")


def escape_markdown_v2(text: str) -> str:
    """Plain text safe for parse_mode=MarkdownV2 (every reserved character escaped)."""
    return _SPECIAL.sub(r"\\\1", text)


def _escape_code(text: str) -> str:
    return _CODE_SPECIAL.sub(r"\\\1", text)


def _inline(text: str) -> str:
    out, position = [], 0
    for match in _INLINE.finditer(text):
        out.append(escape_markdown_v2(text[position:match.start()]))
        groups = match.groupdict()
        if groups["code"] is not None:
            out.append(f"`{_escape_code(groups['code'])}`")
        elif groups["url"] is not None:
            url = _LINK_SPECIAL.sub(r"\\\1", groups["url"])
            out.append(f"[{escape_markdown_v2(groups['label'])}]({url})")
        elif groups["bold"] is not None or groups["bold2"] is not None:
            out.append(f"*{escape_markdown_v2(groups['bold'] or groups['bold2'])}*")
        elif groups["strike"] is not None:
            out.append(f"~{escape_markdown_v2(groups['strike'])}~")
        else:
            out.append(f"_{escape_markdown_v2(groups['italic'] or groups['italic2'])}_")
        position = match.end()
    out.append(escape_markdown_v2(text[position:]))
    return "".join(out)


def markdown_to_telegram(text: str) -> str:
    """
    Converts the Markdown of the answers to MarkdownV2. Only well-formed constructs become
    formatting (code blocks, inline code, bold, italic, strikethrough, links, headings, bullets);
    everything else is escaped, so the result is always valid for Telegram.
    """
    out: list[str] = []
    code: list[str] | None = None
    language = ""
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            if code is None:
                code, language = [], re.sub(r"[^A-Za-z0-9_+-]", "", stripped[3:])[:20]
            else:
                out.append(f"```{language}\n{_escape_code(chr(10).join(code))}\n```")
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if heading:
            out.append(f"*{escape_markdown_v2(heading.group(1).replace('**', ''))}*")
        elif bullet:
            out.append(f"{bullet.group(1)}• {_inline(bullet.group(2))}")
        else:
            out.append(_inline(line))
    if code is not None:                                   # unterminated block: closed here
        out.append(f"```{language}\n{_escape_code(chr(10).join(code))}\n```")
    return "\n".join(out)


def split_markdown(text: str, limit: int = SOURCE_CHUNK_CHARS) -> list[str]:
    """
    Splits a long answer at line boundaries into chunks of at most about `limit` characters.
    A code block cut in two is closed at the end of a chunk and reopened in the next one.
    """
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    fence: str | None = None                       # opening line of the code block in progress
    step = max(1, limit // 2)
    for line in text.split("\n"):
        for piece in [line[i:i + step] for i in range(0, len(line), step)] or [""]:
            if current and size + len(piece) + 1 > limit:
                chunks.append("\n".join(current) + ("\n```" if fence else ""))
                current = [fence] if fence else []
                size = sum(len(part) + 1 for part in current)
            current.append(piece)
            size += len(piece) + 1
        if line.strip().startswith("```"):
            fence = None if fence else line.strip()[:24]
    if current and "".join(current).strip():
        chunks.append("\n".join(current))
    return chunks or [""]


def split_plain(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Plain text in pieces under the Telegram limit (at newlines when possible)."""
    return _split_plain(text, limit)


def telegram_messages(answer: str) -> list[tuple[str, str | None]]:
    """(text, parse_mode) of the messages that carry an answer."""
    messages: list[tuple[str, str | None]] = []
    for chunk in split_markdown(answer):
        converted = markdown_to_telegram(chunk)
        if len(converted) <= MESSAGE_LIMIT:
            messages.append((converted, "MarkdownV2"))
        else:
            messages += [(piece, None) for piece in split_plain(chunk)]
    return messages


# ---------------------------------------------------------------------------
# Token (environment variable or protected file) and Telegram API
# ---------------------------------------------------------------------------

def _invalid_token() -> str:
    return msg("This does not look like a Telegram bot token (it is given by @BotFather, e.g. 123456:ABC...)")


class TelegramTokenStore(SecretStore):
    """The bot token: the environment variable wins; otherwise a file readable only by this user."""

    def __init__(self, secrets_dir: Path, env_var: str = "CARLEGID_TELEGRAM_TOKEN"):
        super().__init__(secrets_dir, TOKEN_FILE_NAME, env_var or "CARLEGID_TELEGRAM_TOKEN", TOKEN_PATTERN, _invalid_token)


class TelegramApiError(ChannelApiError):
    def __init__(self, description: str, status_code: int = 0):
        super().__init__(description, status_code, fatal=status_code == 401)


class TelegramApi:
    """The few Bot API methods the bridge uses (httpx; the token never reaches the logs)."""

    def __init__(self, token: str, api_base: str = API_BASE, transport: httpx.AsyncBaseTransport | None = None,
                 timeout_s: float = 70):
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._client = make_client("stream", timeout=timeout_s, transport=transport)   # getUpdates long polling

    def _hide(self, text: str) -> str:
        return text.replace(self._token, "<token>") if self._token else text

    def _result(self, response: httpx.Response) -> Any:
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200 or not body.get("ok"):
            raise TelegramApiError(self._hide(str(body.get("description") or f"HTTP {response.status_code}")), response.status_code)
        return body.get("result")

    async def call(self, method: str, timeout_s: float | None = None, headers: dict | None = None, **params: Any) -> Any:
        payload = {k: v for k, v in params.items() if v is not None}
        try:
            response = await self._client.post(f"{self._api_base}/bot{self._token}/{method}", json=payload, headers=headers,
                                               timeout=timeout_s if timeout_s is not None else httpx.USE_CLIENT_DEFAULT)
        except httpx.HTTPError as exc:
            raise TelegramApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None
        return self._result(response)

    async def get_me(self) -> dict:
        return await self.call("getMe")

    async def get_updates(self, offset: int, timeout_s: int) -> list[dict]:
        # A fresh connection for every long poll: a kept-alive connection that a router dropped silently during the
        # previous poll made every second getUpdates hang until its timeout (messages arrived minutes late)
        return await self.call("getUpdates", timeout_s=timeout_s + 15, headers={"Connection": "close"}, offset=offset,
                               timeout=timeout_s, allowed_updates=["message"]) or []

    async def send_message(self, chat_id: int, text: str, parse_mode: str | None = None) -> dict:
        return await self.call("sendMessage", chat_id=chat_id, text=text, parse_mode=parse_mode,
                               link_preview_options={"is_disabled": True})

    async def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            await self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
                            link_preview_options={"is_disabled": True})
        except TelegramApiError as exc:
            if "message is not modified" not in exc.description:
                raise

    async def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        await self.call("sendChatAction", chat_id=chat_id, action=action)

    async def send_file(self, chat_id: int, name: str, data: bytes, mime: str, caption: str = "", photo: bool = False) -> dict:
        """sendPhoto (images) or sendDocument (anything else), multipart upload."""
        method, field_name = ("sendPhoto", "photo") if photo else ("sendDocument", "document")
        form = {"chat_id": str(chat_id)}
        if caption:
            form["caption"] = caption[:1000]
        try:
            response = await self._client.post(f"{self._api_base}/bot{self._token}/{method}", data=form,
                                               files={field_name: (name, data, mime)})
        except httpx.HTTPError as exc:
            raise TelegramApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None
        return self._result(response)

    async def download(self, file_id: str) -> bytes:
        info = await self.call("getFile", file_id=file_id)
        if not info or not info.get("file_path"):
            raise TelegramApiError("file not available")
        if int(info.get("file_size") or 0) > MAX_DOWNLOAD_BYTES:
            raise TelegramApiError("file too large")
        try:
            response = await self._client.get(f"{self._api_base}/file/bot{self._token}/{info['file_path']}")
        except httpx.HTTPError as exc:
            raise TelegramApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None
        if response.status_code != 200 or len(response.content) > MAX_DOWNLOAD_BYTES:
            raise TelegramApiError(f"download failed (HTTP {response.status_code})", response.status_code)
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()


# ---------------------------------------------------------------------------
# Tools of a Telegram chat (the common tools of the channels)
# ---------------------------------------------------------------------------

def telegram_tools(services: ToolCatalogue) -> list:
    """Fixed tools of the Telegram chats: nothing that touches the computer, nothing that can enable more."""
    return channel_tools(services)


# ---------------------------------------------------------------------------
# State and the bridge
# ---------------------------------------------------------------------------

@dataclass
class BridgeState(ChannelState):
    telegram_user_id: int | None = None           # the ONLY accepted Telegram account
    telegram_name: str = ""
    chat_id: int | None = None
    offset: int = 0
    bot_username: str = ""
    expected_username: str = ""                   # optional: only this @username may send the pairing code
    follow_pc: bool = True                        # remote control: the Telegram chat is a live replica of the PC chat

    @property
    def paired(self) -> bool:
        return self.telegram_user_id is not None


class TelegramBridge(ChannelAdapter):
    name = "telegram"
    label = "Telegram"
    state_class = BridgeState
    message_limit = MESSAGE_LIMIT
    supports_files = True
    supports_typing = True
    supports_edit = True
    max_file_bytes = MAX_DOWNLOAD_BYTES

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 api_factory: Callable[[str], TelegramApi] | None = None, clock: Callable[[], float] = time.time):
        super().__init__(services, runner, clock)
        self._api_factory = api_factory or (lambda token: TelegramApi(token))
        self.tokens = TelegramTokenStore(services.settings.paths.data_dir / "secrets",
                                         self.config.get("token_env_var") or "CARLEGID_TELEGRAM_TOKEN")
        self._api: TelegramApi | None = None

    # ------------------------------------------------------------------ #
    # Configuration
    # ------------------------------------------------------------------ #

    @property
    def state_key(self) -> str:
        return STATE_KEY

    def configured(self) -> bool:
        return bool(self.tokens.token())

    def peer_name(self, state: BridgeState) -> str:
        return state.telegram_name

    def setup_info(self, state: BridgeState) -> dict[str, Any]:
        return {"secret_source": self.tokens.source(), "secret_env_var": self.tokens.env_var,
                "account_name": f"@{state.bot_username}" if state.bot_username else ""}

    def status(self) -> dict[str, Any]:
        state = self.load_state()
        return {**super().status(), "token_source": self.tokens.source(), "token_env_var": self.tokens.env_var,
                "telegram_name": state.telegram_name, "bot_username": state.bot_username,
                "expected_username": state.expected_username}

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        """The bot token (checked with getMe) and, optionally, the owner's @username (only it may pair)."""
        username = str(options.get("username") or "").strip().lstrip("@").lower()
        if username and not USERNAME_PATTERN.match(username):
            raise ValueError(msg("This is not a Telegram username (5-32 letters, digits or _)"))
        if (secret or "").strip():
            await self.set_token(secret)
        elif not self.tokens.token():
            raise ValueError(msg("Paste the bot token first"))
        if "username" in options:
            state = self.load_state()
            state.expected_username = username
            self.save_state(state)
        return self.status()

    async def forget(self) -> None:
        await self.forget_token()

    async def set_token(self, token: str) -> dict:
        """Checks the token with getMe, then stores it in the protected file."""
        if not TOKEN_PATTERN.match((token or "").strip()):
            raise ValueError(_invalid_token())
        api = self._api_factory(token.strip())
        try:
            me = await api.get_me()
        except TelegramApiError as exc:
            raise ValueError(msg("Telegram refused the token: {error}", error=exc.description)) from None
        finally:
            await api.aclose()
        self.tokens.save(token)
        await self.stop()
        state = self.load_state()
        state.bot_username, state.last_error = me.get("username") or "", ""
        state.telegram_user_id = state.chat_id = None          # a new bot: pair again
        state.telegram_name, state.paired_at, state.offset, state.enabled = "", "", 0, False
        self.save_state(state)
        return self.status()

    async def begin_pairing(self, owner_user_id: str | None) -> str:
        """One-time code to send to the bot. Starts the polling (only the code is accepted until paired)."""
        if not self.allowed:
            raise ValueError(msg("The Telegram bridge is turned off in config/settings.yaml (integrations.telegram.enabled)"))
        if not self.tokens.token():
            raise ValueError(msg("Paste the bot token first"))
        return await super().begin_pairing(owner_user_id)

    async def forget_token(self) -> None:
        await self.unpair()
        self.tokens.delete()

    async def _try_pairing(self, inbound: Inbound, state: BridgeState) -> None:
        """With a username given in the setup, the code is accepted only from that Telegram account."""
        if state.expected_username:
            username = str(((inbound.raw or {}).get("from") or {}).get("username") or "").lower()
            if username != state.expected_username:
                return                               # anybody else: no answer, the code stays valid for the owner
        await super()._try_pairing(inbound, state)

    async def discard_backlog(self, state: BridgeState) -> None:
        """Telegram keeps the messages of the last 24 hours: those sent while the remote control was off are skipped."""
        api = self._api_factory(self.tokens.token())
        try:
            last = await api.call("getUpdates", timeout_s=15, offset=-1, timeout=0, allowed_updates=["message"]) or []
        except Exception as exc:
            logger.warning("Telegram channel: old messages not skipped: %s", exc)
            return
        finally:
            await api.aclose()
        if last:
            state.offset = max(state.offset, int(last[-1].get("update_id") or 0) + 1)

    def clear_peer(self, state: BridgeState) -> None:
        state.telegram_user_id = state.chat_id = None
        state.telegram_name = ""

    def bind_peer(self, state: BridgeState, inbound: Inbound) -> None:
        sender = inbound.raw["from"]
        state.telegram_user_id, state.chat_id = sender["id"], inbound.raw["chat"]["id"]
        state.telegram_name = " ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])) or sender.get("username") or ""

    def is_owner(self, inbound: Inbound, state: BridgeState) -> bool:
        return inbound.sender_id == state.telegram_user_id and inbound.address == state.chat_id

    def address(self, state: BridgeState) -> Any:
        return state.chat_id

    def owner_sender(self, state: BridgeState) -> str | None:
        return None if state.telegram_user_id is None else str(state.telegram_user_id)

    # ------------------------------------------------------------------ #
    # Life cycle
    # ------------------------------------------------------------------ #

    async def open(self) -> None:
        self._api = self._api_factory(self.tokens.token())

    async def close(self) -> None:
        if self._api is not None:
            await self._api.aclose()
            self._api = None

    def backoff_steps(self) -> tuple:
        return ERROR_BACKOFF_S                       # the module value (tests shorten it)

    async def fetch(self, state: BridgeState) -> list:
        return await self._api.get_updates(state.offset, int(self.config.get("poll_timeout_s", 50)))

    # ------------------------------------------------------------------ #
    # Incoming updates
    # ------------------------------------------------------------------ #

    async def process_update(self, update: dict) -> None:
        """Advances the offset (each update is seen once) and queues the messages of the paired account."""
        state = self.load_state()
        update_id = int(update.get("update_id") or 0)
        if update_id >= state.offset:
            state.offset = update_id + 1
            self.save_state(state)
        message = update.get("message") or {}
        if not message:
            return
        await self.accept(self.inbound(message), state)

    def inbound(self, message: dict) -> Inbound:
        """A Telegram message as an Inbound (attachments are downloaded only when the message is handled)."""
        sender, chat = message.get("from") or {}, message.get("chat") or {}
        files: list[InboundFile] = []
        voice = message.get("voice") or message.get("audio")
        if voice and voice.get("file_id"):
            files.append(self._file("telegram-voice.ogg", voice.get("mime_type") or "audio/ogg", voice))
        image_id = self._image_file_id(message)
        document = message.get("document") or {}
        if image_id:
            files.append(InboundFile("telegram-photo.jpg", "image/jpeg", lambda: self._api.download(image_id)))
        elif document.get("file_id"):
            files.append(self._file(str(document.get("file_name") or "telegram-file"),
                                    str(document.get("mime_type") or "application/octet-stream"), document))
        cards = []
        location = message.get("location") or {}
        if location:
            card = location_card(location.get("latitude"), location.get("longitude"), location.get("horizontal_accuracy"))
            cards = [card] if card else []
        return Inbound(sender_id=sender.get("id"), address=chat.get("id"),
                       text=(message.get("text") or message.get("caption") or ""),
                       sender_name=" ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])),
                       direct=chat.get("type") == "private", from_bot=bool(sender.get("is_bot")),
                       language=normalize_language(sender.get("language_code")), files=files, cards=cards, raw=message)

    def _file(self, name: str, mime: str, item: dict) -> InboundFile:
        file_id = item["file_id"]
        return InboundFile(name, mime, lambda: self._api.download(file_id), int(item.get("file_size") or 0))

    def help_text(self) -> str:
        return self.say(msg("Commands: /new starts a new chat, /help shows this help. From Telegram I cannot use the "
                            "computer (files, programs, desktop): I can search and read the web, use your memory, read "
                            "your calendar and set reminders. Actions that need your approval must be approved in "
                            "CarlEgid.")) + "\n" + self.say(self.chat_commands_text())

    async def handle_message(self, message: dict) -> None:
        """A message of the paired account: command, or a chat turn whose answer goes back to Telegram."""
        await self.handle_inbound(self.inbound(message))

    def _image_file_id(self, message: dict) -> str | None:
        photos = message.get("photo") or []
        if photos:
            return max(photos, key=lambda p: int(p.get("file_size") or 0) or p.get("width", 0) * p.get("height", 0))["file_id"]
        document = message.get("document") or {}
        if str(document.get("mime_type", "")).startswith("image/"):
            return document.get("file_id")
        return None

    def conversation_title(self) -> str:
        return CONVERSATION_TITLE

    def channel_note(self) -> str:
        return TELEGRAM_NOTE

    async def typing(self, address: Any) -> None:
        await self._api.send_chat_action(address)

    # ------------------------------------------------------------------ #
    # Outgoing messages
    # ------------------------------------------------------------------ #

    async def send_text(self, address: Any, text: str) -> None:
        await self._api.send_message(address, text)

    async def send_status(self, address: Any, text: str) -> Any:
        sent = await self._api.send_message(address, text[:MESSAGE_LIMIT])
        return (sent or {}).get("message_id")

    async def edit_status(self, address: Any, handle: Any, text: str) -> None:
        await self._api.edit_message(address, handle, text[:MESSAGE_LIMIT])

    async def send_file(self, address: Any, file: OutgoingFile, caption: str = "") -> None:
        photo = file.is_image and file.size <= MAX_PHOTO_BYTES and file.mime in ("image/jpeg", "image/png", "image/webp")
        await self._api.send_file(address, file.name, file.path.read_bytes(), file.mime, caption, photo=photo)

    async def send_answer(self, chat_id: int, answer: str) -> None:
        """Formatted answer (MarkdownV2); when Telegram rejects the formatting, the same part as plain text."""
        for text, parse_mode in telegram_messages(answer):
            try:
                await self._api.send_message(chat_id, text, parse_mode)
            except TelegramApiError as exc:
                if parse_mode is None or exc.status_code != 400:
                    self._record_error(exc.description)
                    continue
                plain = re.sub(r"\\(.)", r"\1", text)
                for piece in split_plain(plain):
                    try:
                        await self._api.send_message(chat_id, piece)
                    except TelegramApiError as again:
                        self._record_error(again.description)
