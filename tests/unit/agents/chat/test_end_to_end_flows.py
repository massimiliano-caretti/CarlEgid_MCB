"""
Five representative end-to-end flows through the real ChatRunner (C2): a chat; a coding edit -> test -> fix; a question
on a document; a memory recall; a scheduled automation.

Each flow runs three times, every run inside a time budget:
  clean    the whole turn, then the flow's own check;
  stop     the user presses Stop while the model is mid-turn: the turn ends without an error and leaves no busy chat,
           the next turn of the same chat completes the work;
  restart  the engine dies mid-turn (a new engine on the same database file, as after a crash): the turn is
           recovered as interrupted, resumed with the "[Resuming an interrupted task]" note, and completes.

The model is scripted (tests/support/reliability_chat.py); the tools are the real ones where they need no network
(write_file, read_file, recall) and fakes elsewhere (run_tests, fetch_news).
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Callable

import pytest

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.runs import turn_journal as tj
from engine.tools.framework.base import ToolResult
from tests.support.reliability_chat import (FAIL_OUTPUT, MODEL, PASS_OUTPUT, SequenceTool, call_chunk, final_chunk,
                                            offline)

BUDGET_S = 10.0                       # each run, clean or interrupted (measured: under 1 s each on this machine)
RESUME_NOTE = "[Resuming an interrupted task]"
MEMORY = {"type": "user", "name": "dog_name", "updated_at": "2026-11-01T10:00:00", "content": "The dog is called Argo."}


@dataclass
class Flow:
    name: str
    message: str
    steps: Callable[[object], list[list]]           # tmp_path -> the model's script, one chunk list per call
    tools: Callable[[object, object], list]          # (services, tmp_path) -> the tools the turn may call
    pause_at: int                                    # the model call during which the turn is interrupted
    check: Callable[..., None]                       # (services, conversation_id, scripted, tmp_path, mode)
    setup: Callable[..., None] = lambda services, tmp_path, monkeypatch: None
    automation: bool = False                         # run by the scheduler instead of the chat
    participants: list[str] = field(default_factory=list)


def _messages(services, conversation_id: str, role: str = "assistant") -> list[str]:
    return [str(m.get("content") or "") for m in services.conversations.list_messages(conversation_id)
            if m["role"] == role]


def _model_saw(scripted, text: str) -> bool:
    return any(text in str(m.get("content") or "") for messages in scripted.calls for m in messages)


# --------------------------------------------------------------------------- #
# The five flows
# --------------------------------------------------------------------------- #

def _chat_check(services, conversation_id, scripted, tmp_path, mode):
    assert _messages(services, conversation_id)[-1] == "Rome is the capital of Italy."


FIXED = "def div(a, b):\n    return a / b if b else None\n"


def _code_steps(tmp_path):
    target = str(tmp_path / "proj" / "calc.py")
    return [[call_chunk("write_file", {"path": target, "content": "def div(a, b):\n    return a // b\n"})],
            [call_chunk("run_tests", {})],
            [call_chunk("write_file", {"path": target, "content": FIXED})],
            [call_chunk("run_tests", {})],
            [final_chunk("Fixed calc.py: all tests pass.")]]


class _CalcTests(SequenceTool):
    """run_tests on the real file: they pass once calc.py handles b == 0 (whichever engine runs them)."""

    def __init__(self, target):
        super().__init__("run_tests", [], read_only=True)
        self.target = target

    async def run(self, arguments, context):
        fixed = "if b" in (self.target.read_text() if self.target.exists() else "")
        return ToolResult(output=PASS_OUTPUT if fixed else FAIL_OUTPUT, ok=fixed)


def _code_tools(services, tmp_path):
    (tmp_path / "proj").mkdir(exist_ok=True)
    return [services.tools.get("write_file"), _CalcTests(tmp_path / "proj" / "calc.py")]


def _code_check(services, conversation_id, scripted, tmp_path, mode):
    assert (tmp_path / "proj" / "calc.py").read_text() == FIXED
    assert _messages(services, conversation_id)[-1].startswith("Fixed calc.py")
    assert _model_saw(scripted, "ALL PASSED")                      # the fix was tested after the edit


def _document_setup(services, tmp_path, monkeypatch):
    (tmp_path / "report.md").write_text("# Budget\n\nThe budget for 2027 is 4.2 million euros.\n")


def _document_check(services, conversation_id, scripted, tmp_path, mode):
    assert "4.2 million euros" in _messages(services, conversation_id)[-1]
    if mode != "restart":                     # the resumed turn starts from the note, not from the old tool output
        assert _model_saw(scripted, "The budget for 2027 is 4.2 million euros.")


def _memory_setup(services, tmp_path, monkeypatch):
    async def search(query, top_k=10, min_similarity=0.3, user_id=None, **kwargs):
        return [dict(MEMORY)] if "dog" in query.lower() else []
    services.long_term_memory.search = search


def _memory_check(services, conversation_id, scripted, tmp_path, mode):
    assert _model_saw(scripted, "The dog is called Argo.")         # the recalled memory reached the model
    assert "Argo" in _messages(services, conversation_id)[-1]


def _automation_setup(services, tmp_path, monkeypatch):
    monkeypatch.setattr(services.settings.ollama, "default_model", MODEL)      # an automation names no model


def _automation_check(services, conversation_id, scripted, tmp_path, mode):
    assert "rain tomorrow" in _messages(services, conversation_id)[-1]
    assert services.conversations.get_conversation(conversation_id)["title"].startswith("⏰")   # its own chat


def _no_tools(services, tmp_path):
    return []


FLOWS = [
    Flow("chat", "What is the capital of Italy?",
         lambda tmp_path: [[final_chunk("Rome is the capital of Italy.")]], _no_tools, 0, _chat_check),
    Flow("coding", "Fix calc.py so that the tests pass", _code_steps, _code_tools, 2, _code_check),
    Flow("document", "What budget does my report give for 2027?",
         lambda tmp_path: [[call_chunk("read_file", {"path": str(tmp_path / "report.md")})],
                           [final_chunk("Your report gives 4.2 million euros for 2027.")]],
         lambda services, tmp_path: [services.tools.get("read_file")], 1, _document_check, _document_setup),
    Flow("memory", "Do you remember my dog's name?",
         lambda tmp_path: [[call_chunk("recall", {"query": "dog name"})], [final_chunk("Your dog is called Argo.")]],
         lambda services, tmp_path: [services.tools.get("recall")], 1, _memory_check, _memory_setup),
    Flow("automation", "Morning digest",
         lambda tmp_path: [[call_chunk("fetch_news", {})], [final_chunk("Today's digest: rain tomorrow.")]],
         lambda services, tmp_path: [SequenceTool("fetch_news", [("Headline: rain tomorrow", True)], read_only=True)],
         1, _automation_check, _automation_setup, automation=True),
]


# --------------------------------------------------------------------------- #
# The driver: one run of a flow, clean / stopped / restarted
# --------------------------------------------------------------------------- #

class _Pause:
    """Inserted at the start of a model call: the turn stops there until it is cancelled (or released)."""

    def __init__(self):
        self.reached, self.release = asyncio.Event(), asyncio.Event()

    async def __call__(self):
        self.reached.set()
        await self.release.wait()


def _prepare(services, flow: Flow, tmp_path, monkeypatch, steps: list[list]):
    scripted = offline(services, steps, flow.tools(services, tmp_path))
    flow.setup(services, tmp_path, monkeypatch)
    return scripted


def _conversation(services, flow: Flow) -> str | None:
    if not flow.participants:
        return None
    chat = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(chat["id"], participants=flow.participants)
    return chat["id"]


async def _collect(stream, events: list[dict]) -> None:
    async for sse in stream:
        event = json.loads(sse[6:])
        events.append(event)


def _start(runner: ChatRunner, services, flow: Flow, conversation_id: str | None, message: str, resume: bool = False,
           first: bool = True):
    """The turn as a task; returns (task, events). An automation's first turn runs through the scheduler, unattended."""
    events: list[dict] = []
    if flow.automation and first:
        from engine.assistant.scheduler.scheduler_service import RunningJob, SchedulerService
        from engine.assistant.scheduler.task_store import TaskStore

        scheduler = SchedulerService(services, TaskStore(services.database))
        scheduler.attach_runner(runner)
        task = scheduler.tasks.create(None, flow.message, "agent_task", "Write the morning digest from the news",
                                      "manual", {})
        if conversation_id:
            task = {**task, "conversation_id": conversation_id}
        job = RunningJob(id="job-1", title=flow.message, kind="agent_task", user_id=None)
        return asyncio.ensure_future(scheduler.run_agent_task(task, job)), events
    request = ChatTurnRequest(conversation_id=conversation_id, message=message, resume=resume, model=MODEL,
                              effort="fast", language="en", full_access=True)
    return asyncio.ensure_future(_collect(runner.stream_turn(request), events)), events


