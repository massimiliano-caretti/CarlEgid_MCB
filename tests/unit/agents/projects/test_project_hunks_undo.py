"""
PC-8.13: a project's integrated patch applied hunk by hunk with the review's own hunk ids, and undone from its
restore point. Part of the patch is not what the checks ran on: only with the user's explicit "unverified", and its
proof then says which files differ and which checks to run again. Undo puts the folder back and the patch is ready
again (another choice of hunks can be applied). The "delivery" of the view is the one shape every client reads.
"""

from __future__ import annotations

import pytest

from engine.agents.projects import actions, integration, views
from engine.integrations.editor_review.hunks import compute_hunks, keep_hunks
from tests.unit.agents.projects.test_patch_checks import FakeTests, Writer, folder, run_project  # noqa: F401


def test_keep_hunks_applies_only_the_chosen_ones():
    before, after = "a\nb\nc\nd\n", "A\nb\nc\nD\nE\n"
    first, second = compute_hunks(before, after)
    assert keep_hunks(before, after, {first["id"]}) == "A\nb\nc\nd\n"
    assert keep_hunks(before, after, {second["id"]}) == "a\nb\nc\nD\nE\n"
    assert keep_hunks(before, after, {first["id"], second["id"]}) == after
    assert keep_hunks(before, after, set()) == before
    new = compute_hunks(None, "x\n")[0]["id"]
    assert keep_hunks(None, "x\n", {new}) == "x\n" and keep_hunks(None, "x\n", set()) is None
    gone = compute_hunks("x\n", None)[0]["id"]
    assert keep_hunks("x\n", None, {gone}) is None and keep_hunks("x\n", None, set()) == "x\n"


def _ids(services, project, path):
    return [hunk["id"] for row in integration.hunks(services, project) if row["path"] == path for hunk in row["hunks"]]


def test_part_of_the_patch_only_unverified_then_stale_with_the_checks_to_run_again(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests())
    files = {row["path"]: row for row in integration.hunks(services, finished)}
    assert set(files) == {"calc.py", "test_calc.py"} and all(row["hunks"] for row in files.values())
    chosen = {"calc.py": _ids(services, finished, "calc.py")}
    with pytest.raises(actions.ProjectError, match="unverified"):
        actions.apply(services, store, finished, hunk_ids=chosen)
    assert (folder / "calc.py").read_text().endswith("a - b\n"), "refused, yet something was written"
    with pytest.raises(actions.ProjectError, match="no hunk"):
        actions.apply(services, store, finished, unverified=True, hunk_ids={"calc.py": ["deadbeef"]})
    written = actions.apply(services, store, finished, unverified=True, hunk_ids=chosen)
    assert written == ["calc.py"] and (folder / "calc.py").read_text().endswith("a + b\n")
    assert not (folder / "test_calc.py").exists()
    applied = store.load(finished.id)
    assert applied.integration["partial"] == {"hunks": 1, "of": 2, "files": ["calc.py"]}
    assert applied.integration["applied_unverified"] is True
    view = views.project_view(store, applied)
    delivery = view["delivery"]
    assert delivery["kind"] == "project" and delivery["status"] == "applied" and delivery["state"] == "stale"
    assert delivery["changed"] == ["test_calc.py"] and delivery["rerun"] and delivery["partial"]["hunks"] == 1
    assert delivery["undo"]["checkpoint"] == applied.integration["checkpoint"]
    assert "1 of 2 hunks, UNVERIFIED (part of the patch)" in view["decisions"][-1]["text"]


def test_undo_restores_the_folder_and_the_patch_is_ready_again(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests())
    with pytest.raises(actions.ProjectError, match="no applied patch"):
        actions.undo(services, store, finished)
    actions.apply(services, store, finished)
    assert (folder / "test_calc.py").exists()
    restored = actions.undo(services, store, store.load(finished.id))
    assert len(restored) == 2 and not (folder / "test_calc.py").exists()
    assert (folder / "calc.py").read_text().endswith("a - b\n")
    again = store.load(finished.id)
    assert again.integration["status"] == "ready" and "checkpoint" not in again.integration
    delivery = views.project_view(store, again)["delivery"]
    assert delivery["status"] == "ready" and delivery["hunks"] and delivery["undo"]["checkpoint"] is None
    assert delivery["state"] == "current", "the patch, undone, is the one its checks ran on"
    written = actions.apply(services, store, again, hunk_ids={path: _ids(services, again, path)
                                                              for path in ("calc.py", "test_calc.py")})
    assert sorted(written) == ["calc.py", "test_calc.py"], "every hunk chosen is the whole (verified) patch"
    assert store.load(finished.id).integration["partial"] == {}
