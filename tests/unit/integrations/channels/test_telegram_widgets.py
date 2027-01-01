"""
AppliCE as widgets in the Telegram chat (integrations.telegram.applice_widgets, engine/integrations/channels/
telegram_widgets/sender.py): an AppliCE made in a Telegram turn arrives as one sendWidget in the paired private chat
(caption and widget with the AI notice, never allow_queries), /applice sends the chat's last one, only the owner's
own AppliCE and only the paired private chat; over the limits, a kind with no runtime or any API error sends a PNG
snapshot (AI-marked) or a PDF with "open CarlEgid to see it", and with no tool for a snapshot a short text; a server
without the method is not asked again until a restart; at most three widgets an answer; the switch off is today's
behaviour. Everything against a fake Bot API: nothing reaches Telegram.
"""

from __future__ import annotations

import json
import struct
import zlib

from engine.assistant.artifacts.service import artifact_service
from engine.integrations.channels.telegram_widgets import sender
from engine.integrations.channels.telegram_widgets.limits import ZLIB_BYTES
from engine.security.privacy.sensitive import withheld_notice
from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE
from engine.tools.artifacts.common import card
from tests.support.telegram_fake import BotApi, in_topic, paired_bridge, run
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, STRANGER_TG, FakeRunner, _update

QUIZ = [{"path": "quiz.md", "content": "# Capitals\n## Capital of Italy?\n- [ ] Milan\n- [x] Rome\n"}]
NOTE = "(open CarlEgid to see it)"


def _png(width: int = 40, height: int = 30) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def _applice(services, files=None, kind="quiz", title="Capitals", user=None) -> dict:
    return artifact_service(services).create(user, title, files if files is not None else QUIZ, kind)


def _snapshots(monkeypatch, made=None) -> list:
    asked = []

    def fake(files, title):
        asked.append((sorted(files), title))
        return made
    monkeypatch.setattr(sender, "snapshot", fake)
    return asked


def _upload(fake: BotApi) -> tuple[str, bytes]:
    method, content = fake.uploads[-1]
    return method, content


class AppliceRunner(FakeRunner):
    """A turn that ends with the AppliCE cards it made, saved with the answer as the chat runner does."""

    def __init__(self, services, cards):
        super().__init__([{"type": "message_start"}, {"type": "token", "text": "Done: it is in the panel."}])
        self.services, self.cards = services, cards

    async def stream_turn(self, request):
        self.services.conversations.add_message(request.conversation_id, "assistant", "Done: it is in the panel.",
                                                attachments=self.cards)
        async for line in super().stream_turn(request):
            yield line


# --------------------------------------------------------------------------- #
# When a widget is sent
# --------------------------------------------------------------------------- #

def test_an_applice_made_in_a_telegram_turn_arrives_as_a_widget(services):
    fake = BotApi()
    made = _applice(services)

    async def scenario():
        bridge = await paired_bridge(services, fake, AppliceRunner(services, [card(made)]), applice_widgets=True)
        await bridge.process_update(_update(2, OWNER_TG, "make me a quiz on capitals"))

    run(scenario())
    widgets = fake.of("sendWidget")
    assert len(widgets) == 1 and widgets[0]["chat_id"] == OWNER_CHAT
    body = widgets[0]
    assert set(body) == {"chat_id", "html", "caption"}                  # never allow_queries, is_shared or a state
    assert body["caption"].startswith("Capitals\nYou are talking to CarlEgid, an AI system")
    assert "<h3>Capitals</h3>" in body["html"] and '<p class="ai">You are talking to CarlEgid' in body["html"]
    assert "Capital of Italy?" in body["html"] and len(zlib.compress(body["html"].encode(), 9)) <= ZLIB_BYTES
    assert fake.sent[-1]["text"].startswith("Done")                     # the answer as today, then the widget
    assert fake.methods().index("sendWidget") > fake.methods().index("sendMessage")


def test_the_switch_off_is_today_s_behaviour(services):
    fake = BotApi()
    made = _applice(services)

    async def scenario():
        bridge = await paired_bridge(services, fake, AppliceRunner(services, [card(made)]))
        await bridge.process_update(_update(2, OWNER_TG, "make me a quiz"))
        await bridge.process_update(_update(3, OWNER_TG, "/applice"))  # not a command: a chat turn
        return bridge.help_text()

    help_text = run(scenario())
    assert not fake.of("sendWidget") and not fake.uploads and "/applice" not in help_text
    assert bridge_update_kinds(services, fake) == ["message"]


def bridge_update_kinds(services, fake) -> list[str]:
    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        return bridge.update_kinds()
    return run(scenario())                                               # no widget_query: no widget asks anything


