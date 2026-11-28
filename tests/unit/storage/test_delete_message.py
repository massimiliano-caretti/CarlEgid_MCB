"""
The bin under a message (ConversationStore.delete_message, DELETE /api/conversations/{id}/messages/{message_id}):

  - a user message goes alone, the answer after it stays;
  - an answer goes with its whole turn (tool call + tool result + final text) and its hidden earlier versions;
  - nothing of another chat changes; an unknown id or one of another chat is None.
The route: tests/unit/api/routes/chat/test_delete_message_route.py.
"""

from __future__ import annotations

import pytest


def chat_with_tool_turn(store):
    """question -> (tool call, tool result, final answer) -> second question -> answer."""
    chat = store.create_conversation(title="Bin")
    first = store.add_message(chat["id"], "user", "what time is it?")
    call = store.add_message(chat["id"], "assistant", "", tool_calls=[{"id": "c1", "function": {"name": "clock"}}])
    result = store.add_message(chat["id"], "tool", "15:30", tool_call_id="c1", tool_name="clock")
    final = store.add_message(chat["id"], "assistant", "It is 15:30.")
    second = store.add_message(chat["id"], "user", "thanks")
    reply = store.add_message(chat["id"], "assistant", "You are welcome.")
    return chat["id"], [first, call, result, final, second, reply]


def visible_ids(store, conversation_id):
    return [m["id"] for m in store.list_messages(conversation_id)]


def test_user_message_goes_alone(services):
    store = services.conversations
    chat_id, (first, call, result, final, second, reply) = chat_with_tool_turn(store)
    store.list_messages(chat_id)                                     # cached: the deletion must invalidate it
    removed = store.delete_message(chat_id, second["id"])
    assert removed["deleted"] == [second["id"]]
    assert visible_ids(store, chat_id) == [first["id"], call["id"], result["id"], final["id"], reply["id"]]


@pytest.mark.parametrize("clicked", [1, 2, 3])
def test_answer_goes_with_its_whole_turn(services, clicked):
    store = services.conversations
    chat_id, messages = chat_with_tool_turn(store)
    first, call, result, final, second, reply = messages
    removed = store.delete_message(chat_id, messages[clicked]["id"])
    assert removed["deleted"] == [call["id"], result["id"], final["id"]]
    assert removed["from_seq"] == call["seq"]
    assert visible_ids(store, chat_id) == [first["id"], second["id"], reply["id"]]


def test_last_answer_and_its_hidden_versions_go(services):
    store = services.conversations
    chat_id, (*_, second, reply) = chat_with_tool_turn(store)
    store.archive_answer_variant(chat_id, second)                    # regenerate: the first answer becomes a version
    newer = store.add_message(chat_id, "assistant", "Anytime.")
    assert store.variants_info(chat_id, second["id"])["total"] == 2
    removed = store.delete_message(chat_id, newer["id"])
    assert set(removed["deleted"]) == {newer["id"], reply["id"]}
    assert store.get_message(reply["id"]) is None
    assert store.variants_info(chat_id, second["id"])["total"] == 1
    assert visible_ids(store, chat_id)[-1] == second["id"]


def test_other_chats_untouched_and_unknown_ids(services):
    store = services.conversations
    chat_id, messages = chat_with_tool_turn(store)
    other_id, other_messages = chat_with_tool_turn(store)
    assert store.delete_message(chat_id, other_messages[0]["id"]) is None      # a message of another chat
    assert store.delete_message(chat_id, "missing") is None
    store.delete_message(chat_id, messages[3]["id"])
    assert visible_ids(store, other_id) == [m["id"] for m in other_messages]
