"""
F113: patches compared in isolated copies, end to end on a real git repository (no model, no GPU, no network: the
specialist, the judge and the pairwise judge are stubs; the project's tests really run in each worktree).

The adversarial setup: a patch that passes every test but the judge dislikes (rating 1, a long diff) against patches
with KNOWN REGRESSIONS the judge loves (rating 10, small diffs, pairwise always for them). The regressions must never
win on score, the user's tree must stay untouched until a winner is applied, and the worktrees must be cleaned up.
The stubs also count the model calls: the budget of N attempts against a single one.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import subprocess
from pathlib import Path

from engine.coding.workspace.worktrees import FileChange, text_hash

BUGGY = "def add(a, b):\n    return a - b\n\n\ndef sub(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"
FIXED = BUGGY.replace("return a - b\n\n\ndef sub", "return a + b\n\n\ndef sub", 1)
TESTS = ("from calc import add, mul, sub\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n"
         "def test_sub():\n    assert sub(8, 3) == 5\n"
         + "".join(f"\n\ndef test_mul_{n}():\n    assert mul({n}, 1) == {n}\n" for n in range(1, 8)))
# 9 tests, test_add fails before the attempts
NOTE = "".join(f"# Explanation line {n} of a long note about the fix.\n" for n in range(150))


def git(project: Path, *args: str) -> str:
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(project), *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True)
    (root / "calc.py").write_text(BUGGY)
    (root / "test_calc.py").write_text(TESTS)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-qm", "init")
    return root


def snapshot(project: Path) -> dict[str, str]:
    return {p.relative_to(project).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()
            for p in sorted(project.rglob("*")) if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts}


def make_context(services, project_root):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], code_folder=str(project_root))
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


# Patches by attempt number: (calc.py content, extra files). The good one is long and the judge rates it 1
GOOD = (NOTE + FIXED, {})
SWAP = (FIXED.replace("def sub(a, b):\n    return a - b", "def sub(a, b):\n    return b - a"),   # fixes add, breaks sub
        {"test_swap.py": "from calc import sub\n\n\ndef test_swapped():\n    assert sub(3, 5) == 2\n"})
BREAK = (BUGGY.replace("return a * b", "return a * b if a != 7 else 0"), {})               # breaks mul, add unfixed
TIDY = ("# tidy\n" + FIXED, {})                                                             # good, judged 4


def write_patch(root: Path, patch) -> None:
    calc, extra = patch
    (root / "calc.py").write_text(calc)
    for name, text in extra.items():
        (root / name).write_text(text)


class ModelStub:
    """Specialist + judge + pairwise judge without a model; counts every model call."""

    def __init__(self, monkeypatch, services, patches: dict[int, tuple], main: Path):
        self.agent_runs: list[int] = []
        self.judge_calls = self.pairwise_calls = 0
        self.main, self.main_before = main, snapshot(main)
        self.patches = patches

        async def run_specialist(agent, task, context, isolation=None):
            number = int(re.search(r"#(\d+)", isolation.label).group(1))
            root = Path(isolation.project_root)
            assert root.resolve() != main.resolve() and not root.resolve().is_relative_to(main.resolve())
            assert snapshot(main) == self.main_before                      # the user's tree, untouched meanwhile
            self.agent_runs.append(number)
            write_patch(root, self.patches[number])
            return f"attempt {number} done", []

        async def chat(model, messages, **kwargs):
            prompt = messages[-1]["content"]
            if "WINNER:" in prompt:                                       # always against the long note
                self.pairwise_calls += 1
                a = prompt.split("CHANGE A", 1)[1].split("CHANGE B", 1)[0]
                return {"content": f"WINNER: {'B' if NOTE[:30] in a else 'A'}\nREASON: shorter."}
            self.judge_calls += 1
            rating = 1 if "Explanation line" in prompt else 4 if "# tidy" in prompt else 10
            return {"content": f"RATING: {rating}\nSUMMARY: a judgement."}

        monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist", run_specialist)
        monkeypatch.setattr(services.ollama, "chat", chat)


def assert_cleaned(services, project: Path) -> None:
    assert services.worktrees.list() == [] and not services.worktrees.active_groups
    assert git(project, "branch", "--list", "carlegid/*").strip() == ""
    assert len(git(project, "worktree", "list").strip().splitlines()) == 1     # only the main working tree


def test_arena_regressions_never_win_on_the_judges_score(services, tmp_path, monkeypatch):
    from engine.agents.specialists.arena_runner import run_arena
    from engine.coding.strategies.arena import arena_store

    project = make_repo(tmp_path / "repo")
    stub = ModelStub(monkeypatch, services, {1: SWAP, 2: GOOD, 3: BREAK}, project)
    context = make_context(services, project)
    record = asyncio.run(run_arena(context, "fix add", attempts=3))

    swap, good, broken = record.attempt(1), record.attempt(2), record.attempt(3)
    assert record.baseline_tests["failed"] == 1 and record.baseline_tests["failing_names"]
    assert good.tests_ran and good.tests_failed == 0 and good.judge_rating == 1
    assert swap.judge_rating == 10 and swap.tests_failed == 1          # as many failures as before: a different test
    assert swap.score > good.score and broken.score > good.score        # the textual score prefers the regressions...
    assert record.auto_pick == 2 and record.validated is True           # ...the pick does not
    assert record.ranking()[0] is good
    assert "test_sub" in record.not_eligible(swap) and "introduced" in record.not_eligible(broken)
    assert record.public()["best_attempt"] == 2
    assert good.cross_ran and good.cross_failed and not swap.cross_ran  # the swap's own test fails on the good patch
    # Budget: one agent run + one judge call per attempt; no pairwise call (one eligible attempt only)
    assert stub.agent_runs == [1, 2, 3] and stub.judge_calls == 3 and stub.pairwise_calls == 0

    assert snapshot(project) == stub.main_before and git(project, "status", "--porcelain") == ""
    assert_cleaned(services, project)
    arena_store(services).apply(services, record, 2)
    assert (project / "calc.py").read_text() == GOOD[0] and not (project / "test_swap.py").exists()


def test_arena_pairwise_judge_only_between_eligible_attempts(services, tmp_path, monkeypatch):
    from engine.agents.specialists.arena_runner import run_arena

    project = make_repo(tmp_path / "repo")
    stub = ModelStub(monkeypatch, services, {1: SWAP, 2: GOOD, 3: TIDY}, project)
    record = asyncio.run(run_arena(make_context(services, project), "fix add", attempts=3))
    # Two eligible attempts: the pairwise judge (both orders) decides between them, never with the swap
    assert stub.pairwise_calls == 2 and record.pairwise["a"] in (2, 3) and record.pairwise["b"] in (2, 3)
    assert record.auto_pick == 3 and record.validated is True
    assert snapshot(project) == stub.main_before
    assert_cleaned(services, project)


def test_all_regressions_give_no_validated_winner(services, tmp_path, monkeypatch):
    from engine.agents.specialists.arena_runner import run_arena

    project = make_repo(tmp_path / "repo")
    stub = ModelStub(monkeypatch, services, {1: SWAP, 2: BREAK}, project)
    record = asyncio.run(run_arena(make_context(services, project), "fix add", attempts=2))
    assert record.auto_pick is None and record.validated is False and record.public()["best_attempt"] is None
    assert snapshot(project) == stub.main_before
    assert_cleaned(services, project)


def turn_in_project(project: Path, patch) -> list[FileChange]:
    """The turn's own changes, already written into the project (best-of-N attempt 1)."""
    before = (project / "calc.py").read_text()
    write_patch(project, patch)
    changes = [FileChange("calc.py", before, patch[0], text_hash(before))]
    return changes + [FileChange(name, None, text, text_hash(None)) for name, text in patch[1].items()]


