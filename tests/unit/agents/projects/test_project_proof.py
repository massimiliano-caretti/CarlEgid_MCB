"""
PC-8 A4: the checks of a project's team patch are bound to the files they ran on. Read later, they still hold while
the files are those; after an edit by hand of an applied file, part of the patch undone, a patch prepared again (a
rebase, a task run again) or a base pinned again they are stale, and the board, the terminal and the JSON name the
files and the checks to run again. Against a commit (the one of a pull request) the same comparison says whether
the commit holds exactly what was checked.
"""

from __future__ import annotations

import subprocess

from engine.agents.projects import actions, checks, integration, views
from engine.coding.workspace.worktrees import FileChange
from tests.unit.agents.projects.test_patch_checks import FakeTests, Writer, folder, run_project  # noqa: F401


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True)


def test_the_checks_hold_until_an_applied_file_is_edited(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests())
    assert finished.integration["checks"]["files"].keys() == {"calc.py", "test_calc.py"}
    assert checks.recheck(finished)["state"] == "current"
    actions.apply(services, store, finished)
    applied = store.load(finished.id)
    assert checks.recheck(applied) == {"state": "current", "why": "", "changed": [], "rerun": []}
    (folder / "calc.py").write_text("def add(a, b):\n    return b + a\n")              # an edit by hand
    (folder / "test_calc.py").unlink()                                                  # part of the patch undone
    held = checks.recheck(applied)
    assert held["state"] == "stale" and held["changed"] == ["calc.py", "test_calc.py"]
    assert "after the checks ran on them" in held["why"]
    assert [item.split(" (")[0] for item in held["rerun"]] == [checks.COMBINED]
    assert views.project_view(store, applied)["proof"]["state"] == "stale"


def test_a_patch_prepared_again_or_a_new_base_needs_the_checks_again(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests())
    tasks = store.tasks(finished.id)
    integration.save_changes(services, finished, tasks[1], [FileChange("test_calc.py", None, "other\n", "")])
    integration.prepare(services, finished, tasks, {"a": [], "b": ["a"]})
    held = checks.recheck(finished)
    assert held["state"] == "stale" and "changed after its checks" in held["why"] and held["rerun"]
    _, fresh = run_project(services, folder, Writer(), FakeTests())
    fresh.integration = {**fresh.integration, "base": {"kind": "git", "commit": "f" * 40},
                         "checks": {**fresh.integration["checks"], "base": "e" * 40}}
    assert "base changed" in checks.recheck(fresh)["why"]
    assert checks.recheck(type(fresh)(id="x", title="t", goal="g"))["state"] == "unknown"


def test_a_commit_holds_exactly_what_was_checked_or_says_what_differs(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests())
    actions.apply(services, store, finished)
    _git(folder, "init", "-q")
    _git(folder, "add", "calc.py")
    _git(folder, "commit", "-qm", "only the fix")                    # the pull request left the test out
    partial = checks.recheck_commit(store.load(finished.id), "HEAD")
    assert partial["state"] == "stale" and partial["changed"] == ["test_calc.py"] and partial["rerun"]
    _git(folder, "add", "test_calc.py")
    _git(folder, "commit", "-qm", "and its test")
    assert checks.recheck_commit(store.load(finished.id), "HEAD")["state"] == "current"