def test_only_the_paired_private_chat_and_only_the_owner_s_applice(services, monkeypatch):
    fake = BotApi()
    asked = _snapshots(monkeypatch)
    mine, theirs = _applice(services), _applice(services, user="someone-else")

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        await bridge.deliver(-100777, "In the group.", [card(mine)])           # a group's task: nothing
        await bridge.deliver(STRANGER_TG, "Somebody else.", [card(mine)])      # an allow-listed sender: nothing
        await bridge.deliver(OWNER_CHAT, "Not yours.", [card(theirs)])         # another account's: nothing
        await bridge.process_update(_update(4, STRANGER_TG, "/applice"))

    run(scenario())
    assert not fake.of("sendWidget") and not fake.uploads and asked == []
    assert [body["text"] for body in fake.sent] == ["In the group\\.", "Somebody else\\.", "Not yours\\."]   # as today


def test_a_turn_written_in_a_topic_gets_its_widget_in_that_topic(services):
    fake = BotApi(topics_enabled=True, sidebar=True)
    made = _applice(services)

    async def scenario():
        bridge = await paired_bridge(services, fake, AppliceRunner(services, [card(made)]), applice_widgets=True,
                                     topics=True)
        await bridge.process_update(in_topic(2, OWNER_TG, "make me a quiz", 501))

    run(scenario())
    assert fake.of("sendWidget")[0]["message_thread_id"] == 501


def test_the_live_replica_of_a_pc_turn_gets_the_widget_too(services):
    import asyncio
    from types import SimpleNamespace

    fake = BotApi()
    made = _applice(services, title="From the PC")

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        chat = services.conversations.create_conversation(title="Plans")["id"]
        services.conversations.add_message(chat, "user", "Make a quiz")
        services.conversations.add_message(chat, "assistant", "Here it is.", attachments=[card(made)])
        events: asyncio.Queue = asyncio.Queue()
        events.put_nowait(None)                                            # the turn already ended
        await bridge.replicate_turn(chat, SimpleNamespace(message="Make a quiz", language=None), events)

    run(scenario())
    assert [body["caption"].split("\n")[0] for body in fake.of("sendWidget")] == ["From the PC"]


def test_at_most_three_widgets_an_answer_and_one_widget_an_applice(services):
    fake = BotApi()
    made = [_applice(services, title=f"Quiz {i}") for i in range(5)]
    cards = [card(item) for item in made] + [card(made[0])]                # made, then changed in the same turn

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        await bridge.deliver(OWNER_CHAT, "Five quizzes.", cards)

    run(scenario())
    captions = [body["caption"].split("\n")[0] for body in fake.of("sendWidget")]
    assert captions == ["Quiz 1", "Quiz 2", "Quiz 3"]
    assert [body["text"] for body in fake.sent[1:]] == [f"Quiz 4 {NOTE}", f"Quiz 0 {NOTE}"]


def test_slash_applice_sends_the_chat_s_last_applice(services):
    fake = BotApi()
    first, last = _applice(services, title="First"), _applice(services, title="Last")

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        await bridge.process_update(_update(2, OWNER_TG, "/applice"))       # no chat yet
        state = bridge.load_state()
        state.conversation_id = services.conversations.create_conversation(title="Telegram")["id"]
        bridge.save_state(state)
        services.conversations.add_message(state.conversation_id, "assistant", "a", attachments=[card(first)])
        services.conversations.add_message(state.conversation_id, "assistant", "b", attachments=[card(last)])
        await bridge.process_update(_update(3, OWNER_TG, "/applice"))
        bridge._confidential = lambda conversation_id: True
        await bridge.process_update(_update(4, OWNER_TG, "/applice"))
        return bridge.help_text()

    help_text = run(scenario())
    assert fake.sent[0]["text"] == "No AppliCE in this chat yet."
    assert [body["caption"].split("\n")[0] for body in fake.of("sendWidget")] == ["Last"]
    assert fake.sent[-1]["text"] == str(withheld_notice()) and len(fake.of("sendWidget")) == 1   # confidential
    assert "/applice sends here the last AppliCE of this chat." in help_text


# --------------------------------------------------------------------------- #
# What is sent instead
# --------------------------------------------------------------------------- #

def test_a_too_big_applice_goes_as_a_marked_png_snapshot(services, monkeypatch):
    fake = BotApi()
    asked = _snapshots(monkeypatch, (_png(), "image/png", "big.png"))
    lines = "\n".join(f"{i}. ⬜ " + "".join(chr(0x4e00 + (i * 7919 + j * 104729) % 20000) for j in range(120))
                      for i in range(1, 300))
    big = _applice(services, [{"path": "tracker.md", "content": f"# Big list\n{lines}"}], "tracker", "Big list")

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        await bridge.deliver(OWNER_CHAT, "Here.", [card(big)])

    run(scenario())
    assert not fake.of("sendWidget") and asked and "index.html" in asked[0][0]
    method, content = _upload(fake)
    assert method == "sendPhoto" and DIGITAL_SOURCE_TYPE.encode() in content      # the AI-generated mark (2A)
    assert f"Big list {NOTE}".encode() in content and b"You are talking to CarlEgid" in content


