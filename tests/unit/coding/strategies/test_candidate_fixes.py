"""
The candidate fixes inside the agent loop (engine/coding/strategies/candidate_fixes.py, TODO CODE-NBEST), with a fake
model producing scripted candidates, the real isolated copies and the real test runs:

  - off by default; when on, only at a bug turn's first failing reproduction, before any fix, once per turn
  - one passing candidate among a wrong one and one that breaks another test: it is chosen and applied through the
    loop's edit_file (restore point, debugging protocol), and the real working copy is untouched until then
  - all failing: nothing changes, the note lists every hypothesis and shows the closest diff
  - budget for only one candidate: no model call at all, the turn as before
  - diversity: other framings, temperatures and seeds, the earlier hypotheses shown, an identical diff never re-run
  - a continuation of the turn's prompt that answers with a tool call: standalone prompts from then on
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.coding.strategies import candidate_fixes as C

BUG = "Bug: add in calc.py returns -1 for add(2, 3) instead of 5. Fix it."
REPRO = "from calc import add\n\n\ndef test_repro():\n    assert add(2, 3) == 5\n"
ORIGINAL = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"


def make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(ORIGINAL)
    (root / "test_calc.py").write_text("from calc import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n")
    (root / "test_repro_bug.py").write_text(REPRO)
    return root


def fix(search: str, replace: str, hypothesis: str = "the operator is wrong") -> str:
    return f"HYPOTHESIS: {hypothesis}\ncalc.py\n<<<<<<< SEARCH\n{search}\n=======\n{replace}\n>>>>>>> REPLACE\n"


WRONG = fix("    return a - b", "    return a * b + 0", "the result needs a product")
RIGHT = fix("    return a - b", "    return a + b", "add subtracts instead of adding")
BREAKS = fix("def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b",
             "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a + b", "both helpers are wrong")


class CandidateModel:
    """Fake model: the scripted candidates; checks at every call that the real project is still unchanged."""

    def __init__(self, answers: list, project: Path):
        self.answers, self.project = list(answers), project
        self.calls: list[dict] = []
        self.untouched: list[bool] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append({"messages": messages, "tools": tools, "options": dict(options or {}), "think": think})
        self.untouched.append((self.project / "calc.py").read_text() == ORIGINAL)
        answer = self.answers.pop(0) if self.answers else ""
        message = answer if isinstance(answer, dict) else {"content": answer}

        async def stream():
            yield {"message": message, "done": True, "eval_count": 120, "prompt_eval_count": 900,
                   "eval_duration": 4_000_000_000}
        return stream()


def make_loop(services, project: Path, *, mode: str = "on", left_s: float | None = 300.0, tps: float = 25.0):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.modes.debug_mode.detection import HYPOTHESIZE
    from engine.agents.modes.debug_mode.protocol import DebugProtocol
    from engine.agents.modes.debug_mode.sessions import DebugSession
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.coding.analysis.reproduction import CONFIRMED, ReproductionTest
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.files.edit import EditFileTool
    from engine.tools.framework.base import ToolContext

    services.settings.agent.candidate_fixes = mode
    conversation = services.conversations.create_conversation()
    services.checkpoints.begin(conversation["id"], "turn")
    statuses: list[str] = []

    async def emit(event):
        if event.type == "status":
            statuses.append(str(event.data.get("text")))

    context = ToolContext(conversation_id=conversation["id"], model_name="qwen3:4b", services=services, emit=emit,
                          project_root=project)
    model = ModelInfo(name="qwen3:4b", capabilities=["tools"], context_length=16384, parameter_size="4B")

    async def prompt():
        from engine.agents.prompts.prompts import PromptParts
        return PromptParts("You are a test agent.", "time: now")

    loop = AgentLoop(services, AgentConfig(model=model, tools=[EditFileTool()], coding=True, initial_analysis=False),
                     EphemeralTranscript(BUG, 32768), context, prompt)
    test = ReproductionTest(status=CONFIRMED, path="test_repro_bug.py", absolute=str(project / "test_repro_bug.py"),
                            tests=["test_repro"], content=REPRO, failure="assert -1 == 5", symptom=BUG)
    protocol = DebugProtocol(active=True, stage=HYPOTHESIZE, failure="E   assert -1 == 5", repro=test,
                             reproduction="run_tests: test_repro_bug.py", reproduction_tool="run_tests")
    loop.debug = DebugSession(protocol, conversation["id"])
    loop.localization = SimpleNamespace(ranges=[], files=[SimpleNamespace(path="calc.py")], tests=["test_calc.py"])
    loop.output_tokens, loop.eval_seconds = 1000, 1000 / tps           # the turn's measured writing speed
    if left_s is not None:
        loop.strategy_budget = SimpleNamespace(budget_source="request", budget_s=300.0, remaining=lambda: left_s,
                                               speeds=lambda model=None: None)
    return loop, statuses


class CountingCopies:
    """The real isolated copies, counted."""

    def __init__(self, loop):
        from engine.coding.strategies.agentless import _Copies
        self.real = _Copies(loop)
        self.runs: list[dict] = []

    async def run(self, files, targets):
        self.runs.append(dict(files))
        return await self.real.run(files, targets)

    async def close(self):
        await self.real.close()


def run(loop, copies: list | None = None):
    def factory(the_loop):
        made = CountingCopies(the_loop)
        if copies is not None:
            copies.append(made)
        return made

    trigger = C.find_trigger(loop)
    assert trigger is not None
    return asyncio.run(C.run(loop, trigger, copies_factory=factory))


# --------------------------------------------------------------------------- #

def test_off_by_default_and_only_at_the_first_failing_reproduction(services, tmp_path):
    from engine.agents.modes.debug_mode.detection import REPRODUCE

    assert services.settings.agent.candidate_fixes == "off"
    project = make_project(tmp_path / "proj")
    fake = CandidateModel([RIGHT, RIGHT], project)
    services.ollama.chat_stream = fake.chat_stream
    loop, _ = make_loop(services, project, mode="off")
    asyncio.run(C.after_step(loop))
    assert fake.calls == [] and not C.enabled(loop)
    services.settings.agent.candidate_fixes = "auto"
    assert C.enabled(loop)                                     # a 4B model: the small size class
    services.settings.agent.candidate_fixes = "on"
    loop.debug.protocol.stage = REPRODUCE                      # not reproduced yet
    assert C.find_trigger(loop) is None
    loop.debug.protocol.stage = "hypothesize"
    loop.debug.protocol.fixed_files = {"calc.py"}              # a fix was already written
    assert C.find_trigger(loop) is None
    loop.debug.protocol.fixed_files = set()
    trigger = C.find_trigger(loop)
    assert trigger.kind == "reproduction" and trigger.targets == ["test_repro_bug.py"] and trigger.files == {}
    # an existing failing test as the reproduction (the pre-fetch / a named test)
    loop.debug.protocol.repro = None
    named = C.find_trigger(loop)
    assert named.kind == "named" and named.targets == ["test_repro_bug.py"]
    loop._ctx.plan_mode = True
    assert C.find_trigger(loop) is None


def test_the_passing_candidate_with_the_smallest_diff_is_applied_through_edit_file(services, tmp_path):
    project = make_project(tmp_path / "proj")
    fake = CandidateModel([WRONG, BREAKS, RIGHT], project)
    services.ollama.chat_stream = fake.chat_stream
    loop, statuses = make_loop(services, project)
    copies: list = []
    outcome = run(loop, copies)
    assert outcome.budget.count == 3 and len(outcome.candidates) == 3
    first, second, third = outcome.candidates
    assert first.repro_ok is False and not first.passed
    assert second.repro_ok is True and second.introduced and not second.passed      # breaks test_mul
    assert third.passed and outcome.chosen is third and outcome.applied
    # isolation: every model call saw the real project unchanged; each candidate ran in its own copy
    assert fake.untouched == [True, True, True]
    assert len(copies[0].runs) == 4                            # baseline of the related tests + 3 candidates
    assert services.worktrees.list() == []                     # the copies are removed
    # applied by the loop's own edit_file: the turn's restore point has the original, the protocol saw the fix
    assert (project / "calc.py").read_text() == ORIGINAL.replace("return a - b", "return a + b")
    assert services.checkpoints.turn_changes(loop._ctx.conversation_id)[0][1] == ORIGINAL
    assert loop.debug.protocol.fixed_files and loop.debug.protocol.hypotheses == ["add subtracts instead of adding"]
    note = loop._pending_notes[-1]
    assert note.startswith("[Candidate fixes] 3 candidate fixes") and "Candidate 3 passes test_repro_bug.py" in note
    assert "breaks" in note and "the reproduction still fails" in note
    assert any("Attempt 1 of 3" in s for s in statuses)
    assert loop.modified_files and Path(loop.modified_files[0]).name == "calc.py"
    calls = [call for message in loop._transcript._messages for call in message.get("tool_calls") or []]
    assert [call.get("name") or call["function"]["name"] for call in calls] == ["edit_file"]   # an assistant step of the turn, through the tool path


def test_none_passing_changes_nothing_and_shows_the_closest(services, tmp_path):
    project = make_project(tmp_path / "proj")
    fake = CandidateModel([WRONG, BREAKS], project)
    services.ollama.chat_stream = fake.chat_stream
    services.settings.agent.candidate_fixes_max = 2
    loop, _ = make_loop(services, project)
    outcome = run(loop)
    assert outcome.chosen is None and not outcome.applied and outcome.reason == "none passed"
    assert (project / "calc.py").read_text() == ORIGINAL and not loop.debug.protocol.fixed_files
    note = loop._pending_notes[-1]
    assert note.startswith("[Candidate fixes] 2 candidate fixes were checked") and "not changed" in note
    assert "The closest (candidate 2, NOT applied)" in note and "+    return a + b" in note
    assert "the result needs a product" in note and "both helpers are wrong" in note


def test_budget_for_only_one_candidate_makes_no_model_call(services, tmp_path):
    project = make_project(tmp_path / "proj")
    fake = CandidateModel([RIGHT, RIGHT], project)
    services.ollama.chat_stream = fake.chat_stream
    loop, _ = make_loop(services, project, left_s=40.0)        # a 20 s slice: one candidate at most
    notes = list(loop._pending_notes)
    outcome = run(loop)
    assert outcome.budget.count < 2 and outcome.candidates == [] and fake.calls == []
    assert loop._pending_notes == notes and (project / "calc.py").read_text() == ORIGINAL
    # without a measured writing speed nothing is planned either
    loop, _ = make_loop(services, project)
    loop.output_tokens = 0
    assert run(loop).budget.count == 0 and fake.calls == []


def test_candidates_are_diverse_and_an_identical_fix_is_not_run_again(services, tmp_path):
    project = make_project(tmp_path / "proj")
    fake = CandidateModel([WRONG, fix("    return a - b", "    return a * b + 0", "a product again"), RIGHT], project)
    services.ollama.chat_stream = fake.chat_stream
    loop, _ = make_loop(services, project)
    copies: list = []
    outcome = run(loop, copies)
    assert outcome.candidates[1].twin_of == 1 and outcome.candidates[1].problem == "the same fix as candidate 1"
    assert not outcome.candidates[1].validated and len(copies[0].runs) == 1 + 2   # baseline + candidates 1 and 3
    assert outcome.chosen.number == 3
    options = [call["options"] for call in fake.calls]
    assert len({o["temperature"] for o in options}) == 3 and len({o["seed"] for o in options}) == 3
    prompts = [str(call["messages"][-1]["content"]) for call in fake.calls]
    assert len({p.rsplit("Approach for this candidate:", 1)[1] for p in prompts}) == 3
    assert "Candidates already checked" not in prompts[0]
    assert "the result needs a product" in prompts[1] and "a product again" in prompts[2]
    # a continuation of the turn's prompt: the system prompt and the tools as in the steps, no thinking
    assert fake.calls[0]["messages"][0]["role"] == "system" and fake.calls[0]["think"] is False


def test_a_tool_call_answer_switches_to_standalone_prompts(services, tmp_path):
    project = make_project(tmp_path / "proj")
    tool_call = {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "calc.py"}}}]}
    fake = CandidateModel([tool_call, RIGHT, WRONG], project)
    services.ollama.chat_stream = fake.chat_stream
    services.settings.agent.candidate_fixes_max = 2
    loop, _ = make_loop(services, project)
    outcome = run(loop)
    assert [c.via for c in outcome.candidates] == ["standalone", "standalone"]
    standalone = [call for call in fake.calls if len(call["messages"]) == 1]
    assert len(standalone) == 2 and all(call["tools"] is None for call in standalone)
    assert "BUG REPORT:" in standalone[0]["messages"][0]["content"] and "def test_repro" in \
        standalone[0]["messages"][0]["content"]
    assert outcome.chosen.number == 1 and outcome.applied


def test_the_step_hook_runs_it_once_per_turn(services, tmp_path, monkeypatch):
    from engine.coding.assist import loop_hooks

    project = make_project(tmp_path / "proj")
    fake = CandidateModel([], project)
    services.ollama.chat_stream = fake.chat_stream
    loop, _ = make_loop(services, project, left_s=40.0)        # no room: recorded, no model call
    seen = []
    real = C.run

    async def counted(*args, **kwargs):
        seen.append(args[1].kind)
        return await real(*args, **kwargs)

    monkeypatch.setattr(C, "run", counted)
    turn = SimpleNamespace(prompt_eval_count=12_000, estimated_tokens=0, content="", tool_calls=[])
    asyncio.run(loop_hooks.after_step(loop, turn, {"num_ctx": 32768}, 3))
    asyncio.run(loop_hooks.after_step(loop, turn, {"num_ctx": 32768}, 4))
    assert seen == ["reproduction"] and getattr(loop, C.DONE_ATTRIBUTE) is True and fake.calls == []