def test_best_of_n_switches_away_from_a_regressing_turn(services, tmp_path, monkeypatch):
    from engine.agents.strategy.best_of_n import run_best_of_n
    from engine.coding.strategies.arena import arena_store

    project = make_repo(tmp_path / "repo")
    base = turn_in_project(project, SWAP)                    # the turn itself broke sub
    stub = ModelStub(monkeypatch, services, {2: GOOD}, project)
    record = asyncio.run(run_best_of_n(make_context(services, project), "fix add", 2, base))

    turn, good = record.attempt(1), record.attempt(2)
    assert turn.score > good.score and "test_sub" in record.not_eligible(turn)
    assert record.auto_pick == 2 and record.applied_attempt == 1
    assert snapshot(project) == stub.main_before            # the copies did not touch the turn's changes
    # Budget: the turn is only scored (one judge call, no agent run); one extra agent run + its judge call
    assert stub.agent_runs == [2] and stub.judge_calls == 2 and stub.pairwise_calls == 0
    assert_cleaned(services, project)

    arena_store(services).switch(services, record, 2)
    assert (project / "calc.py").read_text() == GOOD[0] and not (project / "test_swap.py").exists()


def test_best_of_n_keeps_a_good_turn_against_a_higher_scored_regression(services, tmp_path, monkeypatch):
    from engine.agents.strategy.best_of_n import run_best_of_n

    project = make_repo(tmp_path / "repo")
    base = turn_in_project(project, GOOD)
    stub = ModelStub(monkeypatch, services, {2: SWAP, 3: BREAK}, project)
    record = asyncio.run(run_best_of_n(make_context(services, project), "fix add", 3, base))
    assert record.attempt(2).score > record.attempt(1).score
    assert record.auto_pick == 1 and record.validated is True
    assert snapshot(project) == stub.main_before and (project / "calc.py").read_text() == GOOD[0]
    assert_cleaned(services, project)