def _clean(events: list[dict]) -> None:
    assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]


async def _finish(task, budget: float):
    return await asyncio.wait_for(task, timeout=budget)


async def _wind_down(runner: ChatRunner) -> None:
    await asyncio.gather(*list(runner._background), return_exceptions=True)
    for task in list(runner._active.values()):
        task.cancel()
    await asyncio.sleep(0.05)


def _active_id(runner: ChatRunner) -> str:
    assert len(runner._active) == 1, runner._active
    return next(iter(runner._active))


@pytest.mark.parametrize("flow", FLOWS, ids=[flow.name for flow in FLOWS])
def test_the_flow_completes_within_its_budget(flow, services, tmp_path, monkeypatch):
    scripted = _prepare(services, flow, tmp_path, monkeypatch, flow.steps(tmp_path))

    async def scenario():
        runner = ChatRunner(services)
        started = time.monotonic()
        task, events = _start(runner, services, flow, _conversation(services, flow), flow.message)
        await _finish(task, BUDGET_S)
        conversation_id = events[0]["conversation"]["id"] if events else task.result()[0]
        await _wind_down(runner)
        return conversation_id, events, time.monotonic() - started

    conversation_id, events, seconds = asyncio.run(scenario())
    _clean(events)
    assert not events or events[-1]["type"] == "done"
    assert seconds < BUDGET_S
    flow.check(services, conversation_id, scripted, tmp_path, "clean")


