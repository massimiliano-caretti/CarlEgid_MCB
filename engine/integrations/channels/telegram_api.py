"""
The Bot API methods the Telegram adapter uses (engine/integrations/channels/telegram.py), over httpx; the token never
reaches the logs. Every call is an outgoing HTTPS request to api.telegram.org: nothing listens.

Topics (integrations.telegram.topics, telegram_topics.py)
  A TopicAddress is the paired private chat's id carrying a topic (message_thread_id, Bot API 9.3). It compares and
  hashes as the chat id, so every check "is this the paired chat?" keeps working, while the send methods put
  message_thread_id in their call. When Telegram answers that the topic is gone (the owner deleted it), the call is
  made again once without the topic (today's behaviour) and on_thread_gone is told, so the topic is forgotten.

getMe (bot_info)
  Bot API 10.5 returns a BotFullInfo instead of a User. Both are read: the same flat keys (has_topics_enabled,
  allows_users_to_create_topics...), plus has_topic_sidebar and active_usernames that only BotFullInfo has.

recording() / quietly()
  recording() collects the message ids of what is sent inside it (an answer's messages, so a reaction or a button can
  find its answer); quietly() sends the messages inside it with disable_notification (no sound, no vibration).
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Iterator

import httpx

from engine.core.platform.http_client import make_client
from engine.integrations.channels.common import ChannelApiError

API_BASE = "https://api.telegram.org"
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024             # getFile limit of the bot API
THREAD_METHODS = frozenset({"sendMessage", "sendRichMessage", "sendMessageDraft", "sendRichMessageDraft",
                            "sendChatAction", "sendPhoto", "sendDocument",
                            "sendWidget"})   # take message_thread_id (9.3, 10.1, 10.4)
SENDING_METHODS = frozenset({"sendMessage", "sendRichMessage", "sendWidget", "sendPhoto", "sendDocument", "sendVoice"})
_SENT: ContextVar[list | None] = ContextVar("telegram_sent", default=None)
_QUIET: ContextVar[bool] = ContextVar("telegram_quiet", default=False)
_THREAD_GONE = re.compile(r"thread not found|topic[ _](?:deleted|not found|id[ _]invalid)|topic was deleted", re.I)


@contextmanager
def recording() -> Iterator[list[int]]:
    """The ids of the messages sent inside the block, in order."""
    sent: list[int] = []
    token = _SENT.set(sent)
    try:
        yield sent
    finally:
        _SENT.reset(token)


@contextmanager
def quietly() -> Iterator[None]:
    """The messages sent inside the block arrive without a sound (disable_notification)."""
    token = _QUIET.set(True)
    try:
        yield
    finally:
        _QUIET.reset(token)


def _note(method: str, result: Any) -> Any:
    box = _SENT.get()
    if box is not None and method in SENDING_METHODS and isinstance(result, dict) \
            and isinstance(result.get("message_id"), int):
        box.append(result["message_id"])
    return result


class TelegramApiError(ChannelApiError):
    def __init__(self, description: str, status_code: int = 0):
        super().__init__(description, status_code, fatal=status_code == 401)


class TopicAddress(int):
    """The paired chat's id with a topic: equal to the chat id, and the calls go into its topic (message_thread_id)."""

    thread_id: int

    def __new__(cls, chat_id: int, thread_id: int) -> "TopicAddress":
        value = super().__new__(cls, int(chat_id))
        value.thread_id = int(thread_id)
        return value


def thread_of(address: Any) -> int | None:
    """The topic of an address (None: the chat itself, as today)."""
    return getattr(address, "thread_id", None)


def thread_gone(error: TelegramApiError) -> bool:
    """Telegram refused the call because its topic no longer exists (deleted by the owner)."""
    return error.status_code == 400 and bool(_THREAD_GONE.search(error.description or ""))


@dataclass(frozen=True)
class BotInfo:
    username: str = ""
    topics_enabled: bool = False                  # forum topic mode in private chats (9.3)
    users_create_topics: bool = False             # the owner may create / delete topics himself (9.4)
    topic_sidebar: bool = False                   # the topics shown in a sidebar (10.5, BotFullInfo only)


