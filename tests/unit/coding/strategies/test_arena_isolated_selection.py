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