# --------------------------------------------------------------------------- #
# F113b: N attempts within ONE attempt's budget (agent.best_of_n_budget split; the request's best_of_n)
# --------------------------------------------------------------------------- #

def test_split_budget_never_exceeds_the_single_attempt():
    from engine.agents.strategy.strategy_budget import split_budget

    for steps in (0, 1, 2, 3, 7, 50, 75):
        for seconds in (0.0, 59.0, 300.0, 900.0):
            for attempts in (0, 1, 2, 3, 4):
                count, each_steps, each_s = split_budget(steps, seconds, attempts)
                assert 1 <= count <= max(1, attempts)
                assert count * each_steps <= steps and count * each_s <= seconds + 1e-9
                if count == 1:
                    assert (each_steps, each_s) == (steps, seconds)       # no split: the single attempt as it is
    assert split_budget(50, 600, 2) == (2, 25, 300.0)
    assert split_budget(3, 600, 4) == (3, 1, 200.0)                       # fewer attempts than steps allow


def test_split_plan_only_when_split_and_best_of_n_wanted():
    from engine.agents.strategy import best_of_n as bon
    from engine.core.settings.agent import AgentSettings

    agent = AgentSettings()
    assert (agent.best_of_n, agent.best_of_n_budget) == ("off", "full")       # the defaults: nothing changes
    common = dict(effort="normal", coding=True, eligible=True, max_steps=50, time_budget_s=600)
    assert bon.split_plan(agent, **common) is None                             # full: the turn as before
    assert bon.split_plan(agent, attempts=2, **common) is None                 # N=2 full: the turn as before
    assert bon.split_plan(agent, budget="split", **common) is None             # split, best-of-N off
    plan = bon.split_plan(agent, attempts=2, budget="split", **common)
    assert (plan.attempts, plan.steps, plan.seconds, plan.total_s, plan.reason) == (2, 25, 300.0, 600.0, "request")
    assert bon.split_plan(agent, attempts=0, budget="split", **common) is None
    assert bon.split_plan(agent, attempts=2, budget="split", tree_search=True, **common) is None
    assert bon.split_plan(agent, attempts=2, budget="split", **{**common, "eligible": False}) is None
    assert bon.split_plan(agent, attempts=2, budget="split", **{**common, "coding": False}) is None
    assert bon.split_plan(agent, attempts=2, budget="split", **{**common, "effort": "fast"}) is None
    no_budget = bon.split_plan(agent, attempts=2, budget="split", **{**common, "time_budget_s": None})
    assert no_budget.total_s == agent.arena_attempt_timeout_s and no_budget.seconds == agent.arena_attempt_timeout_s / 2
    agent.best_of_n, agent.best_of_n_budget = "on", "split"                    # the settings alone
    assert bon.split_plan(agent, **{**common, "effort": "heavy"}).attempts == 3


