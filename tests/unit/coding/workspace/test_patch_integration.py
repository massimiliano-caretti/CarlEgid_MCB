"""
PC-7.3, the patch integrator's code (engine/coding/workspace/patch_integration.py): ownership, apply, conflict and
rollback decided by git and code, never by a model; the snapshot a verdict is bound to (work_snapshot.py); the
ownership rules shared with the coding team (file_ownership.py). Real git repositories in a temporary folder.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from engine.coding.workspace import patch_integration as pi
from engine.coding.workspace.file_ownership import declared_overlaps, ownership_conflicts, owns
from engine.coding.workspace.work_snapshot import COMMIT, TREE, same_snapshot, snapshot_of

IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENTITY, *args], cwd=root, capture_output=True, text=True, check=True).stdout


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "src" / "api").mkdir(parents=True)
    (root / "src" / "ui").mkdir(parents=True)
    (root / "src" / "api" / "routes.py").write_text("def route():\n    return 1\n", encoding="utf-8")
    (root / "src" / "ui" / "view.py").write_text("def view():\n    return 'a'\n", encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")
    return root


def diff_of(root: Path, path: str, new_text: str) -> str:
    """The unified diff of one file's change, made in the repository then reverted (the worker's patch)."""
    target = root / path
    old = target.read_text(encoding="utf-8") if target.exists() else None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(new_text, encoding="utf-8")
    git(root, "add", "-N", path)
    diff = git(root, "diff", "--", path)
    if old is None:
        git(root, "rm", "-q", "--cached", path)
        target.unlink()
    else:
        target.write_text(old, encoding="utf-8")
    return diff


def passing(root: Path) -> list[pi.CheckRun]:
    return [pi.CheckRun("pytest -q", True, "2 passed")]


def failing(root: Path) -> list[pi.CheckRun]:
    return [pi.CheckRun("pytest -q", False, "1 failed")]


# --------------------------------------------------------------------------- #
# Ownership (shared with team_mode)
# --------------------------------------------------------------------------- #

def test_ownership_rules_are_the_coding_teams():
    from engine.agents.specialists.team_mode import TeamPart

    assert owns(["src/api/"], "src/api/routes.py") and owns(["src/*.py"], "src/x.py") and owns(["a.py"], "./a.py")
    assert not owns(["src/api/"], "src/ui/view.py") and owns(["src/api/**"], "src/api/x/y.py")
    parts = [TeamPart("a", files=["src/api/"]), TeamPart("b", files=["src/api/routes.py"])]
    assert declared_overlaps(parts) == ["a / b: src/api/routes.py"]
    assert TeamPart("a", files=["src/api/"]).owns("src/api/routes.py")
    outside, both = ownership_conflicts({"a": ["src/api/x.py", "src/ui/y.py"], "b": ["src/api/x.py"]}, parts)
    assert outside == ["a: src/ui/y.py", "b: src/api/x.py"] and both == ["src/api/x.py (a, b)"]


def test_patch_paths_reads_both_sides_of_a_diff():
    diff = "diff --git a/old.py b/new.py\nsimilarity index 90%\nrename from old.py\nrename to new.py\n"
    assert pi.patch_paths(diff) == ["old.py", "new.py"]
    assert pi.patch_paths("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n") == ["x.py"]
    assert pi.patch_paths("") == []


# --------------------------------------------------------------------------- #
# Snapshots
# --------------------------------------------------------------------------- #

def test_snapshot_names_the_commit_when_clean_and_the_tree_when_not(repo: Path, tmp_path: Path):
    clean = snapshot_of(repo)
    assert clean == COMMIT + git(repo, "rev-parse", "HEAD").strip()
    (repo / "src" / "api" / "routes.py").write_text("changed\n", encoding="utf-8")
    dirty = snapshot_of(repo)
    assert dirty.startswith(TREE) and dirty != clean and snapshot_of(repo) == dirty     # stable for the same files
    assert git(repo, "status", "--porcelain") == " M src/api/routes.py\n"              # the index is untouched
    (tmp_path / "plain").mkdir()
    assert snapshot_of(tmp_path / "plain") == ""
    assert same_snapshot(dirty, dirty) and not same_snapshot("", "") and not same_snapshot(dirty, clean)


# --------------------------------------------------------------------------- #
# integrate
# --------------------------------------------------------------------------- #

def test_patches_inside_their_files_are_applied_and_checked(repo: Path):
    api = pi.WorkerPatch("api", ["src/api/"], diff_of(repo, "src/api/routes.py", "def route():\n    return 2\n"))
    ui = pi.WorkerPatch("ui", ["src/ui/"], diff_of(repo, "src/ui/view.py", "def view():\n    return 'b'\n"))
    before = snapshot_of(repo)
    report = pi.integrate(repo, [api, ui], passing)
    assert report.status == pi.INTEGRATED and report.ok and report.applied == ["api", "ui"]
    assert report.snapshot_before == before and report.snapshot_after.startswith(TREE)
    assert report.snapshot_after == snapshot_of(repo)                              # the checks ran on this tree
    assert "return 2" in (repo / "src" / "api" / "routes.py").read_text() and not report.rolled_back
    assert any(command.startswith("git apply --whitespace=nowarn --check") for command in report.commands)
    assert "Integration: integrated" in report.text() and "Check passed: pytest -q" in report.text()


def test_a_file_outside_the_assigned_set_is_refused_and_nothing_is_applied(repo: Path):
    stray = pi.WorkerPatch("api", ["src/api/"], diff_of(repo, "src/ui/view.py", "x = 1\n"))
    report = pi.integrate(repo, [stray], passing)
    assert report.status == pi.REFUSED and report.outside == ["api: src/ui/view.py"] and report.commands == []
    assert "return 'a'" in (repo / "src" / "ui" / "view.py").read_text()


def test_two_workers_on_one_file_are_refused(repo: Path):
    first = pi.WorkerPatch("a", ["src/api/routes.py"], diff_of(repo, "src/api/routes.py", "one\n"))
    second = pi.WorkerPatch("b", ["src/*/routes.py"], diff_of(repo, "src/api/routes.py", "two\n"))
    report = pi.assess([first, second])
    assert report.status == pi.REFUSED and report.overlapping == ["src/api/routes.py (a, b)"]


@pytest.mark.parametrize("patches, question", [
    ([], "No worker patch"),
    ([pi.WorkerPatch("a", [], "diff --git a/x b/x\n")], "has no assigned files"),
    ([pi.WorkerPatch("a", ["x"], "")], "produced no change"),
    ([pi.WorkerPatch("a", ["x"], "not a diff")], "not a readable unified diff"),
])
def test_ambiguous_cases_are_questions_for_the_user(repo: Path, patches, question):
    report = pi.integrate(repo, patches, passing)
    assert report.status == pi.ASK_USER and any(question in q for q in report.questions)
    assert snapshot_of(repo).startswith(COMMIT)                                     # nothing written


def test_uncommitted_changes_are_a_question_and_are_kept(repo: Path):
    api = pi.WorkerPatch("api", ["src/api/"], diff_of(repo, "src/api/routes.py", "def route():\n    return 2\n"))
    (repo / "src" / "ui" / "view.py").write_text("mine\n", encoding="utf-8")
    report = pi.integrate(repo, [api], passing)
    assert report.status == pi.ASK_USER and "uncommitted changes" in report.questions[0]
    assert (repo / "src" / "ui" / "view.py").read_text() == "mine\n"


def test_a_conflict_rolls_back_every_patch_already_applied(repo: Path):
    api = pi.WorkerPatch("api", ["src/api/"], diff_of(repo, "src/api/routes.py", "def route():\n    return 2\n"))
    new_file = pi.WorkerPatch("new", ["src/new/"], diff_of(repo, "src/new/mod.py", "x = 1\n"))
    git(repo, "checkout", "-q", "-b", "other")
    (repo / "src" / "ui" / "view.py").write_text("def view():\n    return 'z'\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "ui moved on")
    stale = pi.WorkerPatch("ui", ["src/ui/"], diff_of(repo, "src/ui/view.py", "def view():\n    return 'y'\n"))
    git(repo, "checkout", "-q", "main")
    before = snapshot_of(repo)
    report = pi.integrate(repo, [api, new_file, stale], passing)
    assert report.status == pi.CONFLICT and report.conflicts[0].startswith("ui:") and report.rolled_back
    assert snapshot_of(repo) == before and not (repo / "src" / "new" / "mod.py").exists()
    assert report.checks == []                                                      # no check on a conflict


def test_failing_checks_roll_back_unless_kept(repo: Path):
    api = pi.WorkerPatch("api", ["src/api/"], diff_of(repo, "src/api/routes.py", "def route():\n    return 2\n"))
    before = snapshot_of(repo)
    report = pi.integrate(repo, [api], failing)
    assert report.status == pi.CHECKS_FAILED and report.rolled_back and snapshot_of(repo) == before
    kept = pi.integrate(repo, [api], failing, keep_on_failure=True)
    assert kept.status == pi.CHECKS_FAILED and not kept.rolled_back and snapshot_of(repo) != before


def test_not_a_git_repository_is_a_question(tmp_path: Path):
    report = pi.integrate(tmp_path, [pi.WorkerPatch("a", ["x.py"], "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n")])
    assert report.status == pi.ASK_USER and "not a git repository" in report.questions[0]


# --------------------------------------------------------------------------- #
# dry_run (a role's own chat turn: nothing written)
# --------------------------------------------------------------------------- #

def test_dry_run_combines_in_a_temporary_index_and_writes_nothing(repo: Path):
    api = pi.WorkerPatch("api", ["src/api/"], diff_of(repo, "src/api/routes.py", "def route():\n    return 2\n"))
    ui = pi.WorkerPatch("ui", ["src/ui/"], diff_of(repo, "src/ui/view.py", "def view():\n    return 'b'\n"))
    (repo / "notes.txt").write_text("uncommitted is fine here\n", encoding="utf-8")
    before = snapshot_of(repo)
    report = pi.dry_run(repo, [api, ui])
    assert report.ok and report.applied == ["api", "ui"] and report.snapshot_after.startswith(TREE)
    assert snapshot_of(repo) == before and git(repo, "status", "--porcelain") == "?? notes.txt\n"
    conflict = pi.dry_run(repo, [api, pi.WorkerPatch("api2", ["src/api/"], api.diff)])
    assert conflict.status == pi.REFUSED                                            # one file, two workers


def test_dry_run_reports_a_conflict_without_touching_files(repo: Path):
    diff = diff_of(repo, "src/api/routes.py", "def route():\n    return 2\n")
    api = pi.WorkerPatch("api", ["src/api/routes.py"], diff)
    (repo / "src" / "api" / "routes.py").write_text("someone else's\n", encoding="utf-8")
    report = pi.dry_run(repo, [api])
    assert report.status == pi.CONFLICT and (repo / "src" / "api" / "routes.py").read_text() == "someone else's\n"


def test_worker_patches_reads_a_briefs_inputs():
    found = pi.worker_patches([{"name": "a", "files": "src/", "diff": "d"}, "junk", {"files": ["x", " "]}])
    assert [(p.name, p.files, p.diff) for p in found] == [("a", ["src/"], "d"), ("worker3", ["x"], "")]
