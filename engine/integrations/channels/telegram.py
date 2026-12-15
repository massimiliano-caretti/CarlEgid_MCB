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

Nine switches, off by default (integrations.telegram):
  stream_drafts     the answer streams into a draft with a Stop button that stops the turn (telegram_drafts.py)
  approval_buttons  an agent task's approval request gets buttons whose friction follows its risk (telegram_buttons.py)
  topics            one topic per CarlEgid chat in the private chat; agent tasks in their own (telegram_topics.py)
  rich_messages     task reports, long answers and tables as rich messages, the detail expandable (telegram_rich.py)
  applice_widgets   the AppliCE of an answer (and /applice) as small widgets inside the chat, else a snapshot
                    (telegram_widgets/)
  voice_replies     an answer also comes back as an AI-marked voice note when the owner spoke or asked (telegram_voice.py)
  command_menu      the commands in Telegram's menu, per language; the suggestions as buttons (telegram_menu.py)
  reactions_feedback  a 👍 / 👎 on an answer is the PC's thumbs feedback (telegram_reactions.py)
  attentive_notices   an agent task: a quiet start, one notice at its end, quiet hours with a digest (telegram_notices.py)
  continue_on_phone   "Continue on the phone" binds a PC chat here, its running turn streamed; /pc ends it (telegram_phone.py)
  The last four are imported the first time they are used (part()). The switches that need an update kind add it to
  getUpdates' allowed_updates only when on; off, the bridge is exactly as before.
  The Bot API calls are in telegram_api.py (getMe read in its 10.5 BotFullInfo shape and in the former User one).

