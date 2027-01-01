"""
One message, one reply (engine/agents/loop/single_reply.py): a fix round after
the delivered reply must not leave a second one under the same
message. The earlier reply of the turn is
withdrawn and kept as a hidden version before the new one is checked; a reply to an earlier message, a reply with no
words, a truncation nudge's continuation, a coding turn and the switch off change nothing.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import single_reply


def _loop(store, conversation_id, coding=False, on=True, nudged=False):
    events = []

    async def emit(event):
        events.append(event)

    loop = SimpleNamespace(
        _services=SimpleNamespace(conversations=store, settings=SimpleNamespace(agent=SimpleNamespace(single_reply=on))),
        _config=SimpleNamespace(coding=coding, stream_to_user=True),
        _ctx=SimpleNamespace(conversation_id=conversation_id, emit=emit, plan_mode=False, delegation_depth=0),
        _trace=None, _nudge_used=nudged)
    return loop, events


def _turn(store):
    chat = store.create_conversation(title="Talk")
    store.add_message(chat["id"], "user", "come si cura un cactus?")
    store.add_message(chat["id"], "assistant", "", tool_calls=[{"id": "c1", "name": "update_working_memory"}])
    store.add_message(chat["id"], "tool", "Working memory updated.", tool_call_id="c1", tool_name="update_working_memory")
    first = store.add_message(chat["id"], "assistant", "Un cactus vuole molta luce e poca acqua.")
    store.add_message(chat["id"], "assistant", "", tool_calls=[{"id": "c2", "name": "update_working_memory"}])
    store.add_message(chat["id"], "tool", "Working memory updated.", tool_call_id="c2", tool_name="update_working_memory")
    return chat["id"], first


def _run(loop, text):
    return asyncio.run(single_reply.replace_earlier(loop, SimpleNamespace(content=text)))


def test_the_fix_rounds_reply_replaces_the_delivered_one(services):
    store = services.conversations
    chat_id, first = _turn(store)
    loop, events = _loop(store, chat_id)
    assert _run(loop, "Al cactus basta un bicchiere d'acqua al mese, con molta luce.") == [first["id"]]
    visible = [m["id"] for m in store.list_messages(chat_id)]
    assert first["id"] not in visible                                 # hidden, never deleted: a version of the answer
    assert store.get_message(first["id"])["content"] == first["content"]
    assert store.variants_info(chat_id, store.list_messages(chat_id)[0]["id"])["total"] == 2
    assert any(getattr(event, "type", "") == "message_withdrawn" or "message_withdrawn" in repr(event)
               for event in events)


def test_a_reply_to_an_earlier_message_stays(services):
    store = services.conversations
    chat_id, first = _turn(store)
    store.add_message(chat_id, "user", "e il vaso quando si cambia?")       # written meanwhile
    loop, _ = _loop(store, chat_id)
    assert _run(loop, "Il vaso si cambia in primavera.") == []
    assert first["id"] in [m["id"] for m in store.list_messages(chat_id)]


def test_nothing_changes_without_words_on_a_nudge_in_coding_or_with_the_switch_off(services):
    store = services.conversations
    chat_id, first = _turn(store)
    for loop, text in ((_loop(store, chat_id)[0], "   "), (_loop(store, chat_id, nudged=True)[0], "...e poca acqua."),
                       (_loop(store, chat_id, coding=True)[0], "Fixed."), (_loop(store, chat_id, on=False)[0], "Ciao.")):
        assert _run(loop, text) == []
    assert first["id"] in [m["id"] for m in store.list_messages(chat_id)]


def test_the_first_reply_of_a_turn_hides_nothing(services):
    store = services.conversations
    chat = store.create_conversation(title="Talk")
    store.add_message(chat["id"], "user", "il cactus fiorisce?")
    loop, _ = _loop(store, chat["id"])
    assert _run(loop, "Sì, in giugno.") == []


def test_earlier_replies_reads_only_finals_after_the_last_message():
    messages = [{"id": "u1", "role": "user", "content": "a"}, {"id": "a1", "role": "assistant", "content": "x"},
                {"id": "u2", "role": "user", "content": "b"},
                {"id": "a2", "role": "assistant", "content": "narration", "tool_calls": [{"id": "c"}]},
                {"id": "t", "role": "tool", "content": "ok"}, {"id": "a3", "role": "assistant", "content": "reply"}]
    request, ids = single_reply.earlier_replies(messages)
    assert request["id"] == "u2" and ids == ["a3"]
