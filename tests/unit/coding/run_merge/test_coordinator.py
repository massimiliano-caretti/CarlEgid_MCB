"""
SG-7, the merge coordinator (engine/coding/run_merge/coordinator.py) on real projects: temporary git repositories and a
plain folder, the runs made in real isolated copies (WorktreeManager) and collected as the delegations collect them.
The model is a scripted function; the tests hook selects the tests of the touched files with the repository's own
selection (verification/impact.select_tests) and runs them with pytest.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from engine.coding.run_merge import report as R
from engine.coding.run_merge.coordinator import FAILED, NONE, PASSED, MergeHooks, merge_runs
from engine.coding.run_merge.coordinator import RelatedTests as Outcome
from engine.coding.run_merge.runs import MergeRun
from engine.coding.workspace.worktrees import WorktreeManager

IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")

CALC = """def add(a, b):
    total = a + b
    return total


def describe(value):
    text = str(value)
    return text


def scale(value, factor):
    result = value * factor
    return result
"""
TEST_CALC = """from calc import add, scale


def test_add():
    assert add(2, 3) == 5


def test_scale():
    assert scale(2, 3) == 6
"""


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENTITY, *args], cwd=root, capture_output=True, text=True, check=True).stdout


def make_project(root: Path, with_git: bool = True) -> Path:
    (root / "tests").mkdir(parents=True)
    (root / "calc.py").write_text(CALC, encoding="utf-8")
    (root / "util.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(TEST_CALC, encoding="utf-8")
    (root / "locales.json").write_text('{\n  "hello": "Hello"\n}\n', encoding="utf-8")
    (root / "package-lock.json").write_text('{\n  "lockfileVersion": 3\n}\n', encoding="utf-8")
    if with_git:
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "start")
    return root


def make_run(manager: WorktreeManager, project: Path, run_id: str, edits: dict[str, str | None], task: str) -> MergeRun:
    """A run as an isolated delegation makes it: a real isolated copy, edited, its changes collected, removed."""
    async def scenario() -> MergeRun:
        copy = await manager.create(project, run_id, 1)
        for path, text in edits.items():
            target = copy.path / path
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
        changes, _ = manager.collect_changes(copy)
        await manager.remove(copy)
        return MergeRun(run_id, task, changes, size=sum(len((c.after or "").splitlines()) for c in changes))
    return asyncio.run(scenario())


@pytest.fixture()
def manager(tmp_path: Path) -> WorktreeManager:
    return WorktreeManager(tmp_path / "worktrees")


def pytest_hook(calls: list[list[str]] | None = None):
    """The tests of the touched files, selected by the repository's impact selection, run with pytest."""
    from engine.coding.verification.impact import select_tests

    async def tests(root: Path, paths: list[str]) -> Outcome:
        selection = select_tests(root, paths)
        if calls is not None:
            calls.append(list(selection.files))
        if not selection.files:
            return Outcome(NONE, "no test covers the touched files")
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *selection.files],
                              cwd=root, capture_output=True, text=True, timeout=120)
        failing = sorted({line.split(" ")[1] for line in done.stdout.splitlines() if line.startswith("FAILED ")})
        return Outcome(PASSED if done.returncode == 0 else FAILED, done.stdout.strip().splitlines()[-1], failing)
    return tests


def merge(project: Path, runs: list[MergeRun], **hooks) -> R.MergeReport:
    return asyncio.run(merge_runs(project, runs, MergeHooks(**hooks)))


# --------------------------------------------------------------------------- #
# Clean merges
# --------------------------------------------------------------------------- #