def test_split_plan_extras_share_what_the_turn_left():
    from engine.agents.strategy.best_of_n import MIN_ATTEMPT_S, SplitPlan

    plan = SplitPlan(attempts=3, steps=16, seconds=200.0, total_s=600.0)
    assert plan.extras(150) == (3, 200.0)                  # the turn used less than its share: each extra its share
    count, each = plan.extras(300)
    assert count == 3 and each == 150.0 and 300 + 2 * each <= plan.total_s
    count, each = plan.extras(600 - 1.5 * MIN_ATTEMPT_S)  # room for one extra only
    assert count == 2 and each >= MIN_ATTEMPT_S
    assert plan.extras(590) == (1, 0.0) and plan.extras(900) == (1, 0.0)
    for used in range(0, 700, 37):
        count, each = plan.extras(used)
        assert each <= plan.seconds and (count == 1 or used + (count - 1) * each <= plan.total_s + 1e-9)


def test_request_attempts_override_the_setting_in_the_trigger(tmp_path):
    from types import SimpleNamespace

    from engine.agents.strategy.best_of_n import requested_attempts, trigger
    from engine.core.settings.agent import AgentSettings

    agent = AgentSettings()
    loop = SimpleNamespace(modified_files=[tmp_path / "calc.py"])
    context = SimpleNamespace(project_root=tmp_path, restricted=False, computer_access=True, plan_mode=False,
                              agent_label=None)
    assert trigger(agent, loop, context, "normal") == ""                       # setting off
    assert trigger(agent, loop, context, "normal", 2) == "request"
    assert trigger(agent, loop, context, "fast", 2) == ""
    agent.best_of_n = "on"
    assert trigger(agent, loop, context, "normal") == "on" and trigger(agent, loop, context, "normal", 0) == ""
    assert trigger(agent, SimpleNamespace(modified_files=[]), context, "normal", 2) == ""
    assert [requested_attempts(v) for v in (None, 0, 1, 2, 4, 9, "x", True)] == [None, 0, 0, 2, 4, 4, None, None]


def _end_of_turn(monkeypatch, tmp_path, plan=None, attempts=None, setting="off"):
    """maybe_best_of_n with stubs around it: the run_best_of_n calls it makes ([] = none)."""
    from types import SimpleNamespace

    from engine.agents.strategy import best_of_n as bon
    from engine.core.settings.agent import AgentSettings

    calls: list[tuple] = []

    async def fake_run(context, task, count, base, **options):
        calls.append((count, options.get("max_steps"), options.get("timeout_s")))
        return SimpleNamespace(attempts=[])

    async def fake_conclude(services, loop, context, record, *args):
        return record

    async def with_gpu(services):
        return True

    monkeypatch.setattr(bon, "run_best_of_n", fake_run)
    monkeypatch.setattr(bon, "_conclude", fake_conclude)
    monkeypatch.setattr(bon, "gpu_available", with_gpu)
    monkeypatch.setattr(bon, "turn_changes", lambda services, context: [FileChange("calc.py", "a", "b", text_hash("a"))])
    agent = AgentSettings()
    agent.best_of_n = setting
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent))
    loop = SimpleNamespace(modified_files=[tmp_path / "calc.py"], best_of_n_plan=plan, steps=5,
                           _trace=SimpleNamespace(event=lambda *a, **k: None))
    context = SimpleNamespace(project_root=tmp_path, restricted=False, computer_access=True, plan_mode=False,
                              agent_label=None)
    asyncio.run(bon.maybe_best_of_n(services, loop, context, task="fix add", final_text="done", effort="normal",
                                    model_name="m", emit=None, turn_seconds=200.0, attempts=attempts))
    return calls


