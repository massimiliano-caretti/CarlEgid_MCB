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
  of the answer are sent as photos / documents (formatting: telegram_format.py).

Two switches, off by default (integrations.telegram):
  stream_drafts     the answer streams into a draft with a Stop button that stops the turn (telegram_drafts.py)
  approval_buttons  an agent task's approval request gets buttons whose friction follows its risk (telegram_buttons.py)
  Each one adds its update kind to getUpdates' allowed_updates only when on; off, the bridge is exactly as before.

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
from engine.integrations.channels.cards import OutgoingFile, location_card
from engine.integrations.channels.telegram_buttons import TelegramApprovalButtons
from engine.integrations.channels.telegram_drafts import TelegramDrafts
from engine.integrations.channels.telegram_format import (  # noqa: F401  (re-exported: tests, discord.py)
    MESSAGE_LIMIT, SOURCE_CHUNK_CHARS, escape_markdown_v2, markdown_to_telegram, split_markdown, split_plain,
    telegram_messages,
)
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
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024             # getFile limit of the bot API
MAX_UPLOAD_BYTES = 50 * 1024 * 1024               # sendDocument limit of the bot API
MAX_PHOTO_BYTES = 10 * 1024 * 1024                # sendPhoto limit of the bot API
ERROR_BACKOFF_S = _DEFAULT_BACKOFF_S
TELEGRAM_NOTE = "[Message sent from Telegram: you cannot use the computer from here. Answer concisely.]\n\n"
CONVERSATION_TITLE = "Telegram"
TELEGRAM_TOOL_NAMES = CHANNEL_TOOL_NAMES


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

    async def get_updates(self, offset: int, timeout_s: int, kinds: list[str] | None = None) -> list[dict]:
        # A fresh connection for every long poll: a kept-alive connection that a router dropped silently during the
        # previous poll made every second getUpdates hang until its timeout (messages arrived minutes late)
        return await self.call("getUpdates", timeout_s=timeout_s + 15, headers={"Connection": "close"}, offset=offset,
                               timeout=timeout_s, allowed_updates=kinds or ["message"]) or []

    async def send_message(self, chat_id: int, text: str, parse_mode: str | None = None,
                           reply_markup: dict | None = None) -> dict:
        return await self.call("sendMessage", chat_id=chat_id, text=text, parse_mode=parse_mode,
                               link_preview_options={"is_disabled": True}, reply_markup=reply_markup)

    async def edit_message(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None) -> None:
        try:
            await self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
                            link_preview_options={"is_disabled": True}, reply_markup=reply_markup)
        except TelegramApiError as exc:
            if "message is not modified" not in exc.description:
                raise

    async def send_draft(self, chat_id: int, draft_id: int, text: str, can_stop: bool = True) -> None:
        """sendMessageDraft (Bot API 9.3, can_stop 10.3): the answer so far, a 30-second preview; "" = "Thinking…"."""
        await self.call("sendMessageDraft", timeout_s=15, chat_id=chat_id, draft_id=draft_id, text=text,
                        can_stop=can_stop or None)

    async def answer_callback(self, callback_query_id: str, text: str = "") -> None:
        """answerCallbackQuery: ends the button's progress bar (a short notice when text is given, 0-200 characters)."""
        await self.call("answerCallbackQuery", timeout_s=15, callback_query_id=callback_query_id, text=text[:200] or None)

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
        self.drafts = TelegramDrafts(self)                # integrations.telegram.stream_drafts (off by default)
        self.buttons = TelegramApprovalButtons(self)      # integrations.telegram.approval_buttons (off by default)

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
            last = await api.call("getUpdates", timeout_s=15, offset=-1, timeout=0, allowed_updates=self.update_kinds()) or []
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

    def update_kinds(self) -> list[str]:
        """allowed_updates of getUpdates: messages, and the button taps / the Stop of a draft only when they are on."""
        return (["message"] + (["callback_query"] if self.buttons.enabled else [])
                + (["stopped_message_generation"] if self.drafts.enabled else []))

    async def fetch(self, state: BridgeState) -> list:
        kinds = self.update_kinds()
        extra = {"kinds": kinds} if kinds != ["message"] else {}          # both switches off: the call of before
        return await self._api.get_updates(state.offset, int(self.config.get("poll_timeout_s", 50)), **extra)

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
            if update.get("callback_query") and self.buttons.enabled:
                await self.buttons.on_callback(update["callback_query"], state)      # an approval button
            elif update.get("stopped_message_generation") and self.drafts.enabled:
                self.drafts.on_stopped(update["stopped_message_generation"], state)  # the Stop of a draft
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

    def answer_stream(self, state: BridgeState, conversation_id: str, prefix: str = "") -> Any:
        return self.drafts.stream(state.chat_id, conversation_id, prefix) if self.drafts.enabled else None

    def approval_buttons_on(self) -> bool:
        return self.buttons.enabled

    async def send_approval(self, address: Any, pending: Any, text: str) -> bool:
        return await self.buttons.send(address, pending, text)

    async def approval_closed(self, pending: Any, outcome: str) -> None:
        await self.buttons.closed(pending, outcome)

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
