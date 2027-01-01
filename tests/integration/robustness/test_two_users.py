"""
Fault injection (e): two accounts' turns at the same time.

Two signed-in users send a turn together on one ChatRunner. With the model queue on (the default, one request at a
time per model as OLLAMA_NUM_PARALLEL=1) the second turn waits for the model while holding its turn slot; with it off
(a server that serves both at once) the fake model holds both turns inside a model call at the same moment. Nothing crosses over: each chat belongs to its user and holds only its
user's messages, each prompt carries only its user's memories, each written file lands in its own chat's folder with
its own content, and a failure in one turn leaves the other untouched.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.agents.chat.runner import ChatRunner
from engine.storage.temporary_chat import chat_folder
from tests.support.fault_turns import answer_by_marker, conversation_of, drain, messages, of_type, offline_turns, request
from tests.unit.agents.runs.test_crash_resume import journal_rows, tool_call_chunk

ANNA_FACT, MARCO_FACT = "Anna's favourite colour is teal", "Marco's favourite colour is crimson"


@pytest.fixture()
def two_users(services):
    offline_turns(services, [], tools=("write_file", "read_file"))
    memory = services.long_term_memory
    memory.search = type(memory).search.__get__(memory)          # the real search (its text fallback, no embeddings)
    anna = services.users.register("anna", "password123-test-passphrase")
    marco = services.users.register("marco", "password123-test-passphrase")
    asyncio.run(memory.save(ANNA_FACT, "favourite colour teal", user_id=anna["id"]))
    asyncio.run(memory.save(MARCO_FACT, "favourite colour crimson", user_id=marco["id"]))
    return anna, marco


class Overlap:
    """How many model calls run at the same moment (proof that the two turns really overlapped)."""

    def __init__(self):
        self.now = self.most = 0

    async def enter(self):
        self.now += 1
        self.most = max(self.most, self.now)
        await asyncio.sleep(0.15)
        self.now -= 1


def _both(runner, anna, marco, anna_text, marco_text):
    async def scenario():
        return await asyncio.gather(
            drain(runner.stream_turn(request(f"#anna {anna_text}", user_id=anna["id"]))),
            drain(runner.stream_turn(request(f"#marco {marco_text}", user_id=marco["id"]))))
    return asyncio.run(scenario())


def _prompt_text(calls) -> str:
    return "\n".join(str(m.get("content") or "") for call in calls for m in call)


@pytest.mark.parametrize("model_queue", ["auto", "off"])
def test_two_users_at_once_never_cross_talk(services, isolated_settings, two_users, model_queue):
    anna, marco = two_users
    services.settings.server.model_queue = model_queue
    overlap = Overlap()
    seen = answer_by_marker(services, {
        "#anna": [[overlap.enter, tool_call_chunk("write_file", {"path": "notes.txt", "content": "anna's notes\n"})],
                 [overlap.enter, {"message": {"content": "Saved for #anna, and your colour is teal."}, "done": True}]],
        "#marco": [[overlap.enter, tool_call_chunk("write_file", {"path": "notes.txt", "content": "marco's notes\n"})],
                  [overlap.enter, {"message": {"content": "Saved for #marco, and your colour is crimson."},
                                   "done": True}]],
    })
    runner = ChatRunner(services)
    anna_events, marco_events = _both(runner, anna, marco, "save my notes; what is my favourite colour?",
                                      "save my notes; what is my favourite colour?")
    if model_queue == "off":
        assert overlap.most >= 2, "the two turns ran one after the other: the scenario did not overlap them"
    chats = {"anna": conversation_of(anna_events), "marco": conversation_of(marco_events)}
    assert chats["anna"] != chats["marco"]
    for name, user, other_fact, own_fact in (("anna", anna, MARCO_FACT, ANNA_FACT),
                                             ("marco", marco, ANNA_FACT, MARCO_FACT)):
        events = anna_events if name == "anna" else marco_events
        assert events[-1]["type"] == "done" and not of_type(events, "error")
        chat = services.conversations.get_conversation(chats[name])
        assert chat["user_id"] == user["id"]
        listed = [c["id"] for c in services.conversations.list_conversations(user_id=user["id"])]
        assert listed == [chats[name]]                                 # the other's chat is never listed
        rows = messages(services, chats[name])
        assert [m["content"] for m in rows if m["role"] == "user"] == [
            f"#{name} save my notes; what is my favourite colour?"]
        assert rows[-1]["content"].startswith(f"Saved for #{name},")
        assert all(("#anna" if name == "marco" else "#marco") not in m["content"] for m in rows)
        prompts = _prompt_text(seen[f"#{name}"])
        assert own_fact in prompts and other_fact not in prompts      # memories stay with their user
        notes = chat_folder(isolated_settings.paths.workspace_dir, chats[name], "workspace") / "notes.txt"
        assert notes.read_text() == f"{name}'s notes\n"                # each file in its own chat's folder
    assert journal_rows(services) == []


def test_one_users_failure_leaves_the_other_turn_whole(services, two_users):
    anna, marco = two_users
    services.settings.server.model_queue = "off"
    overlap = Overlap()

    async def refuse():
        raise httpx.ConnectError("All connection attempts failed")

    async def down():
        return False

    services.ollama.is_available = down
    services.settings.agent.model_failure_retry = False          # one failure ends the turn (no retry wait)
    answer_by_marker(services, {
        "#anna": [[overlap.enter, refuse]],
        "#marco": [[overlap.enter, {"message": {"content": "Here is your answer, #marco."}, "done": True}]],
    })
    runner = ChatRunner(services)
    anna_events, marco_events = _both(runner, anna, marco, "hello", "hello")
    assert overlap.most >= 2
    assert of_type(anna_events, "error") and not of_type(marco_events, "error")
    anna_rows = messages(services, conversation_of(anna_events))
    marco_rows = messages(services, conversation_of(marco_events))
    assert "I could not finish this answer" in anna_rows[-1]["content"]
    assert [m["content"] for m in marco_rows] == ["#marco hello", "Here is your answer, #marco."]
    assert all("could not finish" not in m["content"] for m in marco_rows)