The bot token is never written in settings.yaml: it comes from an environment variable
(integrations.telegram.token_env_var) or from a protected file (data/secrets, mode 600).
This module is also importable as engine.integrations.telegram_bridge (its former name).
"""

from __future__ import annotations

import importlib
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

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
from engine.integrations.channels.telegram_api import (  # noqa: F401  (re-exported: tests, former telegram_bridge)
    API_BASE, TelegramApi, TelegramApiError, TopicAddress, bot_info, recording, thread_of,
)
from engine.integrations.channels.telegram_buttons import TelegramApprovalButtons
from engine.integrations.channels.telegram_drafts import TelegramDrafts
from engine.integrations.channels.telegram_phone import TelegramPhone
from engine.integrations.channels.telegram_rich import TelegramRich
from engine.integrations.channels.telegram_topics import TelegramTopics
from engine.integrations.channels.telegram_widgets import TelegramWidgets
from engine.integrations.channels.telegram_format import (  # noqa: F401  (re-exported: tests, discord.py)
    MESSAGE_LIMIT, SOURCE_CHUNK_CHARS, escape_markdown_v2, markdown_to_telegram, split_markdown, split_plain,
    telegram_messages,
)
from engine.core.service_views import Channels, ToolCatalogue

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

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
PARTS = {"voice": "telegram_voice.TelegramVoice", "menu": "telegram_menu.TelegramMenu",   # imported when first used
         "quick": "telegram_quick.TelegramQuick", "reactions": "telegram_reactions.TelegramReactions",
         "notices": "telegram_notices.TelegramNotices"}
LATER_SWITCHES = ("voice_replies", "command_menu", "reactions_feedback", "attentive_notices")


# ---------------------------------------------------------------------------
# Token (environment variable or protected file)
# ---------------------------------------------------------------------------

def _invalid_token() -> str:
    return msg("This does not look like a Telegram bot token (it is given by @BotFather, e.g. 123456:ABC...)")


class TelegramTokenStore(SecretStore):
    """The bot token: the environment variable wins; otherwise a file readable only by this user."""

    def __init__(self, secrets_dir: Path, env_var: str = "CARLEGID_TELEGRAM_TOKEN"):
        super().__init__(secrets_dir, TOKEN_FILE_NAME, env_var or "CARLEGID_TELEGRAM_TOKEN", TOKEN_PATTERN, _invalid_token)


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
    topics: dict = field(default_factory=dict)    # chat id -> {"thread", "name"} of its topic (telegram_topics.py)
    voice_always: bool = False                    # /voice on: every answer also as a voice note (telegram_voice.py)
    menu: dict = field(default_factory=dict)      # the command menu set: {"sig", "chat", "languages"} (telegram_menu.py)
    answers: dict = field(default_factory=dict)   # Telegram message id -> answer's message id (telegram_reactions.py)
    held_notices: list = field(default_factory=list)   # task notices kept for the end of the quiet hours
    phone_chat: str | None = None                 # the PC chat continued on the phone (telegram_phone.py)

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
        self.topics = TelegramTopics(self)                # integrations.telegram.topics (off by default)
        self.rich = TelegramRich(self)                    # integrations.telegram.rich_messages (off by default)
        self.widgets = TelegramWidgets(self)              # integrations.telegram.applice_widgets (off by default)
        self.phone = TelegramPhone(self)                  # integrations.telegram.continue_on_phone (off by default)
        self._parts: dict[str, Any] = {}                  # voice_replies, command_menu, reactions_feedback, attentive_notices

    def part(self, name: str) -> Any:
        """The helper of one of the last four switches, imported the first time it is used (start-up stays lean)."""
        found = self._parts.get(name)
        if found is None:
            module, _, cls = PARTS[name].partition(".")
            found = self._parts[name] = getattr(importlib.import_module(f"engine.integrations.channels.{module}"), cls)(self)
        return found

    @property
    def quick(self) -> Any:
        return self.part("quick")

    def on(self, switch: str) -> bool:
        return bool(self.config.get(switch, False))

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
        state.bot_username, state.last_error = bot_info(me).username, ""     # BotFullInfo (10.5) or User
        state.telegram_user_id = state.chat_id = None          # a new bot: pair again
        state.topics = {}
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
        state.topics = {}                            # the topics belonged to that private chat
        state.answers, state.held_notices, state.voice_always = {}, [], False
        self.phone.forget(state)                     # no chat continues on a phone that is no longer paired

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
        self._api.on_thread_gone = self.topics.forget     # a topic the owner deleted is forgotten
        self.topics.reset()
        self.rich.reset()
        self.widgets.reset()

    async def close(self) -> None:
        if self._api is not None:
            await self._api.aclose()
            self._api = None

    def backoff_steps(self) -> tuple:
        return ERROR_BACKOFF_S                       # the module value (tests shorten it)

    def update_kinds(self) -> list[str]:
        """allowed_updates of getUpdates: messages; button taps, the Stop of a draft, reactions only when asked for."""
        taps = self.buttons.enabled or self.on("command_menu") or self.on("attentive_notices")   # quick buttons too
        return (["message"] + (["callback_query"] if taps else [])
                + (["stopped_message_generation"] if self.drafts.enabled else [])
                + (["message_reaction"] if self.on("reactions_feedback") else []))   # sent only when asked for

    async def housekeeping(self, state: BridgeState) -> None:
        """Before each poll: the command menu set (or taken away once off), the digest after the quiet hours."""
        try:
            if self.on("command_menu"):
                await self.part("menu").sync(state)
            elif state.menu:
                await self.part("menu").remove(state)
            if state.held_notices:
                await self.part("notices").flush(state)
        except Exception as exc:                     # never stops the polling
            logger.warning("Telegram channel: menu or digest not sent: %s", exc)

    async def fetch(self, state: BridgeState) -> list:
        if state.menu or state.held_notices or self.on("command_menu"):
            await self.housekeeping(state)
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
        if message and self.topics.enabled and self.topics.service(message, state):
            return                                   # a topic created / renamed: its name noted, never a turn
        if not message:
            tap = update.get("callback_query") or {}
            if str(tap.get("data") or "").startswith("q:") and (self.on("command_menu") or self.on("attentive_notices")):
                await self.quick.on_callback(tap, state)                              # a suggestion / next step
            elif tap and self.buttons.enabled:
                await self.buttons.on_callback(tap, state)                            # an approval button
            elif update.get("stopped_message_generation") and self.drafts.enabled:
                self.drafts.on_stopped(update["stopped_message_generation"], state)  # the Stop of a draft
            elif update.get("message_reaction") and self.on("reactions_feedback"):
                self.part("reactions").on_reaction(update["message_reaction"], state)  # 👍 / 👎 = the thumbs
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
        address = chat.get("id")
        if self.topics.enabled and chat.get("type") == "private" and message.get("is_topic_message") \
                and isinstance(message.get("message_thread_id"), int) and isinstance(address, int):
            address = TopicAddress(address, message["message_thread_id"])     # answered in its topic
        return Inbound(sender_id=sender.get("id"), address=address,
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
                            "CarlEgid.")) + "\n" + self.say(self.chat_commands_text()) + (
            "\n" + self.say(msg("/applice sends here the last AppliCE of this chat.")) if self.widgets.enabled else "") + (
            "\n" + self.say(msg("/voice reads the last answer aloud; /voice on sends every answer also as a voice note, "
                                "/voice off only when you speak.")) if self.on("voice_replies") else "") + (
            "\n" + self.say(msg("/pc gives the chat continued here back to the PC only.")) if self.phone.enabled else "")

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
    # Topics (integrations.telegram.topics): where a chat's messages go
    # ------------------------------------------------------------------ #

    def reply_address(self, inbound: Inbound, address: Any) -> Any:
        """A message written in a topic is answered there; anything else as today."""
        if self.topics.enabled and thread_of(inbound.address) is not None and inbound.address == address:
            return inbound.address
        return address

    def inbound_conversation(self, inbound: Inbound, state: BridgeState) -> str:
        thread = thread_of(inbound.address) if self.topics.enabled else None
        return self.topics.conversation_for(state, thread) if thread is not None else super().inbound_conversation(inbound, state)

    async def handle_inbound(self, inbound: Inbound) -> None:
        await super().handle_inbound(inbound)
        thread = thread_of(inbound.address) if self.topics.enabled else None
        if thread is not None:
            await self.topics.sync_name(thread)       # the topic follows the chat's title

    async def _command(self, command: str, text: str, state: BridgeState, address: Any) -> bool:
        if self.phone.enabled and command == "/pc":
            await self.phone.command(state, address)
            return True
        if command in ("/new", "/continue"):
            state.phone_chat = None                  # another chat here: the PC chat is no longer continued
        if self.topics.enabled and command in ("/new", "/continue") \
                and await self.topics.command(command, text, state, address):
            return True
        if self.widgets.enabled and command == "/applice":
            await self.widgets.command(state, address)
            return True
        if self.on("voice_replies") and command == "/voice":
            await self.part("voice").command(text, state, address)
            return True
        return await super()._command(command, text, state, address)

    async def conversation_place(self, state: BridgeState, conversation_id: str | None, fallback: Any) -> Any:
        """The chat's topic in the paired private chat (topics on); anything else as today."""
        if not self.topics.enabled or fallback is None or fallback != state.chat_id:
            return fallback
        return await self.topics.place(state, conversation_id, fallback)

    def follows_live(self, state: BridgeState, conversation_id: str) -> bool:
        """The replica switch, or this chat continued on the phone (continue_on_phone)."""
        return super().follows_live(state, conversation_id) or self.phone.bound(state, conversation_id)

    def task_notices(self) -> Any:
        return self.part("notices") if self.on("attentive_notices") else None

    async def task_address(self, state: BridgeState, conversation_id: str, asked: Any) -> Any:
        if not self.topics.enabled or asked is None or asked != state.chat_id:
            return asked                             # a group's task, or topics off: as today
        return await self.topics.task_place(state, conversation_id, asked)

    # ------------------------------------------------------------------ #
    # Outgoing messages
    # ------------------------------------------------------------------ #

    async def send_text(self, address: Any, text: str) -> None:
        await self._api.send_message(address, text)

    def answer_stream(self, state: BridgeState, conversation_id: str, prefix: str = "", address: Any = None) -> Any:
        if not self.drafts.enabled:
            return None
        return self.drafts.stream(address if address is not None else state.chat_id, conversation_id, prefix)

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

    async def send_cards(self, address: Any, attachments: list[dict]) -> None:
        """The answer's AppliCE as widgets in the paired private chat (applice_widgets on), the rest as today."""
        if self.widgets.enabled:
            attachments = await self.widgets.offer(address, attachments)
        await super().send_cards(address, attachments)

    async def deliver_turn(self, inbound: Inbound, address: Any, conversation_id: str, answer: str, before: int) -> None:
        """With voice_replies, command_menu or reactions_feedback on: the answer as today, then what they add."""
        if not any(self.on(switch) for switch in LATER_SWITCHES[:3]):
            return await super().deliver_turn(inbound, address, conversation_id, answer, before)
        attachments = self._answer_attachments(conversation_id, before)
        if self.on("command_menu"):                  # the suggestions become buttons, not a text block
            attachments = [item for item in attachments if item.get("kind") != "suggestions"]
        with recording() as sent:
            await self.send_answer(address, answer)
        await self.send_cards(address, attachments)
        if self.on("reactions_feedback"):
            answers = [m for m in self._services.conversations.list_messages(conversation_id)[before:]
                       if m.get("role") == "assistant" and (m.get("content") or "").strip()]
            if answers:
                self.part("reactions").remember(sent, answers[-1]["id"])
        if self.on("voice_replies") and self.part("voice").wanted(inbound):
            await self.part("voice").reply(address, answer, inbound.language)
        if self.on("command_menu") and sent:
            await self.part("menu").suggest(address, conversation_id, sent[-1])

    async def send_answer(self, chat_id: int, answer: str) -> None:
        """A rich message when it fits one (rich_messages on), else MarkdownV2 (_send_markdown)."""
        if self.rich.enabled and await self.rich.send(chat_id, answer):
            return
        await self._send_markdown(chat_id, answer)

    async def send_report(self, address: Any, report: str) -> None:
        """An agent task's report: a rich message, summary first (rich_messages on), else as any answer."""
        if self.rich.enabled and await self.rich.send(address, report, report=True):
            return
        await self._send_markdown(address, report)

    async def _send_markdown(self, chat_id: int, answer: str) -> None:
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