def test_a_kind_without_a_runtime_and_a_tall_picture(services, monkeypatch):
    fake = BotApi()
    _snapshots(monkeypatch, (_png(100, 4000), "image/png", "page.png"))
    page = _applice(services, [{"path": "index.html", "content": "<h1>Hello</h1>"}], "page", "Hello page")

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        await bridge.deliver(OWNER_CHAT, "Here.", [card(page)])

    run(scenario())
    assert not fake.of("sendWidget") and _upload(fake)[0] == "sendDocument"   # sides over 1:20: a document
    assert sender.photo_size_ok(_png()) and not sender.photo_size_ok(_png(100, 4000))
    assert not sender.photo_size_ok(b"GIF89a")


def test_any_api_error_sends_the_snapshot_and_a_missing_method_is_not_asked_again(services, monkeypatch, caplog):
    fake = BotApi()
    _snapshots(monkeypatch, (b"%PDF-1.7 page", "application/pdf", "capitals.pdf"))
    made = _applice(services)

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        fake.refuse["sendWidget"] = (400, "Bad Request: INPUT_MEDIA_WIDGET_HTML_INVALID")
        await bridge.deliver(OWNER_CHAT, "One.", [card(made)])
        fake.refuse["sendWidget"] = (404, "Not Found: method not found")
        await bridge.deliver(OWNER_CHAT, "Two.", [card(made)])
        await bridge.deliver(OWNER_CHAT, "Three.", [card(made)])          # off until a restart: today's behaviour
        before = len(fake.of("sendWidget"))
        del fake.refuse["sendWidget"]
        await bridge.open()
        await bridge.deliver(OWNER_CHAT, "Four.", [card(made)])
        return before

    assert run(scenario()) == 2 and len(fake.of("sendWidget")) == 3
    assert [method for method, _ in fake.uploads] == ["sendDocument", "sendDocument"]
    assert b"%PDF-1.7 page" in fake.uploads[0][1]


def test_with_no_tool_for_a_snapshot_a_short_text_says_so(services, monkeypatch):
    fake = BotApi()
    _snapshots(monkeypatch, None)
    long_quiz = "# Capitals\n" + "".join(f"## Capital number {i}?\n- [ ] No\n- [x] Yes\n" for i in range(200))
    made = _applice(services, [{"path": "quiz.md", "content": long_quiz}])
    fake.refuse["sendWidget"] = (400, "Bad Request: INPUT_MEDIA_WIDGET_TOO_LARGE")

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        return await bridge.widgets.send(OWNER_CHAT, made["id"], bridge.load_state())

    assert run(scenario()) == "summary"
    text = fake.sent[-1]["text"]
    assert text.startswith("# Capitals") and "…" in text and len(text) < 1500 + 400
    assert f"Capitals {NOTE}" in text and "You are talking to CarlEgid" in text and not fake.uploads


def test_a_board_shows_its_columns_as_the_viewers_left_them(services):
    from engine.assistant.artifacts.kinds import kanban
    from engine.assistant.artifacts.kinds.kanban_text import signature
    from engine.assistant.artifacts.runtime.db import ArtifactDatabase

    fake = BotApi()
    source = "# Trip\n## To do\n- Book the flight\n## Done\n- Pack"
    board = _applice(services, [{"path": "kanban.md", "content": source}], "board", "Trip")
    moved = [{"id": "todo", "title": "To do", "cards": []},
             {"id": "done", "title": "Done", "cards": [{"id": "s1", "text": "Book the flight", "tags": [], "due": ""},
                                                       {"id": "s2", "text": "Pack", "tags": [], "due": ""}]}]
    sig = signature(kanban.load({"kanban.md": source}))
    ArtifactDatabase(services.database).set(board["id"], "board", "state", {"columns": moved, "sig": sig}, "page")

    async def scenario():
        bridge = await paired_bridge(services, fake, applice_widgets=True)
        await bridge.deliver(OWNER_CHAT, "Here.", [card(board)])

    run(scenario())
    data = json.loads(fake.of("sendWidget")[0]["html"].split("var D=", 1)[1].split(";\n", 1)[0])
    assert data["c"] == [["To do", []], ["Done", [["Book the flight", "", []], ["Pack", "", []]]]]