def bot_info(me: Any) -> BotInfo:
    """
    getMe in both shapes: BotFullInfo (Bot API 10.5) and the User of earlier versions, whose getMe-only fields were
    optional. BotFullInfo keeps username optional and adds active_usernames: the first one is used when it is absent.
    """
    if not isinstance(me, dict):
        return BotInfo()
    username = str(me.get("username") or "")
    if not username:
        names = me.get("active_usernames") or []
        username = str(names[0]) if isinstance(names, list) and names else ""
    return BotInfo(username=username, topics_enabled=me.get("has_topics_enabled") is True,
                   users_create_topics=me.get("allows_users_to_create_topics") is True,
                   topic_sidebar=me.get("has_topic_sidebar") is True)


class TelegramApi:
    """The few Bot API methods the bridge uses (httpx; the token never reaches the logs)."""

    def __init__(self, token: str, api_base: str = API_BASE, transport: httpx.AsyncBaseTransport | None = None,
                 timeout_s: float = 70):
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._client = make_client("stream", timeout=timeout_s, transport=transport)   # getUpdates long polling
        self.on_thread_gone: Callable[[int, int], None] | None = None   # the bridge forgets a deleted topic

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

    def _gone(self, chat_id: int, thread: int) -> None:
        if self.on_thread_gone is not None:
            self.on_thread_gone(chat_id, thread)

    async def call(self, method: str, timeout_s: float | None = None, headers: dict | None = None, **params: Any) -> Any:
        thread = thread_of(params.get("chat_id")) if method in THREAD_METHODS else None
        if "chat_id" in params and isinstance(params["chat_id"], int):
            params["chat_id"] = int(params["chat_id"])
        if thread is not None and params.get("message_thread_id") is None:
            params["message_thread_id"] = thread
        if method in SENDING_METHODS and _QUIET.get():
            params.setdefault("disable_notification", True)
        try:
            return _note(method, await self._post(method, timeout_s, headers, params))
        except TelegramApiError as exc:
            if thread is None or not thread_gone(exc):
                raise
        self._gone(params["chat_id"], thread)          # the topic was deleted: once more without it (as today)
        return _note(method, await self._post(method, timeout_s, headers, {**params, "message_thread_id": None}))

    async def _post(self, method: str, timeout_s: float | None, headers: dict | None, params: dict) -> Any:
        payload = {k: v for k, v in params.items() if v is not None}
        try:
            response = await self._client.post(f"{self._api_base}/bot{self._token}/{method}", json=payload, headers=headers,
                                               timeout=timeout_s if timeout_s is not None else httpx.USE_CLIENT_DEFAULT)
        except httpx.HTTPError as exc:
            raise TelegramApiError(self._hide(f"{type(exc).__name__}: {exc}")) from None
        return self._result(response)

    async def get_me(self) -> dict:
        """getMe: a BotFullInfo since Bot API 10.5, a User before (read both with bot_info)."""
        return await self.call("getMe")

    async def set_my_settings(self, **settings: Any) -> None:
        """setMySettings (Bot API 10.5): e.g. has_topics_enabled, has_topic_sidebar; unspecified settings are kept."""
        await self.call("setMySettings", timeout_s=15, **settings)

    async def get_updates(self, offset: int, timeout_s: int, kinds: list[str] | None = None) -> list[dict]:
        # A fresh connection for every long poll: a kept-alive connection that a router dropped silently during the
        # previous poll made every second getUpdates hang until its timeout (messages arrived minutes late)
        return await self.call("getUpdates", timeout_s=timeout_s + 15, headers={"Connection": "close"}, offset=offset,
                               timeout=timeout_s, allowed_updates=kinds or ["message"]) or []

    async def send_message(self, chat_id: int, text: str, parse_mode: str | None = None,
                           reply_markup: dict | None = None) -> dict:
        return await self.call("sendMessage", chat_id=chat_id, text=text, parse_mode=parse_mode,
                               link_preview_options={"is_disabled": True}, reply_markup=reply_markup)

    async def send_rich(self, chat_id: int, markdown: str) -> dict:
        """sendRichMessage (Bot API 10.1): an InputRichMessage given as rich Markdown (tables, <details>...)."""
        return await self.call("sendRichMessage", chat_id=chat_id, rich_message={"markdown": markdown})

    async def send_widget(self, chat_id: int, html: str, caption: str = "") -> dict:
        """
        sendWidget (Bot API 10.4): an HTML widget drawn inside the message (telegram_widgets/). Never with allow_queries
        (the widget cannot ask the bot anything) nor is_shared; production servers accept it in private chats only and
        protect its content themselves.
        """
        return await self.call("sendWidget", timeout_s=30, chat_id=chat_id, html=html, caption=caption or None)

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

    async def send_rich_draft(self, chat_id: int, draft_id: int, markdown: str, can_stop: bool = True) -> None:
        """sendRichMessageDraft (Bot API 10.1, can_stop 10.3): the rich answer so far, the same 30-second preview."""
        await self.call("sendRichMessageDraft", timeout_s=15, chat_id=chat_id, draft_id=draft_id,
                        rich_message={"markdown": markdown}, can_stop=can_stop or None)

    async def create_topic(self, chat_id: int, name: str) -> dict:
        """createForumTopic in the private chat (Bot API 9.4): a ForumTopic with its message_thread_id."""
        return await self.call("createForumTopic", timeout_s=15, chat_id=chat_id, name=name[:128])

    async def edit_topic(self, chat_id: int, thread_id: int, name: str) -> None:
        await self.call("editForumTopic", timeout_s=15, chat_id=chat_id, message_thread_id=thread_id, name=name[:128])

    async def edit_markup(self, chat_id: int, message_id: int, reply_markup: dict | None) -> None:
        """editMessageReplyMarkup: the buttons under a message changed (None removes them)."""
        try:
            await self.call("editMessageReplyMarkup", timeout_s=15, chat_id=chat_id, message_id=message_id,
                            reply_markup=reply_markup or {"inline_keyboard": []})
        except TelegramApiError as exc:
            if "message is not modified" not in exc.description:
                raise

    async def set_commands(self, commands: list[dict], scope: dict, language_code: str = "") -> None:
        """setMyCommands: at most 100 BotCommand {command 1-32 of a-z 0-9 _, description 1-256} for a scope."""
        await self.call("setMyCommands", timeout_s=15, commands=commands, scope=scope, language_code=language_code or None)

    async def delete_commands(self, scope: dict, language_code: str = "") -> None:
        await self.call("deleteMyCommands", timeout_s=15, scope=scope, language_code=language_code or None)

    async def answer_callback(self, callback_query_id: str, text: str = "") -> None:
        """answerCallbackQuery: ends the button's progress bar (a short notice when text is given, 0-200 characters)."""
        await self.call("answerCallbackQuery", timeout_s=15, callback_query_id=callback_query_id, text=text[:200] or None)

    async def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        await self.call("sendChatAction", chat_id=chat_id, action=action)

    async def send_file(self, chat_id: int, name: str, data: bytes, mime: str, caption: str = "", photo: bool = False) -> dict:
        """sendPhoto (images) or sendDocument (anything else), multipart upload."""
        method, field_name = ("sendPhoto", "photo") if photo else ("sendDocument", "document")
        return await self._send_upload(method, chat_id, {field_name: (name, data, mime)}, caption=caption[:1000])

    async def send_voice(self, chat_id: int, data: bytes, caption: str = "", duration: int = 0) -> dict:
        """sendVoice: an OGG file encoded with Opus shown as a voice message (caption 0-1024 characters, 50 MB)."""
        return await self._send_upload("sendVoice", chat_id, {"voice": ("answer.ogg", data, "audio/ogg")},
                                       caption=caption[:1024], duration=str(duration) if duration > 0 else "")

    async def _send_upload(self, method: str, chat_id: int, files: dict, **fields: str) -> dict:
        form = {"chat_id": str(int(chat_id)), **{key: value for key, value in fields.items() if value}}
        if _QUIET.get():
            form["disable_notification"] = "true"
        thread = thread_of(chat_id)
        if thread is not None:
            form["message_thread_id"] = str(thread)
        try:
            return _note(method, await self._upload(method, form, files))
        except TelegramApiError as exc:
            if thread is None or not thread_gone(exc):
                raise
        self._gone(int(chat_id), thread)
        form.pop("message_thread_id", None)
        return _note(method, await self._upload(method, form, files))

    async def _upload(self, method: str, form: dict, files: dict) -> dict:
        try:
            response = await self._client.post(f"{self._api_base}/bot{self._token}/{method}", data=form, files=files)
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
