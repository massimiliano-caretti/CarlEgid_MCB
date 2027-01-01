"""
A fake Bot API for the Telegram topics, rich-message and widget tests (httpx.MockTransport): it records every call in
order and answers the methods of Bot API 9.3-10.5 the bridge uses. Nothing reaches Telegram.
"""

from __future__ import annotations

import asyncio
import json
import zlib

import httpx

from tests.unit.integrations.test_sharing_bridge_batch import FakeTelegram, _paired, _update

BOT = "carlegid_test_bot"


class BotApi(FakeTelegram):
    """
    getMe in the 10.5 shape (BotFullInfo) or the former one (User); topics created with increasing thread ids; topics
    in `deleted` refused as Telegram does; any method in `refuse` answered with that (status, description).
    """

    def __init__(self, full_info: bool = True, topics_enabled: bool = False, sidebar: bool = False):
        super().__init__()
        self.calls: list[tuple[str, dict]] = []
        self.full_info, self.topics_enabled, self.sidebar = full_info, topics_enabled, sidebar
        self.next_thread = 500
        self.deleted: set[int] = set()
        self.refuse: dict[str, tuple[int, str]] = {}
        self.uploads: list[tuple[str, bytes]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        kind = request.headers.get("content-type", "")
        body = json.loads(request.content or b"{}") if kind.startswith("application/json") else {}
        self.calls.append((method, body))
        if method in self.refuse:
            status, description = self.refuse[method]
            return httpx.Response(status, json={"ok": False, "description": description})
        if body.get("message_thread_id") in self.deleted:
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: message thread not found"})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": self.me()})
        if method == "setMySettings":
            self.topics_enabled = body.get("has_topics_enabled", self.topics_enabled)
            self.sidebar = body.get("has_topic_sidebar", self.sidebar)
            return httpx.Response(200, json={"ok": True, "result": True})
        if method == "createForumTopic":
            self.next_thread += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_thread_id": self.next_thread,
                                                                    "name": body["name"], "icon_color": 7322096}})
        if method in ("editForumTopic", "sendMessageDraft", "sendRichMessageDraft", "getUpdates", "setMyCommands",
                      "deleteMyCommands", "editMessageReplyMarkup", "answerCallbackQuery"):
            return httpx.Response(200, json={"ok": True, "result": [] if method == "getUpdates" else True})
        if method == "sendVoice":                          # multipart: the form fields and the OGG kept
            self.uploads.append((method, request.content))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.calls),
                                                                    "voice": {"file_id": "v", "duration": 1}}})
        if method == "sendRichMessage":
            assert len(body["rich_message"]["markdown"]) <= 32768
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.calls)}})
        if method == "sendWidget":                          # the limits the server checks (Bot API 10.4)
            html = body["html"].encode("utf-8")
            if not 1 <= len(html) <= 32768 or len(zlib.compress(html, 9)) > 4096:
                return httpx.Response(400, json={"ok": False, "description": "Bad Request: INPUT_MEDIA_WIDGET_TOO_LARGE"})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.calls),
                                                                    "widget": {"html": body["html"]}}})
        if method in ("sendPhoto", "sendDocument"):        # multipart: the form fields and the file kept
            self.uploads.append((method, request.content))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.calls)}})
        return super().handler(request)

    def me(self) -> dict:
        if self.full_info:                    # Bot API 10.5: BotFullInfo, username optional, active_usernames added
            return {"id": 42, "is_bot": True, "first_name": "CarlEgid", "active_usernames": [BOT],
                    "can_join_groups": False, "can_read_all_group_messages": False, "supports_inline_queries": False,
                    "has_topics_enabled": self.topics_enabled, "allows_users_to_create_topics": True,
                    "has_topic_sidebar": self.sidebar}
        return {"id": 42, "is_bot": True, "first_name": "CarlEgid", "username": BOT,     # the former User shape
                "has_topics_enabled": self.topics_enabled, "allows_users_to_create_topics": True}

    def of(self, *methods: str) -> list[dict]:
        return [body for name, body in self.calls if name in methods]

    def methods(self) -> list[str]:
        return [name for name, _ in self.calls]


async def paired_bridge(services, fake: BotApi, runner=None, **switches):
    """A paired bridge with these integrations.telegram switches, its API opened as start() does (no polling)."""
    bridge, code = await _paired(services, fake, runner)
    await bridge.process_update(_update(1, 1001, code))
    bridge.config = {**bridge.config, **switches}
    await bridge.open()
    state = bridge.load_state()
    state.bot_username = BOT
    bridge.save_state(state)
    fake.calls.clear()
    fake.sent.clear()
    return bridge


def tap(data: str, message_id: int, sender: int, chat: int, kind: str = "private", update_id: int = 50,
        **message) -> dict:
    """A callback_query update: a button of message `message_id` tapped by `sender` in chat `chat`."""
    return {"update_id": update_id, "callback_query": {
        "id": f"q{update_id}", "from": {"id": sender, "is_bot": False, "first_name": "Ada"}, "chat_instance": "1",
        "data": data, "message": {"message_id": message_id, "chat": {"id": chat, "type": kind}, **message}}}


def buttons(fake: BotApi) -> list[dict]:
    """The buttons of the last editMessageReplyMarkup."""
    markup = fake.of("editMessageReplyMarkup")[-1]["reply_markup"]
    return [button for row in markup["inline_keyboard"] for button in row]


def in_topic(update_id: int, sender: int, text: str | None, thread: int, **extra) -> dict:
    update = _update(update_id, sender, text, **extra)
    update["message"].update({"message_thread_id": thread, "is_topic_message": True})
    return update


def run(coroutine):
    return asyncio.run(coroutine)