def test_end_of_turn_full_and_split_budgets(monkeypatch, tmp_path):
    from engine.agents.strategy.best_of_n import SplitPlan

    assert _end_of_turn(monkeypatch, tmp_path) == []                                       # off: nothing
    assert _end_of_turn(monkeypatch, tmp_path, attempts=2) == [(2, None, None)]            # N=2 full: Arena budget
    assert _end_of_turn(monkeypatch, tmp_path, setting="on") == [(2, None, None)]          # the setting: adaptive N
    plan = SplitPlan(attempts=2, steps=25, seconds=300.0, total_s=600.0, reason="request")
    assert _end_of_turn(monkeypatch, tmp_path, plan=plan, attempts=2) == [(2, 25, 300.0)]  # split: the plan's share
    late = SplitPlan(attempts=2, steps=25, seconds=300.0, total_s=210.0, reason="request")
    assert _end_of_turn(monkeypatch, tmp_path, plan=late, attempts=2) == []                # nothing left: no extra


def test_split_extra_attempt_runs_with_the_plans_steps(services, tmp_path, monkeypatch):
    import engine.agents.specialists.specialist_runner as runner
    from engine.agents.strategy.best_of_n import run_best_of_n

    project = make_repo(tmp_path / "repo")
    base = turn_in_project(project, SWAP)
    stub = ModelStub(monkeypatch, services, {2: GOOD}, project)
    seen: list = []
    inner = runner.run_specialist

    async def spy(agent, task, context, isolation=None):
        seen.append(isolation.max_steps)
        return await inner(agent, task, context, isolation)

    monkeypatch.setattr(runner, "run_specialist", spy)
    record = asyncio.run(run_best_of_n(make_context(services, project), "fix add", 2, base, max_steps=7,
                                       timeout_s=120.0))
    assert seen == [7] and stub.agent_runs == [2] and record.auto_pick == 2
    assert_cleaned(services, project)


def test_attempt_deadline_closes_the_loop_at_a_step_boundary():
    import time
    from types import SimpleNamespace

    from engine.agents.loop import chat_budget

    events: list[str] = []
    loop = SimpleNamespace(attempt_deadline=time.monotonic() - 1, steps=4,
                           _config=SimpleNamespace(coding=True, max_steps=25),
                           _trace=SimpleNamespace(event=lambda kind, *a, **k: events.append(kind)))
    assert chat_budget.must_close(loop) and events == ["attempt_time_over"]
    assert "time share of its best-of-N attempt after 4 of 25 steps" in chat_budget.stop_text(loop)
    loop = SimpleNamespace(attempt_deadline=time.monotonic() + 60, _config=SimpleNamespace(coding=True), _ctx=None)
    assert not chat_budget.must_close(loop)
    assert not chat_budget.must_close(SimpleNamespace(_config=SimpleNamespace(coding=True), _ctx=None))
    paused = SimpleNamespace(attempt_deadline=100.0, _ctx=None)
    chat_budget.paused(paused, 30)                     # the user's time in a dialog is not the attempt's
    assert paused.attempt_deadline == 130.0


def test_turn_start_split_only_for_eligible_coding_turns(tmp_path):
    from types import SimpleNamespace

    from engine.agents.chat.turn_phases.loop_run import _best_of_n_split
    from engine.core.settings.agent import AgentSettings

    agent = AgentSettings()
    turn = SimpleNamespace(tool_context=SimpleNamespace(computer_access=True), plan_turn=False, lean=False,
                           agent_def=None, project_root=tmp_path, coding_task=True, effort_decision=None)
    request = SimpleNamespace(effort="normal", restricted=False, time_budget_s=600, best_of_n=2,
                              best_of_n_budget=None, tree_search=None)
    assert _best_of_n_split(agent, turn, request, 50, False) is None              # budget full: as before
    request.best_of_n_budget = "split"
    assert _best_of_n_split(agent, turn, request, 50, False).steps == 25
    assert _best_of_n_split(agent, turn, request, 50, True) is None               # a quick turn
    turn.lean = True
    assert _best_of_n_split(agent, turn, request, 50, False) is None
