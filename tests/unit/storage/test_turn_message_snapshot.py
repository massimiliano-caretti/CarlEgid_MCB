"""
The turn's read-only message snapshot (I217 M1 d): engine/storage/conversation_store/views.py (message_view, frozen
messages) and turn_snapshot.py (one read of the chat per turn, kept current), and a whole chat turn reading its chat
once instead of ~20 times.
"""

from __future__ import annotations

import asyncio
import copy
import json
import pickle

import pytest

from engine.storage.conversation_store import ConversationStore, turn_snapshot
from engine.storage.conversation_store.views import FrozenList, FrozenMessage, freeze_message
from engine.storage.database import Database


@pytest.fixture
def store(tmp_path):
    return ConversationStore(Database(tmp_path / "carlegid.db"))


def _chat(store, count=4):
    chat = store.create_conversation(model="m")["id"]
    for number in range(count):
        store.add_message(chat, "user" if number % 2 == 0 else "assistant", f"message {number}",
                          attachments=[{"id": f"a{number}", "kind": "file", "name": f"f{number}.txt"}])
    return chat


def test_a_frozen_message_refuses_every_change_and_copies_into_an_ordinary_one():
    message = freeze_message({"id": "1", "role": "user", "content": "hi", "tool_calls": [{"function": {"name": "x"}}],
                              "attachments": [{"name": "a.txt"}]})
    for change in (lambda: message.__setitem__("content", "no"), lambda: message.pop("content"),
                   lambda: message.update(content="no"), lambda: message["attachments"].append({}),
                   lambda: message["attachments"][0].__setitem__("description", "x"),
                   lambda: message["tool_calls"][0]["function"].clear(), message.clear):
        with pytest.raises(TypeError):
            change()
    assert isinstance(message, dict) and isinstance(message["attachments"], list)
    assert json.loads(json.dumps(message))["attachments"] == [{"name": "a.txt"}]
    changed = {**message, "content": "yes"}                         # the way a reader makes its own version
    assert changed["content"] == "yes" and message["content"] == "hi"
    for plain in (copy.copy(message), copy.deepcopy(message), pickle.loads(pickle.dumps(message)), dict(message)):
        assert type(plain) is dict and plain == message
    deep = copy.deepcopy(message)
    deep["attachments"].append({"name": "b"})                       # a deep copy is fully changeable
    assert type(deep["attachments"]) is list and len(message["attachments"]) == 1
    assert type(message["attachments"] + [1]) is list and not isinstance(copy.copy(message["attachments"]), FrozenList)


def test_the_view_is_reused_extended_by_appends_and_read_again_after_any_other_change(store):
    chat = _chat(store)
    first = store.message_view(chat)
    assert first.full and [m["content"] for m in first.messages] == [f"message {n}" for n in range(4)]
    assert all(isinstance(m, FrozenMessage) for m in first.messages)
    assert store.message_view(chat, first) is first                 # nothing changed: nothing read, nothing frozen
    added = store.add_message(chat, "user", "message 4")
    second = store.message_view(chat, first)
    assert not second.full and second.messages[:4] == first.messages and second.messages[4]["id"] == added["id"]
    assert second.messages[0] is first.messages[0]                  # the earlier messages are shared, not copied
    store.set_message_stats(added["id"], {"tokens": 3})             # not an append: the chat is read again
    third = store.message_view(chat, second)
    assert third.full and third.messages[-1]["stats"] == {"tokens": 3}
    store.delete_messages_from(chat, added["id"])
    assert [m["content"] for m in store.message_view(chat, third).messages][-1] == "message 3"
    other = _chat(store, 2)
    assert store.message_view(other, third).full                   # another chat's view never serves this one


def test_the_view_equals_list_messages_and_list_messages_stays_mutable(store):
    chat = _chat(store, 6)
    view = store.message_view(chat)
    listed = store.list_messages(chat)
    assert [dict(m) for m in view.messages] == listed
    listed[0]["content"] = "changed by a caller"                    # the old contract: fresh, changeable copies
    listed[0]["attachments"].append({"name": "extra"})
    assert store.list_messages(chat)[0]["content"] == "message 0"
    assert store.message_view(chat, view).messages[0]["attachments"] == [{"id": "a0", "kind": "file", "name": "f0.txt"}]


