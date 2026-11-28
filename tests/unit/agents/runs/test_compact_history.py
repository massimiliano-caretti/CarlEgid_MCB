"""
The compact history of a program request (engine/agents/runs/compact_history.py, agent.program_request_compact_context,
off by default). The live case of 2026-11-25: a program request in a person's chat was sent with 157 messages of
personal talk.

The anchor (pure), and through the real ChatRunner: with the switch on, a program request's requests carry only its
last exchanges and stay prefix extensions of one another inside the turn; the next ordinary turn sees the whole history
as before; with the switch off the program request sees it too.
"""

from __future__ import annotations

import asyncio
import json

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.runs import compact_history
from engine.agents.runs.compact_history import anchor_seq
from engine.tools.framework.base import Tool, ToolResult
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

PROGRAM = "draw a snowy mountain using Python"


def _history(exchanges: int, words: int = 5) -> list[dict]:
    rows, seq = [], 0
    for index in range(exchanges):
        for role in ("user", "assistant"):
            seq += 1
            rows.append({"id": f"{role}{index}", "seq": seq, "role": role, "content": " ".join(["word"] * words)})
    return rows


def test_the_anchor_keeps_the_request_and_the_last_exchanges():
    history = _history(10)
    assert anchor_seq(history, "user9", 3, 6000) == history[12]["seq"]        # exchanges 6, 7, 8 and the request
    assert anchor_seq(history, "user9", 0, 6000) == history[18]["seq"]        # the request alone
    assert anchor_seq(history, "user9", 3, 0) == history[18]["seq"]           # no room for an earlier one
    assert anchor_seq(history, None, 2, 6000) == history[14]["seq"]           # the last user message is the request
    long = _history(10, words=2000)
    assert anchor_seq(long, "user9", 3, 6000) == long[16]["seq"]              # one exchange (~5700) fits the tokens
    assert anchor_seq([], "x", 3, 6000) is None


def test_step_notes_are_never_a_start():
    history = _history(3)
    history.insert(4, {"id": "note", "seq": 4.001, "role": "user", "content": "[note]", "step_note": True})
    assert anchor_seq(history, "user2", 1, 6000) == history[2]["seq"]


def test_off_by_default_and_only_outside_a_code_folder(services):
    assert compact_history.for_turn(services.settings, True, False, False) is None
    services.settings.agent.program_request_compact_context = True
    assert compact_history.for_turn(services.settings, True, False, False) is not None
    assert compact_history.for_turn(services.settings, True, True, False) is None     # a code folder: its history
    assert compact_history.for_turn(services.settings, False, False, False) is None
    assert compact_history.for_turn(services.settings, True, False, True) is None     # a plan


class ScriptTool(Tool):
    name = "run_python"
    description = "Runs a Python script"
    input_schema = {"type": "object", "properties": {"code": {"type": "string"}}, "required": []}
    read_only = True

    async def run(self, arguments, context):
        return ToolResult(output="Exit code: 0")


def _chat(services, setting):
    services.settings.agent.program_request_compact_context = setting
    services.settings.agent.program_request_compact_turns = 2
    services.permissions.set_policy(ScriptTool.name, "auto")
    scripted = offline(services, [], [ScriptTool()])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)

    def turn(message, scripts):
        scripted.scripts = list(scripts)
        start = len(scripted.calls)
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message=message, model=MODEL, language="en", verification="light"))))
        assert events[-1]["type"] == "done"
        return scripted.calls[start:]
    return turn


def _users(messages):
    return [str(m.get("content") or "") for m in messages if m["role"] == "user"]


def _talk(turn):
    for index in range(5):
        turn(f"tell me about your day number {index}", [[final_chunk(f"My day {index} was fine.")]])


def test_a_program_request_sees_only_its_last_exchanges_and_the_next_turn_all(services):
    turn = _chat(services, True)
    _talk(turn)
    requests = turn(PROGRAM, [[call_chunk("run_python", {"code": "x"})], [final_chunk("Here it is.")]])
    first = _users(requests[0])
    assert not any("number 0" in text or "number 2" in text for text in first)
    assert any("number 3" in text for text in first) and any("number 4" in text for text in first)
    assert compact_history.NOTE in json.dumps(requests[0], ensure_ascii=False)
    one, two = (json.dumps(request, ensure_ascii=False) for request in requests[:2])
    assert two.startswith(one[:-1])                                         # a prefix extension inside the turn
    after = turn("thank you", [[final_chunk("You're welcome.")]])
    assert any("number 0" in text for text in _users(after[0]))              # the chat's window: as before
    assert compact_history.NOTE not in json.dumps(after[0], ensure_ascii=False).split("thank you")[-1]


def test_off_the_program_request_sees_the_whole_history(services):
    turn = _chat(services, False)
    _talk(turn)
    requests = turn(PROGRAM, [[final_chunk("Here it is.")]])
    assert any("number 0" in text for text in _users(requests[0]))
    assert compact_history.NOTE not in json.dumps(requests[0], ensure_ascii=False)
