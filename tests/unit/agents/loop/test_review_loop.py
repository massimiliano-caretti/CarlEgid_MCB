"""
Review r1: defects found in the agent loop, the Intent detectors and the resume path (each test failed before its fix).
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from engine.tools.framework.base import Tool, ToolResult


class SecretTool(Tool):
    name = "type_secret"
    description = "types a secret"
    input_schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}

    def redact_arguments(self, arguments, context):
        return {**arguments, "text": "******"}

    async def run(self, arguments, context):
        return ToolResult(output="ok")


def test_truncated_tool_call_events_never_show_secret_arguments(services):
    """A tool call cut by the output limit is announced with the masked arguments, like any other call."""
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop, ModelTurn
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)

    async def prompt():
        return "system"

    loop = AgentLoop(services, AgentConfig(model=model, tools=[SecretTool()]), EphemeralTranscript("task", 4096),
                     context, prompt)
    turn = ModelTurn(tool_calls=[{"id": "c1", "name": "type_secret", "arguments": {"text": "hunter2"}}],
                     done_reason="length", eval_count=10)
    asyncio.run(loop._reject_truncated_calls(turn, {"num_ctx": 8192}))
    calls = [e for e in events if e.type == "tool_call"]
    assert calls and calls[0].data["arguments"] == {"text": "******"}
    assert "hunter2" not in repr([e.data for e in events])


def test_follow_up_detector_has_no_exponential_backtracking():
    """A short message of repeated conjunctions ("e e e ... x") must not take seconds (duplicate alternative)."""
    from engine.agents.intent.detectors import FOLLOW_UP, is_follow_up

    text = " ".join(["e"] * 19) + " zzz"
    started = time.perf_counter()
    assert not is_follow_up(text)
    assert time.perf_counter() - started < 0.2
    # The conjunction still works as before
    assert FOLLOW_UP.match("e anche per main.py")
    assert is_follow_up("ok, e poi fallo anche per utils.py")


def test_resume_with_a_malformed_saved_state_still_resumes(services):
    """An imported (untrusted) task state with a wrong shape must not break the "Continue" turn."""
    from engine.agents.runs import task_store as runs
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.runs.turn_journal import TurnJournal

    store = runs.TaskStore(services.database)
    journal = TurnJournal(services.database)
    journal.task_store = store
    conversation = services.conversations.create_conversation()
    data = {"format": runs.STATE_FORMAT, "version": runs.STATE_VERSION, "request": "fix the parser",
            "options": {}, "state": {"requirements": "not a dict", "debug": {"active": True, "failure": "   "}}}
    store.import_state(conversation["id"], None, data)
    journal.record_handoff(conversation["id"], None, "fix the parser", {})
    request = journal.prepare_resume(ChatTurnRequest(conversation_id=conversation["id"], message="continua"))
    assert request.resume and "fix the parser" in request.resume_note


def test_short_complete_answer_is_not_truncated():
    """"Hello" / "Sure" are whole answers: no truncation reminder (it made the model answer twice)."""
    from engine.agents.loop.agent_loop import looks_truncated

    for text in ("Hello", "Sure", "Ciao Marco", "  Thanks  "):
        assert not looks_truncated(text), text
    # Real cuts are still detected
    for text in ("Here are the", "Results:", "I will now update the", "First line.\nThen the"):
        assert looks_truncated(text), text