@pytest.mark.parametrize("flow", FLOWS, ids=[flow.name for flow in FLOWS])
def test_stop_mid_turn_then_the_next_turn_completes(flow, services, tmp_path, monkeypatch):
    pause = _Pause()
    steps = flow.steps(tmp_path)
    steps[flow.pause_at] = [pause, *steps[flow.pause_at]]
    scripted = _prepare(services, flow, tmp_path, monkeypatch, steps)

    async def scenario():
        runner = ChatRunner(services)
        started = time.monotonic()
        task, events = _start(runner, services, flow, _conversation(services, flow), flow.message)
        await asyncio.wait_for(pause.reached.wait(), timeout=BUDGET_S)
        conversation_id = _active_id(runner)
        await runner.stop_and_wait(conversation_id)
        try:
            await _finish(task, BUDGET_S)
        except asyncio.CancelledError:                      # the scheduler's unattended turn ends cancelled
            pass
        assert not runner.is_busy(conversation_id)
        _clean(events)
        scripted.scripts = flow.steps(tmp_path)[flow.pause_at:]           # "go on": the rest of the work
        again, events2 = _start(runner, services, flow, conversation_id, "Go on, please.", first=False)
        await _finish(again, BUDGET_S)
        await _wind_down(runner)
        return conversation_id, events2, time.monotonic() - started

    conversation_id, events2, seconds = asyncio.run(scenario())
    _clean(events2)
    assert events2[-1]["type"] == "done"
    assert seconds < 2 * BUDGET_S
    flow.check(services, conversation_id, scripted, tmp_path, "stop")


@pytest.mark.parametrize("flow", FLOWS, ids=[flow.name for flow in FLOWS])
def test_an_engine_restart_mid_turn_is_resumed(flow, services, isolated_settings, tmp_path, monkeypatch):
    from engine.app.container import build_services

    pause = _Pause()
    steps = flow.steps(tmp_path)
    steps[flow.pause_at] = [pause, *steps[flow.pause_at]]
    _prepare(services, flow, tmp_path, monkeypatch, steps)

    async def scenario():
        runner = ChatRunner(services)
        started = time.monotonic()
        task, _ = _start(runner, services, flow, _conversation(services, flow), flow.message)
        await asyncio.wait_for(pause.reached.wait(), timeout=BUDGET_S)
        conversation_id = _active_id(runner)

        # --- the engine dies here: a new one on the same database file -------------------------------------
        services2 = build_services(isolated_settings)
        try:
            runner2 = ChatRunner(services2)
            recovered = tj.recover_interrupted_work(services2, runner2.journal)
            assert conversation_id in [item["conversation_id"] for item in recovered]
            scripted2 = _prepare(services2, flow, tmp_path, monkeypatch, flow.steps(tmp_path)[flow.pause_at:])
            resumed, events2 = _start(runner2, services2, flow, conversation_id, "", resume=True, first=False)
            await _finish(resumed, BUDGET_S)
            await _wind_down(runner2)
            _clean(events2)
            assert events2[-1]["type"] == "done"
            assert _model_saw(scripted2, RESUME_NOTE)
            flow.check(services2, conversation_id, scripted2, tmp_path, "restart")
        finally:
            services2.database.close()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await _wind_down(runner)
        return time.monotonic() - started

    assert asyncio.run(scenario()) < 2 * BUDGET_S


def test_after_a_restart_only_the_files_still_unchanged_stay_editable(tmp_path):
    from engine.agents.runs.task_store import TaskRecorder, restore_into_loop
    from engine.coding.workspace.read_tracker import FileReadTracker

    same, changed = tmp_path / "same.py", tmp_path / "changed.py"
    same.write_text("a = 1\n")
    changed.write_text("b = 1\n")
    before = FileReadTracker()
    before.record("c1", same)
    before.record("c1", changed)
    saved = {"state": {"files_seen": before.seen("c1")}}         # what the durable task state holds at the crash
    changed.write_text("b = 2\n")                                 # someone edits it while the engine is down
    after = FileReadTracker()
    recorder = TaskRecorder(SimpleNamespace(), "run-1", "c1", file_reads=after)
    assert "files_seen" in restore_into_loop(SimpleNamespace(), saved, recorder)
    assert after.problem_before_edit("c1", same) is None
    assert "read the file first" in after.problem_before_edit("c1", changed)
