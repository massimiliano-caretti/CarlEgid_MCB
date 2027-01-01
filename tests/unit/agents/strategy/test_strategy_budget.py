"""
Adaptive cost estimator of the extra coding strategies (engine/agents/strategy/strategy_budget.py, TODO Q2):

  - no measurement of the model = every gate returns today's decision (best-of-N, tree search, safe mode, mutation,
    forced full suite) and nothing is recorded
  - a slow measured model with a small budget turns the extras off; a fast one leaves them unchanged
  - the "off" setting never changes anything; simple tasks skip the extras
  - the base verification is never turned off (only mutation / forced full suite ask the gate)
  - decisions are logged, traced and recorded in the run record; measurements persist across restarts
  - MULTI-TURN through the real ChatRunner: a measured slow model skips best-of-N and the turn (and the next) completes
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.strategy import strategy_budget as S

MACHINE = "test-machine"


def seed(store: S.SpeedStore, model: str, prefill_tps: float, gen_tps: float, calls: int = 3) -> None:
    """Real-looking calls: 2000 prompt tokens read from scratch (no cache) and 300 written tokens at the given speeds."""
    for _ in range(calls):
        store.record_call(model, MACHINE, 2000, 2000 / prefill_tps, 300, 300 / gen_tps, new_prompt_tokens=2000)


class FakeTrace:
    def __init__(self):
        self.events: list[tuple[str, str, dict]] = []

    def event(self, kind, text="", problem=True, **data):
        self.events.append((kind, text, data))


class FakeRecorder:
    def __init__(self):
        self.parts: dict = {}

    def set_part(self, part, value):
        self.parts[part] = value


def budget_for(store, *, model="m", mode=S.MODE_AUTO, budget_s=900.0, elapsed_s=0.0, text="", score=None,
               max_steps=30, loop=None) -> S.TurnBudget:
    now = [1000.0]
    budget = S.TurnBudget(store=store, model=model, machine=MACHINE, mode=mode, budget_s=budget_s,
                          budget_source="request", started=now[0] - elapsed_s, max_steps=max_steps, text=text,
                          score=score, clock=lambda: now[0])
    budget.trace, budget.recorder, budget.loop = FakeTrace(), FakeRecorder(), loop
    return budget


LONG_REQUEST = ("Fix add in calc.py: add(2, 3) must return 5. The function is used by the billing report and by the "
                "command line tool, so keep its signature exactly as it is, do not rename anything, keep the module "
                "free of new imports and make sure the existing test in test_calc.py passes after the change.")
HARD_TEXT = ("Refactor the parser across all the modules: split tokenizer.py, grammar.py and the evaluator into a "
             "package, then update every caller and the tests, then document the new layout in the README.")


# --------------------------------------------------------------------------- #
# Activation
# --------------------------------------------------------------------------- #

def test_no_measurement_changes_nothing(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    budget = budget_for(store, budget_s=60, elapsed_s=59, text="fix it")       # tiny budget, simple task
    assert not budget.active
    assert budget.best_of_n(3, attempt_s=500, turn_steps=20, why="effort", mode="auto") == 3
    assert budget.tree_search(6, steps=8) == 6
    assert budget.agentless(4, 600) is True
    assert budget.heavy_gate("mutation", 240) == "" and budget.heavy_gate("full_suite", 900) == ""
    assert budget.decisions == [] and budget.trace.events == [] and budget.recorder.parts == {}
    # too few calls are not a measurement either
    seed(store, "m", 20, 2, calls=S.MIN_SAMPLES - 1)
    assert not budget_for(store, budget_s=60, elapsed_s=59).active


def test_measurements_made_during_the_turn_wait_for_the_next_turn(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    budget = budget_for(store, budget_s=900, elapsed_s=600)
    seed(store, "m", 20, 2)                                    # measured during this turn
    assert budget.best_of_n(2, attempt_s=600, turn_steps=10, why="failed", mode="auto") == 2
    assert budget_for(store, budget_s=900, elapsed_s=600).active   # the next turn uses them


def test_off_setting_changes_nothing(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    seed(store, "m", 20, 2)
    budget = budget_for(store, mode=S.MODE_OFF, budget_s=300, elapsed_s=290)
    assert budget.best_of_n(3, attempt_s=500, turn_steps=20, why="failed", mode="auto") == 3
    assert budget.tree_search(4, steps=8) == 4 and budget.agentless(4, 600) is True
    assert budget.heavy_gate("mutation", 240) == "" and budget.decisions == []
    assert S.mode_of(SimpleNamespace(adaptive_strategies=False)) == S.MODE_OFF
    assert S.mode_of(SimpleNamespace(adaptive_strategies="off")) == S.MODE_OFF
    assert S.mode_of(SimpleNamespace()) == S.MODE_AUTO


# --------------------------------------------------------------------------- #
# Policy
# --------------------------------------------------------------------------- #

def test_slow_model_and_small_budget_turn_the_extras_off(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    seed(store, "m", prefill_tps=40, gen_tps=3)                # a big model mostly on the CPU
    budget = budget_for(store, budget_s=900, elapsed_s=500, text=HARD_TEXT)
    assert budget.active
    assert budget.best_of_n(2, attempt_s=480, turn_steps=14, why="failed", mode="auto") == 1
    assert budget.tree_search(6, steps=8) == 0
    assert budget.agentless(4, 600) is False
    reason = budget.heavy_gate("mutation", 240)
    assert reason.startswith("mutation testing skipped: est. 240 s > 30% of 400 s left")
    texts = [d["text"] for d in budget.decisions]
    assert texts[0].startswith("best-of-N skipped: est. ") and texts[0].endswith("> 30% of 400 s left")
    assert [d["action"] for d in budget.decisions] == ["skipped"] * 4
    assert [d["strategy"] for d in budget.decisions] == ["best_of_n", "tree_search", "agentless", "mutation"]
    # traced (the task store records trace events as decisions) and summarised in the run record
    assert [kind for kind, _, _ in budget.trace.events] == ["strategy_budget"] * 4
    assert budget.trace.events[0][2]["strategy"] == "best_of_n" and budget.trace.events[0][2]["left_s"] == 400
    part = budget.recorder.parts["strategy_budget"]
    assert part["budget_s"] == 900 and len(part["decisions"]) == 4 and part["speeds"]["gen_tps"] == 3


def test_reduced_not_only_skipped(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    seed(store, "m", prefill_tps=400, gen_tps=40)
    budget = budget_for(store, budget_s=1800, elapsed_s=200, text=HARD_TEXT)
    per_attempt = max(200.0, budget.speeds().run_s(10)) + S.SCORING_S
    allowance = S.SHARE * budget.remaining()
    expected = 1 + int(allowance // per_attempt)
    assert 2 <= expected < 4
    assert budget.best_of_n(4, attempt_s=200, turn_steps=10, why="failed", mode="auto") == expected
    assert budget.decisions[-1]["action"] == "reduced"
    assert budget.decisions[-1]["text"].startswith(f"best-of-N reduced to {expected} attempts: est.")


def test_fast_model_leaves_everything_unchanged(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    seed(store, "m", prefill_tps=5000, gen_tps=120)
    store.record_turn("m", MACHINE, steps=8, wall_s=80, model_s=30, first_prompt_tokens=6000)
    budget = budget_for(store, budget_s=3600, elapsed_s=80, text=HARD_TEXT)
    assert budget.active
    assert budget.best_of_n(3, attempt_s=80, turn_steps=8, why="effort", mode="auto") == 3
    assert budget.tree_search(6, steps=8) == 6
    assert budget.agentless(4, 600) is True
    assert budget.heavy_gate("mutation", 240) == "" and budget.heavy_gate("full_suite", 60) == ""
    assert budget.heavy_gate("full_suite", None) == ""                  # unknown estimate: unchanged
    assert {d["action"] for d in budget.decisions} == {"kept"}
    assert budget.decisions[0]["text"].startswith("best-of-N kept: est. ")


def test_simple_task_skips_the_optional_extras(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    seed(store, "m", prefill_tps=5000, gen_tps=120)
    loop = SimpleNamespace(steps=3, modified_files=[Path("a.py")], intent=None)
    budget = budget_for(store, budget_s=1800, text="Rename the variable x to count in calc.py", loop=loop)
    # a short request that CHANGES code keeps the safe mode (judged on its cost only): short bug reports are where
    # it helps small models; only a request that changes nothing skips it for simplicity
    assert budget.agentless(4, 600) is True
    explain_loop = SimpleNamespace(steps=3, modified_files=[], intent=SimpleNamespace(action="explain"))
    explain = budget_for(store, budget_s=1800, text="Explain what calc.py does", loop=explain_loop)
    assert explain.agentless(4, 600) is False and "changes nothing" in explain.decisions[-1]["text"]
    assert budget.best_of_n(2, attempt_s=30, turn_steps=3, why="effort", mode="auto") == 1
    assert "simple task" in budget.decisions[-1]["text"]
    # a failed first attempt, the explicit "on" setting and the opt-in tree search are not "simple"
    assert budget.best_of_n(2, attempt_s=30, turn_steps=3, why="failed", mode="auto") == 2
    assert budget.best_of_n(2, attempt_s=30, turn_steps=3, why="on", mode="on") == 2
    assert budget.tree_search(3, steps=4) == 3
    # the Intent Contract says nothing has to change; an auto-effort score decides when present
    assert S.simple_task(HARD_TEXT, action="explain")
    assert S.simple_task(HARD_TEXT, score=0) and not S.simple_task("x", score=2)
    assert not S.simple_task(HARD_TEXT)


def test_safe_mode_reserves_the_agent_loop_and_learns_its_cost(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    seed(store, "m", prefill_tps=300, gen_tps=15)
    store.record_turn("m", MACHINE, steps=10, wall_s=400, model_s=300, first_prompt_tokens=6000)
    budget = budget_for(store, budget_s=1800, text=HARD_TEXT)
    speeds = budget.speeds()
    reserve = speeds.run_s(10)
    estimate = speeds.agentless_s(4)
    assert budget.agentless(4, 600) is (estimate <= S.SHARE * (1800 - reserve))
    # the measured cost of a real run replaces the estimate from the speeds
    budget.record_agentless(2000.0, 4)
    assert budget_for(store, budget_s=1800, text=HARD_TEXT).speeds().agentless_s(4) == pytest.approx(2000.0)
    assert budget_for(store, budget_s=1800, text=HARD_TEXT).agentless(4, 600) is False   # capped estimate 1100 s


def test_measurements_persist_across_restarts(tmp_path):
    file = tmp_path / "data" / S.FILE_NAME
    store = S.SpeedStore(file)
    seed(store, "m", 50, 4)
    store.record_turn("m", MACHINE, steps=12, wall_s=900, model_s=700, first_prompt_tokens=9000)
    store.save()
    reopened = S.SpeedStore(file)                              # a restart reads the file again
    speeds = S.Speeds.from_entry(reopened.entry("m", MACHINE))
    assert speeds is not None and speeds.gen_tps == pytest.approx(4) and speeds.prefill_tps == pytest.approx(50)
    assert speeds.turn_steps == pytest.approx(12) and speeds.first_prompt_tokens == pytest.approx(9000)
    assert speeds.overhead_s == pytest.approx(200 / 12)
    assert reopened.entry("m", "another-machine") is None      # other hardware measures again
    assert json.loads(file.read_text())                        # plain JSON


def test_observer_records_real_call_durations(tmp_path):
    store = S.SpeedStore(tmp_path / "speeds.json")
    budget = budget_for(store, elapsed_s=100)
    for _ in range(3):
        budget.observer.on_trace_call({"kind": "step", "model": "m", "prompt_eval_count": 4000, "eval_count": 200,
                                       "durations_ns": {"prompt_eval_duration": 2e9, "eval_duration": 10e9,
                                                        "total_duration": 12.5e9}})
    budget.observer.on_trace_call({"kind": "step", "model": "m", "error": "timeout"})          # ignored
    entry = store.entry("m", MACHINE)
    assert entry["prefill_tps"] == pytest.approx(2000) and entry["gen_tps"] == pytest.approx(20)
    assert budget.observer.steps == 3 and budget.observer.model_s == pytest.approx(37.5)
    assert budget.observer.first_prompt == 4000
    loop = SimpleNamespace(strategy_budget=budget)
    S.finish_turn(loop, coding=True)
    assert store.entry("m", MACHINE)["turns"] == 1


def test_a_turn_that_changed_model_records_no_turn_profile(tmp_path):
    # review 2026-10-29: after an escalation or architect -> editor the steps, model time and wall time of the other
    # model were counted into the first model's profile; now nothing is recorded for that turn (the calls still are)
    store = S.SpeedStore(tmp_path / "speeds.json")
    budget = budget_for(store, elapsed_s=100)
    call = {"prompt_eval_count": 4000, "eval_count": 200,
            "durations_ns": {"prompt_eval_duration": 2e9, "eval_duration": 10e9, "total_duration": 12.5e9}}
    budget.observer.on_trace_call({**call, "kind": "analysis", "model": "m"})
    budget.observer.on_trace_call({**call, "kind": "step", "model": "m"})
    budget.observer.on_trace_call({**call, "kind": "step", "model": "big:32b"})            # escalated / the editor
    assert budget.observer.other_model_steps == 1
    S.finish_turn(SimpleNamespace(strategy_budget=budget), coding=True)
    assert not store.entry("m", MACHINE).get("turns") and not (store.entry("big:32b", MACHINE) or {}).get("turns")
    assert store.entry("big:32b", MACHINE)["gen_tps"] == pytest.approx(20)       # its call is still measured
    # another model's analysis only (agent.planner_model) is not a step of another model: the turn is recorded
    same = budget_for(store, elapsed_s=100)
    same.observer.on_trace_call({**call, "kind": "analysis", "model": "planner:14b"})
    same.observer.on_trace_call({**call, "kind": "step", "model": "m"})
    S.finish_turn(SimpleNamespace(strategy_budget=same), coding=True)
    assert store.entry("m", MACHINE)["turns"] == 1


# --------------------------------------------------------------------------- #
# Base verification is never turned off
# --------------------------------------------------------------------------- #

def test_base_verification_never_asks_the_gate(tmp_path):
    from engine.coding.verification.session import VerificationSession

    root = tmp_path / "p"
    (root / "tests").mkdir(parents=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    session = VerificationSession(root, level="thorough", python=sys.executable, work_dir=tmp_path / "w",
                                  max_seconds=600)
    asked: list[str] = []

    def refuse(step, estimate):
        asked.append(step)
        return f"{step} refused by the test"

    session.heavy_gate = refuse
    asyncio.run(session.before_edit([root / "calc.py"]))
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    session.note_edit(root / "calc.py")
    report = asyncio.run(session.finalize())
    try:
        assert "mutation" in asked and set(asked) <= {"mutation", "full_suite"}
        assert any(record.passed for record in report.records)          # the tests after the edit still ran
        assert any("refused by the test" in reason for reason in report.skipped)
        assert not report.blocking
    finally:
        session.cleanup()


# --------------------------------------------------------------------------- #
# MULTI-TURN through the chat runner
# --------------------------------------------------------------------------- #

def test_multi_turn_slow_measured_model_skips_best_of_n(services, tmp_path, monkeypatch):
    from engine.agents.strategy import best_of_n as B
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.unit.coding.strategies.test_best_of_n import ScriptedModel, fake_specialist, make_project, write_call

    model_name = "m-slow"
    services.settings.agent.best_of_n = "auto"                # off by default until the F113b A/B: on here
    monkeypatch.setattr("engine.llm.speeds.machine._MACHINE", [MACHINE])
    monkeypatch.setattr(S.common, "SIMPLE_TURN_STEPS", 0)             # the cost decides here, not the turn's simplicity
    S.forget_stores()
    seed(S.store_for(services), model_name, prefill_tps=30, gen_tps=2)   # measured earlier on this machine
    project = make_project(tmp_path / "proj")
    model = ModelInfo(name=model_name, capabilities=["tools"], context_length=16384)
    fake = ScriptedModel()

    async def get_model(name):
        return model if name == model_name else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("write_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def gpu(_services):
        return True

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.set_policy("write_file", "auto")
    monkeypatch.setattr(B, "gpu_available", gpu)
    specialist = fake_specialist(monkeypatch, lambda number, root: (root / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n"))
    runner = ChatRunner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))

    async def drain(request):
        return [json.loads(sse[6:]) async for sse in runner.stream_turn(request)]

    async def scenario():
        fake.scripts = [{"message": {"content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                          "arguments": {"path": "calc.py"}}}]},
                         "done": True},
                        write_call("calc.py", "def add(a, b):\n    return a * b\n"),
                        {"message": {"content": "Fixed add."}, "done": True}]
        first = await drain(ChatTurnRequest(conversation_id=conversation_id, message=LONG_REQUEST, model=model_name, language="en", effort="deep",
                                            verification="light", full_access=True, time_budget_s=900))
        fake.scripts = [{"message": {"content": "It multiplies the numbers now."}, "done": True}]
        second = await drain(ChatTurnRequest(conversation_id=conversation_id, message="Thanks, what changed?",
                                             model=model_name, language="en", effort="normal"))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second

    started = time.monotonic()
    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    assert time.monotonic() - started < 120
    # best-of-N would have run (deep effort, failed tests): the slow measured model skipped it
    assert specialist == []
    assert not [e for e in first if e["type"] == "attachment" and e["file"].get("kind") == "arena"]
    assert services.arenas.for_conversation(conversation_id) == []
    assert "a * b" in (project / "calc.py").read_text()                 # the turn's own changes stay
    run_id = runner.task_store.runs(conversation_id)[0]["id"]
    part = runner.task_store.state(run_id)["strategy_budget"]
    [decision] = [d for d in part["decisions"] if d["strategy"] == "best_of_n"]
    assert decision["action"] == "skipped" and decision["text"].startswith("best-of-N skipped: est. ")
    assert part["budget_source"] == "request" and part["budget_s"] == 900
    events = runner.task_store.events(run_id)
    assert any(e["kind"] == "decision" and e.get("type") == "strategy_budget" and e.get("strategy") == "best_of_n"
               for e in events)
    stored = services.conversations.list_messages(conversation_id)
    assert stored[-1]["role"] == "assistant" and "multiplies" in stored[-1]["content"]
    S.forget_stores()
