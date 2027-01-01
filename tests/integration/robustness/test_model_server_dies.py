"""
Fault injection (a): the model server dies in the middle of a chat turn.

Whole turns through ChatRunner with a fake model whose stream breaks (RemoteProtocolError after some text) or whose
server refuses the connection (ConnectError). Every case ends with: the person's message and what the turn did
before the fault (tool results, written files) intact, an honest last message (what failed, never a success), no
journal row left behind, and the next turn working once the server is back.
"""

from __future__ import annotations

import httpx
import pytest

from engine.agents.chat.runner import ChatRunner
from engine.agents.loop import model_stall
from engine.storage.temporary_chat import chat_folder
from tests.support.fault_turns import conversation_of, messages, of_type, offline_turns, request, run_turn
from tests.unit.agents.runs.test_crash_resume import journal_rows, tool_call_chunk

LOST = "the connection to the model server was lost"
SUCCESS_WORDS = ("Done.", "All good")


async def _drop():
    raise httpx.RemoteProtocolError("Server disconnected without sending a response.")


async def _refuse():
    raise httpx.ConnectError("All connection attempts failed")


@pytest.fixture()
def server(services, monkeypatch):
    """The server's state as the retry sees it: down (is_available False) unless a test brings it back."""
    state = {"up": False}

    async def is_available():
        return state["up"]

    async def unload_model(name):
        return None

    services.ollama.is_available = is_available
    services.ollama.unload_model = unload_model
    monkeypatch.setattr(model_stall, "SERVER_BACK_S", 0.1)    # how long the retry waits for the server
    return state


def _assistant_texts(services, conversation_id):
    return [m["content"] for m in messages(services, conversation_id) if m["role"] == "assistant" and m["content"]]


def _ended_honestly(events, services, conversation_id, reason=LOST):
    assert events[-1]["type"] == "done"
    assert of_type(events, "error"), "the client is told the turn failed"
    last = _assistant_texts(services, conversation_id)[-1]
    assert reason in last and "I could not finish this answer" in last
    assert not any(word in last for word in SUCCESS_WORDS)
    assert journal_rows(services) == []                    # an error is not an interrupted turn: nothing to resume


def test_the_stream_breaks_mid_answer_and_the_server_stays_down(services, server):
    offline_turns(services, [[{"message": {"content": "The notes say "}}, _drop], [_refuse]])
    runner = ChatRunner(services)
    events = run_turn(runner, request())
    conversation_id = conversation_of(events)
    _ended_honestly(events, services, conversation_id)
    rows = messages(services, conversation_id)
    assert rows[0]["role"] == "user" and rows[0]["content"] == "Read notes.txt and summarise it"
    assert "even after trying again" in rows[-1]["content"]           # the one retry happened and says so
    assert of_type(events, "message_withdrawn") or "The notes say" not in rows[-1]["content"]


def test_a_refused_connection_at_the_start_never_reaches_the_tools(services, server):
    scripted = offline_turns(services, [[_refuse], [_refuse]])
    runner = ChatRunner(services)
    events = run_turn(runner, request())
    conversation_id = conversation_of(events)
    _ended_honestly(events, services, conversation_id)
    assert not of_type(events, "tool_call") and len(scripted.calls) == 2


def test_one_drop_with_the_server_back_completes_the_answer(services, server):
    server["up"] = True
    offline_turns(services, [[{"message": {"content": "The notes say "}}, _drop],
                             [{"message": {"content": "The notes say hello."}, "done": True}]])
    runner = ChatRunner(services)
    events = run_turn(runner, request())
    conversation_id = conversation_of(events)
    assert not of_type(events, "error") and events[-1]["type"] == "done"
    assert _assistant_texts(services, conversation_id) == ["The notes say hello."]     # the cut segment is not kept


def test_a_drop_after_a_write_keeps_the_file_and_the_partial_text(services, server, isolated_settings):
    """After a tool with side effects nothing is retried: what was written stays, the message says the rest failed."""
    content = "line one\nline two\n"
    services.settings.interface.artifact_proactive = False    # a file written by write_file, not a proposed AppliCE
    offline_turns(services, [[tool_call_chunk("write_file", {"path": "report.txt", "content": content})],
                             [{"message": {"content": "I wrote the report and "}}, _drop]],
                  tools=("write_file",))
    runner = ChatRunner(services)
    events = run_turn(runner, request("Write the report"))
    conversation_id = conversation_of(events)
    _ended_honestly(events, services, conversation_id)
    report = chat_folder(isolated_settings.paths.workspace_dir, conversation_id, "workspace") / "report.txt"
    assert report.read_text() == content                                # the work before the fault is intact
    rows = messages(services, conversation_id)
    tool_rows = [m for m in rows if m["role"] == "tool"]
    assert len(tool_rows) == 1 and tool_rows[0]["tool_ok"] and "File created" in tool_rows[0]["content"]
    last = rows[-1]["content"]
    assert last.startswith("I wrote the report and") and "even after trying again" not in last


def test_the_next_turn_after_the_outage_sees_the_history(services, server):
    """Resuming: once the server is back, the next message is answered with the failed turn's history in the prompt."""
    scripted = offline_turns(services, [[tool_call_chunk("read_file", {"path": "notes.txt"})], [_refuse], [_refuse],
                                        [{"message": {"content": "Here it is again."}, "done": True}]])
    runner = ChatRunner(services)
    first = run_turn(runner, request())
    conversation_id = conversation_of(first)
    _ended_honestly(first, services, conversation_id)
    server["up"] = True
    second = run_turn(runner, request("Try again please", conversation_id=conversation_id))
    assert not of_type(second, "error") and second[-1]["type"] == "done"
    assert _assistant_texts(services, conversation_id)[-1] == "Here it is again."
    sent = scripted.calls[-1]
    assert any(m.get("role") == "tool" for m in sent)                  # the first turn's tool result is in the history
    assert any(LOST in str(m.get("content")) for m in sent if m.get("role") == "assistant")
    user_rows = [m["content"] for m in messages(services, conversation_id) if m["role"] == "user"]
    assert user_rows == ["Read notes.txt and summarise it", "Try again please"]
