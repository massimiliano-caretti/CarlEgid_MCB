"""
The second opinion inside the agent loop (engine/coding/strategies/second_opinion.py, TODO CODE-SECOND), with fake
models (no GPU, no Ollama), the real isolated copies and the real test runs:

  - off by default; when on, only while a test fails and an existing stuck signal fires (a strategy reset due, the
    probe cap, two failed verifications), never when green
  - the larger installed model is asked ONCE, on the CPU (num_gpu 0), with the localized step: the note carries its
    diagnosis and its edit, NOT applied (candidate_fixes off); the call is traced as kind second_opinion "~cpu"
  - with agent.candidate_fixes on: a passing edit is checked in an isolated copy and applied through edit_file (the
    pending reset dropped); a failing one changes nothing and is shown as evidence
  - no time, no model, a missing model, a slow or failing model: nothing happens, the turn as before
  - one per turn by default, the hook in coding/assist/loop_hooks.after_step
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.strategies import second_opinion as S
from engine.coding.strategies import second_opinion_plan as P

BUG = "Bug: add in calc.py returns -1 for add(2, 3) instead of 5. Fix it."
REPRO = "from calc import add\n\n\ndef test_repro():\n    assert add(2, 3) == 5\n"
ORIGINAL = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"
FAILED = ("FAILED test_repro_bug.py::test_repro - assert -1 == 5\n"
          'Traceback (most recent call last):\n  File "calc.py", line 2, in add\nAssertionError\n'
          "1 passed, 1 failed, 0 errors")
BIG = "qwen3-coder:30b"


def answer(search: str, replace: str, diagnosis: str = "add subtracts b instead of adding it") -> str:
    return (f"DIAGNOSIS: {diagnosis}\nCONFIDENCE: high\ncalc.py\n<<<<<<< SEARCH\n{search}\n=======\n{replace}\n"
            ">>>>>>> REPLACE\n")


RIGHT = answer("    return a - b", "    return a + b")
WRONG = answer("    return a - b", "    return a * b", "the result needs a product")


def make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(ORIGINAL)
    (root / "test_calc.py").write_text("from calc import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n")
    (root / "test_repro_bug.py").write_text(REPRO)
    return root


class BigModel:
    """Fake larger model: scripted answers (a delay or an exception too); records every call."""

    def __init__(self, answers: list, project: Path):
        self.answers, self.project = list(answers), project
        self.calls: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append({"model": model, "messages": messages, "tools": tools, "options": dict(options or {}),
                           "think": think, "untouched": (self.project / "calc.py").read_text() == ORIGINAL})
        item = self.answers.pop(0) if self.answers else ""

        async def stream():
            if isinstance(item, Exception):
                raise item
            if isinstance(item, tuple):                    # (first part, seconds of silence, rest)
                yield {"message": {"content": item[0]}}
                await asyncio.sleep(item[1])
                item_rest = item[2]
            else:
                item_rest = item
            yield {"message": {"content": item_rest}, "done": True, "eval_count": 90, "prompt_eval_count": 1500,
                   "eval_duration": 9_000_000_000, "prompt_eval_duration": 20_000_000_000}
        return stream()


class Store:
    def __init__(self, entries: dict):
        self.entries = entries

    def entry(self, model, machine):
        return self.entries.get(model)


def install(services, project, monkeypatch, answers, *, mode="on", installed=None, loaded=()):
    from engine.llm.catalogue.model_registry import ModelInfo

    fake = BigModel(answers, project)
    services.ollama.chat_stream = fake.chat_stream
    services.settings.agent.second_opinion = mode
    services.settings.agent.escalation = "off"              # as in the bench: the turn stays on its own model
    small = ModelInfo(name="qwen3:4b", capabilities=["completion", "tools"], context_length=16384, parameter_size="4B")
    big = ModelInfo(name=BIG, capabilities=["completion", "tools"], parameter_size="30.5B", family="qwen3moe",
                    size_bytes=18 * 2 ** 30)

    async def list_models(check=False):
        return list(installed) if installed is not None else [small, big]

    async def loaded_models(max_age=2.0):
        return [dict(row) for row in loaded]
    monkeypatch.setattr(services.models, "list_models", list_models)
    monkeypatch.setattr(services.ollama, "loaded_models", loaded_models)
    monkeypatch.setattr("engine.sandbox.core.total_memory_mb", lambda: 64 * 1024)
    return fake, small


def make_loop(services, project: Path, small, *, left_s: float = 200.0, stuck: bool = True, speeds: dict | None = None):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.modes.debug_mode.detection import VERIFY
    from engine.agents.modes.debug_mode.protocol import DebugProtocol
    from engine.agents.modes.debug_mode.sessions import DebugSession
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.coding.analysis.reproduction import STILL_FAILING, ReproductionTest
    from engine.tools.files.edit import EditFileTool
    from engine.tools.framework.base import ToolContext, ToolResult

    conversation = services.conversations.create_conversation()
    services.checkpoints.begin(conversation["id"], "turn")
    statuses: list[str] = []

    async def emit(event):
        if event.type == "status":
            statuses.append(str(event.data.get("text")))

    context = ToolContext(conversation_id=conversation["id"], model_name=small.name, services=services, emit=emit,
                          project_root=project)

    async def prompt():
        from engine.agents.prompts.prompts import PromptParts
        return PromptParts("You are a test agent.", "time: now")

    loop = AgentLoop(services, AgentConfig(model=small, tools=[EditFileTool()], coding=True, initial_analysis=False),
                     EphemeralTranscript(BUG, 32768), context, prompt)
    test = ReproductionTest(status=STILL_FAILING, path="test_repro_bug.py", absolute=str(project / "test_repro_bug.py"),
                            tests=["test_repro"], content=REPRO, failure="assert -1 == 5", symptom=BUG)
    protocol = DebugProtocol(active=True, stage=VERIFY, failure="E   assert -1 == 5", repro=test,
                             reproduction="run_tests: test_repro_bug.py", reproduction_tool="run_tests",
                             hypotheses=["the sign of b is wrong"], fixed_files={"calc.py"})
    loop.debug = DebugSession(protocol, conversation["id"])
    loop.localization = SimpleNamespace(ranges=[], files=[SimpleNamespace(path="calc.py")], tests=["test_calc.py"])
    call = {"name": "run_tests", "arguments": {"path": "test_repro_bug.py"}}
    loop.attempts.observe(call, ToolResult(ok=False, output=FAILED))
    loop.tool_log, loop.tool_outputs, loop.last_test_ok = [("run_tests", False)], [FAILED], False
    if stuck:
        loop.attempts.flag_stuck()                          # the stuck counter: a strategy reset is due
    entries = speeds if speeds is not None else {f"{BIG}~cpu": {"gen_tps": 12.0, "prefill_tps": 150.0, "load_s": 20.0}}
    loop.strategy_budget = SimpleNamespace(budget_source="request", budget_s=300.0, remaining=lambda: left_s,
                                           speeds=lambda model=None: None, store=Store(entries), machine="m")
    traced: dict[str, list] = {"calls": [], "events": []}
    loop._trace.record_call = lambda **kw: traced["calls"].append(kw)
    loop._trace.event = lambda kind, text="", problem=True, **data: traced["events"].append((kind, text, data))
    return loop, statuses, traced


def outcome_of(loop, copies_factory=None):
    reason = S.trigger(loop)
    assert reason
    return asyncio.run(S.run(loop, reason, copies_factory=copies_factory))


# --------------------------------------------------------------------------- #

def test_off_by_default_and_only_when_stuck_on_a_failure(services, tmp_path, monkeypatch):
    assert services.settings.agent.second_opinion == "off"
    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT], mode="off")
    loop, _, _ = make_loop(services, project, small)
    asyncio.run(S.after_step(loop))
    assert fake.calls == [] and not S.enabled(loop)
    services.settings.agent.second_opinion = "auto"
    assert S.enabled(loop)                                  # a 4B model: the small size class
    assert S.trigger(loop).startswith("a strategy reset is due (several steps in a row made no progress")
    loop.last_test_ok = True                                # green: never
    assert S.trigger(loop) == ""
    loop.last_test_ok = False
    loop._ctx.plan_mode = True
    assert S.trigger(loop) == ""
    loop._ctx.plan_mode = False
    # not stuck: no signal at all
    loop, _, _ = make_loop(services, project, small, stuck=False)
    assert S.stuck_signal(loop) == "" and S.trigger(loop) == ""
    loop.probes.run = loop.probes.cap = 3                   # the probe cap (the INSTRUMENT stage stalled)
    assert S.trigger(loop) == "3 debugging scripts in a row without an edit (the probe cap)"
    loop.probes.run = 0
    loop.verification = SimpleNamespace(fix_rounds=2)
    assert S.trigger(loop) == "the verification failed 2 times"


def test_the_larger_model_is_asked_once_on_the_cpu_and_its_edit_is_only_noted(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT])
    loop, statuses, traced = make_loop(services, project, small)
    outcome = outcome_of(loop)
    assert [c["model"] for c in fake.calls] == [BIG] and outcome.model == BIG
    options = fake.calls[0]["options"]
    assert options["num_gpu"] == 0 and options["num_ctx"] == P.SECOND_NUM_CTX and fake.calls[0]["think"] is False
    assert fake.calls[0]["tools"] is None and 150 <= options["num_predict"] <= 600
    prompt = fake.calls[0]["messages"][0]["content"]
    for part in ("stuck: a strategy reset is due", BUG, "assert -1 == 5", "hypothesis: the sign of b is wrong",
                 "def add(a, b):\n    return a - b", "FAILING NOW (test_repro_bug.py)"):
        assert part in prompt, part
    assert (project / "calc.py").read_text() == ORIGINAL   # candidate_fixes off: never applied
    note = loop._pending_notes[-1]
    assert note.startswith(f"[Second opinion: {BIG}, a larger local model, was asked because a strategy reset")
    assert "Diagnosis: add subtracts b instead of adding it (confidence: high)" in note
    assert "(NOT applied)" in note and "+    return a + b" in note
    assert outcome.result == "diagnosis and edit noted (not checked)" and outcome.budget.measured
    assert "Consulting another model" in statuses
    call = traced["calls"][0]
    assert call["kind"] == "second_opinion" and call["model"] == f"{BIG}~cpu" and call["error"] == ""
    kind, text, data = traced["events"][-1]
    assert kind == "second_opinion" and data["result"] == outcome.result and data["placement"] == "cpu"


class CountingCopies:
    def __init__(self, loop):
        from engine.coding.strategies.agentless import _Copies
        self.real, self.runs = _Copies(loop), []

    async def run(self, files, targets):
        self.runs.append(dict(files))
        return await self.real.run(files, targets)

    async def close(self):
        await self.real.close()


def test_with_candidate_fixes_on_a_passing_edit_is_checked_then_applied(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT])
    services.settings.agent.candidate_fixes = "on"
    loop, _, _ = make_loop(services, project, small)
    made: list = []
    outcome = outcome_of(loop, lambda the_loop: made.append(CountingCopies(the_loop)) or made[-1])
    assert outcome.checked and outcome.passed and outcome.applied and outcome.result == "edit checked and applied"
    assert len(made[0].runs) == 2 and services.worktrees.list() == []    # baseline + the edit, copies removed
    assert fake.calls[0]["untouched"]
    assert (project / "calc.py").read_text() == ORIGINAL.replace("return a - b", "return a + b")
    assert not loop.attempts.triggered                      # the reset would have restored an older state over it
    assert "CarlEgid applied it" in loop._pending_notes[-1] and "Run test_repro_bug.py once" in loop._pending_notes[-1]
    calls = [c for m in loop._transcript._messages for c in m.get("tool_calls") or []]
    assert [c.get("name") or c["function"]["name"] for c in calls] == ["edit_file"]


def test_with_candidate_fixes_on_a_failing_edit_changes_nothing(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    _, small = install(services, project, monkeypatch, [WRONG])
    services.settings.agent.candidate_fixes = "on"
    loop, _, _ = make_loop(services, project, small)
    outcome = outcome_of(loop)
    assert outcome.checked and not outcome.passed and not outcome.applied
    assert outcome.result == "edit checked, not passing: the reproduction still fails"
    assert (project / "calc.py").read_text() == ORIGINAL and loop.attempts.triggered       # the reset still due
    note = loop._pending_notes[-1]
    assert "did NOT pass (the reproduction still fails)" in note and "+    return a * b" in note


def test_no_time_means_no_call_and_the_turn_as_before(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT])
    loop, _, traced = make_loop(services, project, small, left_s=50.0)   # 30 s slice: 20 s load + 13 s reading
    notes = list(loop._pending_notes)
    outcome = outcome_of(loop)
    assert fake.calls == [] and loop._pending_notes == notes and outcome.slim     # the slim prompt tried too
    assert outcome.result.startswith("not run: does not fit 30 s") and traced["calls"] == []
    # unmeasured: the low defaults (60 / 8 tokens/s, 1.2 s per GB to load) and still a fit with time left
    loop, _, _ = make_loop(services, project, small, left_s=290.0, speeds={})
    found = outcome_of(loop)
    assert not found.budget.measured and found.budget.load_s == pytest.approx(18 * P.LOAD_S_PER_GB)
    assert len(fake.calls) == 1


def test_a_missing_model_or_none_larger_is_never_pulled(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT])
    services.settings.agent.second_opinion_model = "qwen3-coder:480b"
    loop, _, _ = make_loop(services, project, small)
    asyncio.run(S.after_step(loop))
    state = getattr(loop, S.STATE_ATTRIBUTE)
    assert fake.calls == [] and state.blocked == "not run: no model: qwen3-coder:480b is not installed (never pulled)"
    services.settings.agent.second_opinion_model = ""
    fake, small = install(services, project, monkeypatch, [RIGHT], installed=[])
    loop, _, _ = make_loop(services, project, small)
    model, why = asyncio.run(S.pick_model(loop, P.PLACEMENT_CPU))
    assert model is None and why == "no model: no larger language model is installed"
    install(services, project, monkeypatch, [RIGHT])
    monkeypatch.setattr("engine.sandbox.core.total_memory_mb", lambda: 16 * 1024)    # 18 GB > 70% of 16 GB
    model, why = asyncio.run(S.pick_model(loop, P.PLACEMENT_CPU))
    assert model is None and "does not fit 70% of the RAM" in why
    model, _ = asyncio.run(S.pick_model(loop, P.PLACEMENT_GPU))
    assert model.name == BIG


def test_a_slow_or_failing_model_falls_back_at_once(services, tmp_path, monkeypatch):
    from engine.llm.backends.ollama_client import OllamaError

    project = make_project(tmp_path / "proj")
    monkeypatch.setattr(P, "SAFETY_S", 0.0)
    fast = {f"{BIG}~cpu": {"gen_tps": 5000.0, "prefill_tps": 1e6, "load_s": 0.0}}
    services.settings.agent.second_opinion_max_s = 1.0
    # silent for 30 s after a complete diagnosis line: cut at the 1 s slice, the diagnosis kept, no edit
    loaded = [{"name": BIG, "size_vram": 0}]                # already loaded on the CPU: no load time
    fake, small = install(services, project, monkeypatch, [("DIAGNOSIS: b is subtracted\n", 30.0, RIGHT)],
                          loaded=loaded)
    loop, _, traced = make_loop(services, project, small, speeds=fast)
    began = time.monotonic()
    outcome = outcome_of(loop)
    assert time.monotonic() - began < 5 and not outcome.answer.complete
    assert outcome.result == "diagnosis noted" and "Diagnosis: b is subtracted" in loop._pending_notes[-1]
    assert traced["calls"][0]["error"].startswith("cut at the time slice")
    # nothing usable before the cut: no note
    fake, small = install(services, project, monkeypatch, [("DIAGNOSIS: b is", 30.0, RIGHT)], loaded=loaded)
    loop, _, _ = make_loop(services, project, small, speeds=fast)
    notes = list(loop._pending_notes)
    assert outcome_of(loop).result == "no usable answer (cut at the time slice (1 s))" and loop._pending_notes == notes
    # the backend refuses (model gone, out of memory): at once, no note
    fake, small = install(services, project, monkeypatch, [OllamaError("model not found")], loaded=loaded)
    loop, _, traced = make_loop(services, project, small, speeds=fast)
    began = time.monotonic()
    assert outcome_of(loop).result == "no usable answer (OllamaError: model not found)"
    assert time.monotonic() - began < 2 and loop._pending_notes == notes
    assert traced["calls"][0]["error"].startswith("OllamaError")


def test_one_per_turn_through_the_step_hook(services, tmp_path, monkeypatch):
    from engine.coding.assist import loop_hooks

    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT, RIGHT, RIGHT])
    loop, _, _ = make_loop(services, project, small)
    turn = SimpleNamespace(prompt_eval_count=12_000, estimated_tokens=0, content="I think b has the wrong sign",
                           tool_calls=[])
    asyncio.run(loop_hooks.after_step(loop, turn, {"num_ctx": 32768}, 3))
    assert len(fake.calls) == 1 and "its latest words: I think b has the wrong sign" in \
        fake.calls[0]["messages"][0]["content"]
    loop.attempts.decide()                                  # the reset happened; a new one is due later
    loop.attempts.flag_stuck()
    asyncio.run(loop_hooks.after_step(loop, turn, {"num_ctx": 32768}, 6))
    assert len(fake.calls) == 1                             # agent.second_opinion_per_turn: 1
    services.settings.agent.second_opinion_per_turn = 2
    asyncio.run(loop_hooks.after_step(loop, turn, {"num_ctx": 32768}, 7))
    assert len(fake.calls) == 2                             # a new signal (one more reset)
    asyncio.run(loop_hooks.after_step(loop, turn, {"num_ctx": 32768}, 8))
    assert len(fake.calls) == 2                             # the same signal: not again


def test_never_from_the_larger_model_itself(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT])
    services.settings.agent.second_opinion_model = BIG
    loop, _, _ = make_loop(services, project, small)
    loop._config.model = SimpleNamespace(name=BIG, parameter_size="30.5B", family="qwen3moe")   # escalated
    model, why = asyncio.run(S.pick_model(loop, P.PLACEMENT_CPU))
    assert model is None and why == "no model: no larger language model is installed"


def test_the_gpu_placement_is_the_settings_choice_and_pays_the_chats_reload(services, tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    fake, small = install(services, project, monkeypatch, [RIGHT])
    services.settings.agent.second_opinion_placement = "gpu"
    split = {BIG: {"gen_tps": 20.0, "prefill_tps": 400.0, "load_s": 15.0}}
    loop, _, traced = make_loop(services, project, small, speeds=split)
    loop.strategy_budget.speeds = lambda model=None: SimpleNamespace(prefill_tps=1200.0, load_s=5.0)
    turn = SimpleNamespace(prompt_eval_count=12_000, estimated_tokens=0, content="")
    outcome = asyncio.run(S.run(loop, S.trigger(loop), turn))
    assert outcome.placement == "gpu" and outcome.budget.rewarm_s == pytest.approx(5 + 10)
    assert "num_gpu" not in fake.calls[0]["options"] and traced["calls"][0]["model"] == BIG
