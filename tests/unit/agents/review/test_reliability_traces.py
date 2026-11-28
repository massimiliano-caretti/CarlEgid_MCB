"""
Reliability fixes (audit against "Engineering Reliable Coding Agents"), traces and verifier crashes:

  8. traces for turns that ended badly                    agent_loop (step limit, stuck), review/coordinator.py
  9. verifier crashes reported as "not verified"          review/evidence_port.record_check_crash
 10. false-done rate (claims in the task state)           review/coordinator.claims_state

Multi-turn tests go through the real ChatRunner with a scripted model (tests/support/reliability_chat.py).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.coding.verification.evidence import EvidenceLog
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import ToolContext

from tests.support.reliability_chat import (FAIL_OUTPUT, MODEL, PASS_OUTPUT, TARGETED_OUTPUT, assert_clean,
                                            call_chunk, drain, final_chunk, offline, run, SequenceTool)


# --------------------------------------------------------------------------- #
# 8. Traces for turns that ended badly; 10. claims in the task state
# --------------------------------------------------------------------------- #

def test_step_limit_turn_writes_its_trace(services):
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import EphemeralTranscript

    services.settings.agent.trace = "errors"
    model = ModelInfo(name="m", capabilities=["tools"], context_length=8192)

    def always_a_tool(model_name, messages, tools=None, think=None, options=None):
        async def stream():
            yield call_chunk("read_file", {"path": "x.txt"})
        return stream()
    services.ollama.chat_stream = always_a_tool

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}
    services.memory_planner.options_for = options_for

    async def emit(event):
        pass

    async def prompt():
        return PromptParts("You are a test agent.", "time: now")
    context = ToolContext(conversation_id="chat-trace", model_name="m", services=services, emit=emit)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[SequenceTool("read_file", [("x", True)], read_only=True)],
                                           max_steps=2, initial_analysis=False),
                     EphemeralTranscript("Read it", 32768), context, prompt)
    run(loop.run())
    assert loop.stop_reason == "step_limit" and loop.trace.written
    records = [json.loads(line) for line in loop.trace.path.read_text().splitlines()]
    assert any(r.get("kind") == "step_limit" for r in records)


def test_trace_retention_has_a_total_size_cap(tmp_path):
    import os
    import time

    from engine.agents.runs.turn_trace import clean_old_traces

    folder = tmp_path / "chat"
    folder.mkdir()
    now = time.time()
    for index in range(4):
        path = folder / f"t{index}.jsonl"
        path.write_bytes(b"x" * 400_000)
        os.utime(path, (now - 1000 + index, now - 1000 + index))
    assert clean_old_traces(tmp_path, 30, force=True, max_total_mb=1) == 2       # 1.6 MB -> the 2 oldest go
    assert sorted(p.name for p in folder.iterdir()) == ["t2.jsonl", "t3.jsonl"]
    assert services_settings_defaults()


def services_settings_defaults():
    from engine.core.settings import AgentSettings

    defaults = AgentSettings()
    assert defaults.trace_keep_days == 30 and defaults.trace_max_total_mb == 500
    return True


class FakeConversations:
    def __init__(self):
        self.messages = [{"id": "a1", "role": "assistant", "content": "done"}]
        self.attachments = {}

    def list_messages(self, conversation_id):
        return self.messages

    def append_attachment(self, message_id, attachment):
        self.attachments.setdefault(message_id, []).append(attachment)


class FakeTranscript:
    def __init__(self, conversations):
        self.conversations = conversations

    def add_assistant(self, content, thinking, tool_calls, model, message_id):
        message = {"id": message_id, "role": "assistant", "content": content}
        self.conversations.messages.append(message)
        return message


def _coding_loop(tmp_path, outputs, name="chat-claims"):
    from engine.agents.runs.turn_trace import TurnTrace

    parts = {}
    loop = SimpleNamespace(tool_log=[("edit_file", True), ("run_tests", True)], tool_outputs=["ok", *outputs],
                           modified_files=[], closed_by_system=False, requirements=None,
                           trace=TurnTrace(tmp_path / "traces", name, "errors"),
                           task_recorder=SimpleNamespace(set_part=parts.__setitem__), check_crashes=[])
    services = SimpleNamespace(conversations=FakeConversations(), working_memory=SimpleNamespace(get=lambda cid: ""))

    async def status(text):
        pass
    context = SimpleNamespace(conversation_id=name, services=services, project_root=tmp_path, code_root=tmp_path,
                              status=status)
    return loop, context, parts


def test_claims_go_to_the_task_state_and_contradicted_claims_write_the_trace(tmp_path):
    from engine.agents.review.coordinator import finish_coding_turn

    async def emit(event):
        pass
    loop, context, parts = _coding_loop(tmp_path, [TARGETED_OUTPUT])
    outcome = run(finish_coding_turn(loop, context, transcript=FakeTranscript(context.services.conversations),
                                     user_text="x", final_text="Fixed: all tests pass.", model_name="m", level="light",
                                     emit=emit, modified=False))
    assert parts["claims"]["claimed_done"] is True and parts["claims"]["unsupported"] >= 1
    assert "Supported only for 1 targeted tests" in outcome.correction
    assert not loop.trace.written                                       # unsupported only: not a "bad end" by itself

    loop, context, parts = _coding_loop(tmp_path, [FAIL_OUTPUT], name="chat-contradicted")
    run(finish_coding_turn(loop, context, transcript=FakeTranscript(context.services.conversations), user_text="x",
                           final_text="Fixed: all tests pass.", model_name="m", level="light", emit=emit, modified=False))
    assert parts["claims"]["contradicted"] >= 1
    assert loop.trace.written
    assert any(json.loads(line).get("kind") == "claims_contradicted" for line in loop.trace.path.read_text().splitlines())

    loop, context, parts = _coding_loop(tmp_path, [PASS_OUTPUT], name="chat-honest")
    run(finish_coding_turn(loop, context, transcript=FakeTranscript(context.services.conversations), user_text="x",
                           final_text="I ran the tests.", model_name="m", level="light", emit=emit, modified=False))
    assert parts["claims"]["claimed_done"] is False


# --------------------------------------------------------------------------- #
# 9. Verifier crashes are "not verified" (multi-turn through the chat runner)
# --------------------------------------------------------------------------- #

def test_review_layer_crash_is_recorded_as_not_verified(tmp_path, monkeypatch):
    from engine.agents.review import coordinator

    async def exploding(*args, **kwargs):
        raise RuntimeError("reviewer exploded")

    async def emit(event):
        pass
    monkeypatch.setattr(coordinator, "review_coding_turn", exploding)
    loop, context, _ = _coding_loop(tmp_path, [PASS_OUTPUT], name="chat-review-crash")
    outcome = run(coordinator.finish_coding_turn(loop, context, user_text="x", final_text="Done.", model_name="m",
                                                 level="standard", emit=emit, modified=True))
    assert outcome.final_text == "Done."                                 # the answer stays
    assert loop.check_crashes and "review layer: RuntimeError: reviewer exploded" in loop.check_crashes[0]["params"]["error"]


def test_final_verification_crash_is_recorded(tmp_path):
    from engine.coding.verification import loop_hooks

    class Exploding:
        generation, final_generation = 2, 0
        evidence = EvidenceLog()

        async def finalize(self):
            raise RuntimeError("coverage plugin exploded")
    loop, _, _ = _coding_loop(tmp_path, [PASS_OUTPUT], name="chat-gate")
    loop.verification = Exploding()
    assert run(loop_hooks.turn_end_gate(loop)) is False
    assert loop.check_crashes and "check crashed" in loop.check_crashes[0]["text"]
    assert "final verification: RuntimeError: coverage plugin exploded" in loop.check_crashes[0]["params"]["error"]
    assert loop.trace.problems == 1


def test_multi_turn_verifier_crash_shows_not_verified(services, monkeypatch):
    from engine.coding.workspace import project_hooks

    async def no_report(*args, **kwargs):
        return ""

    async def explode(*args, **kwargs):
        raise RuntimeError("hook runner exploded")
    monkeypatch.setattr(AgentLoop, "_project_hooks", lambda self: object())
    monkeypatch.setattr(project_hooks, "run_after_edit", no_report)
    monkeypatch.setattr(project_hooks, "run_before_finish", explode)
    run_tests = SequenceTool("run_tests", [(PASS_OUTPUT, True)])
    scripted = offline(services, [], [services.tools.get("write_file"), run_tests])
    runner = ChatRunner(services)

    def turn_script(content):
        return [[call_chunk("write_file", {"path": "calc.py", "content": content})], [call_chunk("run_tests", {})],
                [final_chunk("Done: all tests pass.")]]

    async def scenario():
        scripted.scripts = turn_script("def div(a, b):\n    return a / b\n")
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message="Fix calc.py so the tests pass",
                                                               model=MODEL, verification="light", language="en",
                                                               full_access=True)))
        conversation_id = first[0]["conversation"]["id"]
        scripted.scripts = turn_script("def div(a, b):\n    return a / b if b else None\n")
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id,
                                                                message="Now handle b == 0 in calc.py too", model=MODEL,
                                                                verification="light", language="en", full_access=True)))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, first, second

    conversation_id, first, second = run(scenario())
    assert_clean(first, second)
    for events in (first, second):
        cards = [e["file"] for e in events if e["type"] == "attachment" and e["file"].get("kind") == "verification"]
        assert cards and cards[-1]["status"] != "ok"
        assert any("check crashed" in row["text"] and "hook runner exploded" in row["text"] for row in cards[-1]["skipped"])
        assert any(row.get("key") == "Not verified: the check crashed ({error})" for row in cards[-1]["skipped"])
        reports = [e["file"] for e in events if e["type"] == "attachment" and e["file"].get("kind") == "delivery_report"]
        assert reports and any("check crashed" in row["text"] for row in reports[-1]["limits"])
    messages = services.conversations.list_messages(conversation_id)
    corrections = [m["content"] for m in messages if m["role"] == "assistant"
                   and "Automatic check of the report" in (m.get("content") or "")]
    assert len(corrections) == 2 and all("check crashed" in text for text in corrections)
    runs = runner.task_store.runs(conversation_id)
    assert len(runs) == 2 and all(runner.task_store.state(r["id"]).get("claims", {}).get("claimed_done") for r in runs)