def test_two_runs_on_different_files_both_merge_with_a_restore_point(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    first = make_run(manager, project, "runa", {"util.py": "def helper():\n    return 2\n"}, "helper returns 2")
    second = make_run(manager, project, "runb", {"calc.py": CALC.replace("a + b", "b + a")}, "commute add")
    saved: list[str] = []
    calls: list[list[str]] = []
    report = merge(project, [first, second], tests=pytest_hook(calls),
                   before_write=lambda target, original: saved.append(target.name))
    assert [o.status for o in report.outcomes] == [R.MERGED, R.MERGED]
    assert [f.how for o in report.outcomes for f in o.files] == [R.AS_IS, R.AS_IS]
    assert "return 2" in (project / "util.py").read_text() and "b + a" in (project / "calc.py").read_text()
    assert sorted(saved) == ["calc.py", "util.py"]
    assert calls == [[], ["tests/test_calc.py"]]          # util.py has no test; calc.py's own test ran
    assert "passed" in report.outcomes[1].tests and report.outcomes[0].tests == "no test covers the touched files"
    assert "MERGED: run runa" in report.text() and report.engine == "git merge-file"


def test_compatible_edits_of_the_same_function_merge_by_git(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    top = make_run(manager, project, "runa", {"calc.py": CALC.replace("total = a + b", "total = (a + b)")}, "parens")
    bottom = make_run(manager, project, "runb", {"calc.py": CALC.replace("result = value * factor",
                                                                         "result = factor * value")}, "swap")
    report = merge(project, [top, bottom], tests=pytest_hook())
    assert [o.status for o in report.outcomes] == [R.MERGED, R.MERGED]
    assert report.outcomes[1].files[0].how == R.GIT_MERGE
    text = (project / "calc.py").read_text()
    assert "total = (a + b)" in text and "result = factor * value" in text


def test_a_run_collected_after_another_was_applied_finds_its_base_in_git(tmp_path, manager):
    """The later run's recorded `before` is the project after the first run: its base comes from the git history."""
    project = make_project(tmp_path / "proj")
    copy = asyncio.run(manager.create(project, "runb", 1))
    (copy.path / "calc.py").write_text(CALC.replace("result = value * factor", "result = factor * value"))
    (project / "calc.py").write_text(CALC.replace("total = a + b", "total = (a + b)"))    # the user's edit meanwhile
    changes, _ = manager.collect_changes(copy)
    asyncio.run(manager.remove(copy))
    report = merge(project, [MergeRun("runb", "swap", changes)])
    assert report.outcomes[0].status == R.MERGED and report.outcomes[0].files[0].how == R.GIT_MERGE
    text = (project / "calc.py").read_text()
    assert "total = (a + b)" in text and "result = factor * value" in text


# --------------------------------------------------------------------------- #
# Conflicts
# --------------------------------------------------------------------------- #

def test_a_true_conflict_is_resolved_by_the_model_keeping_both(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    logged = make_run(manager, project, "runa", {"calc.py": CALC.replace("    text = str(value)\n",
                                                                         "    text = str(value).strip()\n")}, "strip")
    upper = make_run(manager, project, "runb", {"calc.py": CALC.replace("    text = str(value)\n",
                                                                        "    text = str(value).upper()\n")}, "upper")
    prompts: list[str] = []

    async def ask(prompt: str) -> str:
        prompts.append(prompt)
        return "<<<RESOLVED 1>>>\n    text = str(value).strip().upper()\n<<<END>>>"

    report = merge(project, [logged, upper], ask=ask, tests=pytest_hook())
    assert [o.status for o in report.outcomes] == [R.MERGED, R.RESOLVED]
    assert report.outcomes[1].files[0].how == R.MODEL
    assert "str(value).strip().upper()" in (project / "calc.py").read_text()
    prompt = prompts[0]
    assert "BOTH intents" in prompt and "--- project\n    text = str(value).strip()" in prompt
    assert "--- base\n    text = str(value)\n" in prompt and "--- run\n    text = str(value).upper()" in prompt
    assert "the result of: strip" in prompt and "upper" in prompt


def test_a_resolution_that_breaks_the_tests_is_rolled_back(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    first = make_run(manager, project, "runa", {"calc.py": CALC.replace("total = a + b", "total = b + a")}, "commute")
    second = make_run(manager, project, "runb", {"calc.py": CALC.replace("total = a + b", "total = a + b + 0")}, "zero")

    async def ask(prompt: str) -> str:                 # parses, but adds 1: test_add fails
        return "<<<RESOLVED 1>>>\n    total = b + a + 1\n<<<END>>>"

    report = merge(project, [first, second], ask=ask, tests=pytest_hook())
    assert [o.status for o in report.outcomes] == [R.MERGED, R.LEFT]
    left = report.outcomes[1]
    assert left.reason.key.startswith("the tests failed after the merge") and "test_add" in left.conflict
    assert "total = b + a\n" in (project / "calc.py").read_text()              # the first run stays, the second undone
    assert "LEFT FOR THE USER: run runb" in report.text()


def test_a_resolution_that_does_not_parse_leaves_the_run_and_its_files(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    first = make_run(manager, project, "runa", {"calc.py": CALC.replace("total = a + b", "total = b + a"),
                                                "util.py": "def helper():\n    return 3\n"}, "two files")
    second = make_run(manager, project, "runb", {"calc.py": CALC.replace("total = a + b", "total = a + b + 0"),
                                                 "util.py": "def helper():\n    return 3\n"}, "same util")

    async def ask(prompt: str) -> str:
        return "<<<RESOLVED 1>>>\n    total = (b + a\n<<<END>>>"

    before = (project / "calc.py").read_text()
    report = merge(project, [second, first], ask=ask)
    assert report.order == ["runb", "runa"] and [o.status for o in report.outcomes] == [R.MERGED, R.LEFT]
    left = report.outcomes[1]
    assert "does not parse" in str(left.reason) and "<<<<<<< project" in left.conflict
    assert (project / "calc.py").read_text() == before.replace("a + b", "a + b + 0", 1)   # the merged run only


def test_no_model_leaves_the_conflict_for_the_user_never_one_side(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    a = make_run(manager, project, "runa", {"calc.py": CALC.replace("total = a + b", "total = b + a")}, "a")
    b = make_run(manager, project, "runb", {"calc.py": CALC.replace("total = a + b", "total = a + b + 0")}, "b")
    report = merge(project, [a, b])
    assert [o.status for o in report.outcomes] == [R.MERGED, R.LEFT]
    assert "no model" in str(report.outcomes[1].reason)
    assert "total = b + a\n" in (project / "calc.py").read_text()


# --------------------------------------------------------------------------- #
# Generated files, order, a folder without git
# --------------------------------------------------------------------------- #

def test_generated_files_follow_their_data_rule(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    one = make_run(manager, project, "runa", {"locales.json": '{\n  "hello": "Hello",\n  "bye": "Bye"\n}\n',
                                              "package-lock.json": '{\n  "lockfileVersion": 3,\n  "a": 1\n}\n'}, "one")
    two = make_run(manager, project, "runb", {"locales.json": '{\n  "hello": "Hello",\n  "yes": "Yes"\n}\n'}, "two")
    three = make_run(manager, project, "runc", {"package-lock.json": '{\n  "lockfileVersion": 3,\n  "b": 2\n}\n'},
                     "three")
    report = asyncio.run(merge_runs(project, [one, two, three], MergeHooks(), ["runa", "runb", "runc"]))
    by_id = {o.run_id: o for o in report.outcomes}
    assert by_id["runa"].status == R.MERGED
    assert by_id["runb"].status == R.RESOLVED and by_id["runb"].files[0].how == R.UNION_KEYS
    assert '"bye": "Bye"' in (project / "locales.json").read_text() and '"yes": "Yes"' in (project / "locales.json").read_text()
    assert by_id["runc"].status == R.LEFT and "no command to rebuild it" in str(by_id["runc"].reason)


def test_a_declared_rebuild_command_rebuilds_the_lockfile(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    (project / "CarlEgid.md").write_text("---\nmerge:\n  regenerate:\n    package-lock.json: npm i --package-lock-only\n"
                                         "---\n", encoding="utf-8")
    one = make_run(manager, project, "runa", {"package-lock.json": '{\n  "lockfileVersion": 3,\n  "a": 1\n}\n'}, "a")
    two = make_run(manager, project, "runb", {"package-lock.json": '{\n  "lockfileVersion": 3,\n  "b": 2\n}\n'}, "b")
    rebuilt: list[tuple[str, str]] = []

    async def rebuild(root: Path, path: str, command: str) -> str:
        rebuilt.append((path, command))
        (root / path).write_text('{\n  "lockfileVersion": 3,\n  "a": 1,\n  "b": 2\n}\n')
        return ""

    report = merge(project, [one, two], rebuild=rebuild)
    assert [o.status for o in report.outcomes] == [R.MERGED, R.RESOLVED]
    assert rebuilt == [("package-lock.json", "npm i --package-lock-only")]
    assert report.outcomes[1].files[0].how == R.REBUILT


def test_the_users_order_is_kept_and_the_default_puts_unshared_runs_first(tmp_path, manager):
    project = make_project(tmp_path / "proj")
    shared_a = make_run(manager, project, "runa", {"calc.py": CALC.replace("total = a + b", "total = (a + b)")}, "a")
    shared_b = make_run(manager, project, "runb", {"calc.py": CALC.replace("result = value * factor",
                                                                           "result = factor * value")}, "b")
    alone = make_run(manager, project, "runc", {"util.py": "def helper():\n    return 9\n"}, "c")
    assert asyncio.run(merge_runs(project, [shared_a, shared_b, alone], MergeHooks(), None)).order[0] == "runc"
    project2 = make_project(tmp_path / "proj2")
    run = make_run(manager, project2, "rund", {"util.py": "def helper():\n    return 5\n"}, "d")
    other = make_run(manager, project2, "rune", {"calc.py": CALC.replace("a + b", "b + a")}, "e")
    chosen = asyncio.run(merge_runs(project2, [run, other], MergeHooks(), ["rune"]))
    assert chosen.order == ["rune"] and "return 1" in (project2 / "util.py").read_text()


def test_a_folder_without_git_merges_in_python(tmp_path, manager):
    project = make_project(tmp_path / "plain", with_git=False)
    top = make_run(manager, project, "runa", {"calc.py": CALC.replace("total = a + b", "total = (a + b)")}, "parens")
    bottom = make_run(manager, project, "runb", {"calc.py": CALC.replace("result = value * factor",
                                                                         "result = factor * value"),
                                                 "util.py": None}, "swap, drop util")
    report = merge(project, [top, bottom], tests=pytest_hook())
    assert [o.status for o in report.outcomes] == [R.MERGED, R.MERGED] and report.engine == "3-way text merge"
    assert {f.path: f.how for f in report.outcomes[1].files} == {"calc.py": R.TEXT_MERGE, "util.py": R.AS_IS}
    text = (project / "calc.py").read_text()
    assert "total = (a + b)" in text and "result = factor * value" in text and not (project / "util.py").exists()