def test_chat_messages_uses_the_turn_snapshot_only_for_its_own_chat(store):
    chat, other = _chat(store), _chat(store)
    services = type("Services", (), {"conversations": store})()
    assert type(turn_snapshot.chat_messages(services, chat)[0]) is dict        # outside a turn: list_messages
    snapshot, token = turn_snapshot.begin(store, chat)
    try:
        first = turn_snapshot.chat_messages(services, chat)
        assert isinstance(first[0], FrozenMessage)
        first.append("a reader's own list")                         # a new list every call: never shared
        assert len(turn_snapshot.chat_messages(store, chat)) == 4
        assert type(turn_snapshot.chat_messages(services, other)[0]) is dict   # another chat: list_messages
        store.add_message(chat, "assistant", "appended")
        assert turn_snapshot.chat_messages(services, chat)[-1]["content"] == "appended"

        async def in_a_thread():
            return await asyncio.to_thread(turn_snapshot.chat_messages, services, chat)
        assert isinstance(asyncio.run(in_a_thread())[0], FrozenMessage)          # threads inherit the turn
        assert snapshot.full_reads == 1 and snapshot.calls == 4
    finally:
        turn_snapshot.end(token)
    assert turn_snapshot.current() is None
    assert turn_snapshot.begin(object(), chat) == (None, None)     # a store without views (a test fake): no snapshot


def test_the_transcript_history_keeps_the_attachments_changeable(services):
    """The context builder saves an image's description on the attachment it converts: those messages are copies."""
    from engine.agents.runs.transcripts import PersistentTranscript

    store = services.conversations
    chat = _chat(store, 2)
    store.add_message(chat, "user", "no attachment")
    snapshot, token = turn_snapshot.begin(store, chat)
    try:
        history = PersistentTranscript(services, chat)._history()
        assert type(history[0]) is dict and type(history[0]["attachments"][0]) is dict
        history[0]["attachments"][0]["description"] = "a photo"                  # as builder._has_message does
        assert isinstance(history[-1], FrozenMessage)                             # the others: the shared snapshot
        assert "description" not in PersistentTranscript(services, chat)._history()[0]["attachments"][0]
        assert snapshot.full_reads == 1
    finally:
        turn_snapshot.end(token)


def test_a_chat_turn_reads_its_chat_at_most_twice(services, tmp_path, monkeypatch):
    """A scripted turn with a tool call: ~20 whole-chat reads before (list_messages), now one (two at most)."""
    from tests.unit.agents.chat.test_turn_characterisation import drain, offline, request, text, tool_call
    from engine.agents.chat.runner import ChatRunner

    monkeypatch.chdir(tmp_path)
    listed: list[str] = []
    original_list, original_begin = ConversationStore.list_messages, turn_snapshot.begin
    snapshots: list[turn_snapshot.TurnMessages] = []

    def counted_list(self, conversation_id):
        listed.append(conversation_id)
        return original_list(self, conversation_id)

    def counted_begin(store, conversation_id):
        snapshot, token = original_begin(store, conversation_id)
        snapshots.append(snapshot)
        return snapshot, token
    monkeypatch.setattr(ConversationStore, "list_messages", counted_list)
    monkeypatch.setattr(turn_snapshot, "begin", counted_begin)
    model = offline(services, [[text("Hello! How can I help?")], [tool_call("read_file", {"path": "notes.txt"})],
                               [text("It says hello.")]])
    runner = ChatRunner(services)

    async def run():
        first = await drain(runner.stream_turn(request(message="Hi there, what is in my notes?")))
        chat = first[0]["conversation"]["id"]
        listed_first = len(listed)
        await drain(runner.stream_turn(request(chat, message="Read notes.txt and summarise it")))
        await asyncio.sleep(0.2)                                    # the after-turn work
        return chat, listed_first
    chat, listed_first = asyncio.run(run())
    reads_first = listed_first + snapshots[0].full_reads
    reads_second = len(listed) - listed_first + snapshots[1].full_reads
    assert 1 <= reads_first <= 2 and 1 <= reads_second <= 2, (reads_first, reads_second, listed)
    assert snapshots[0].calls >= 10 and snapshots[1].calls >= 15    # the readers did share the snapshot
    assert len(model.requests) >= 3
    roles = [m["role"] for m in services.conversations.list_messages(chat)]
    assert roles[:5] == ["user", "assistant", "user", "assistant", "tool"] and roles[-1] == "assistant"
