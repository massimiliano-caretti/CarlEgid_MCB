"""
PC-8 A3: a project's outcome is what its recorded evidence supports, never more. A measured red -> green is
"reproduced and fixed"; passing checks without a reproduction a "plausible fix"; failures the base has too
"pre-existing test failures"; a timeout, zero tests, checks off or a reviewer's approval alone "checks missing"; a
project whose tasks did not all finish "partial". The outcome is in the decisions log, the project's JSON and the
text of `carlegid project show` / ACP's /board.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from engine.agents.projects import checks, outcome, views
from engine.agents.projects.model import Project, Task
from tests.unit.agents.projects.test_patch_checks import FakeTests, Writer, folder, run_project  # noqa: F401

ROOT = Path(__file__).resolve().parents[4]


def test_a_measured_reproduction_is_reproduced_and_fixed(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(reproduce=True), FakeTests())
    found = outcome.of(finished, store.tasks(finished.id))
    assert found["level"] == outcome.REPRODUCED_FIXED and "failed on the base and passes" in found["why"]
    assert any(d.kind == "outcome" and d.text == "outcome: reproduced and fixed" for d in store.decisions(finished.id))
    assert views.summary_view(store, finished)["outcome"]["level"] == outcome.REPRODUCED_FIXED


def test_passing_checks_without_a_reproduction_are_only_a_plausible_fix(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests())
    found = outcome.of(finished, store.tasks(finished.id))
    assert found["level"] == outcome.PLAUSIBLE_FIX and "nothing reproduced the problem" in found["why"]
    assert found["evidence"] == ["combined change: 3 passed, 0 failing"]


def test_pre_existing_failures_and_a_new_failure(services, folder):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests(broken=True))
    assert outcome.of(finished, store.tasks(finished.id))["level"] == outcome.PRE_EXISTING
    store, broken = run_project(services, folder, Writer(), FakeTests(extra=True))
    assert outcome.of(broken, store.tasks(broken.id))["level"] == outcome.FAILED


@pytest.mark.parametrize("tests", [FakeTests(timed_out=True), FakeTests(nothing=True)])
def test_a_timeout_or_zero_tests_are_never_resolved(services, folder, tests):  # noqa: F811
    store, finished = run_project(services, folder, Writer(), tests)
    found = outcome.of(finished, store.tasks(finished.id))
    assert found["level"] == outcome.CHECKS_MISSING


def _project(state: str, statuses: dict[str, str], roles: dict[str, str] | None = None, **extra) -> tuple:
    project = Project(id="p", title="t", goal="g")
    project.integration = {"status": "ready", "checks": {"state": state, "why": "w", **extra}}
    tasks = []
    for seq, (name, status) in enumerate(statuses.items()):
        task = Task(project_id="p", id=name, seq=seq, title=name, role=(roles or {}).get(name, "implementer"))
        task.status = status
        noted = [{"kind": "note", "text": "read the diff"}]          # "done" only with evidence (handoff.py)
        task.result = {"status": "done", "summary": "looks right", "evidence": noted} if status == "done" else {}
        tasks.append(task)
    return project, tasks


def test_a_reviewers_approval_alone_proves_nothing():
    project, tasks = _project(checks.UNVERIFIED, {"a": "done", "r": "done"}, {"r": "reviewer"})
    found = outcome.of(project, tasks)
    assert found["level"] == outcome.CHECKS_MISSING
    assert "a reviewer approved the change (an opinion, not a measurement)" in found["evidence"]


def test_unfinished_tasks_make_it_partial_and_a_failure_stays_failed():
    project, tasks = _project(checks.VERIFIED, {"a": "done", "b": "blocked"}, proven={"red": True, "green": True})
    found = outcome.of(project, tasks)
    assert found["level"] == outcome.PARTIAL and found["why"].startswith("1 of 2 task(s) done (b blocked)")
    project, tasks = _project(checks.FAILED, {"a": "done", "b": "failed"})
    assert outcome.of(project, tasks)["level"] == outcome.FAILED
    project, tasks = _project(checks.VERIFIED, {"a": "done"}, stale=True)
    assert outcome.of(project, tasks)["level"] == outcome.CHECKS_MISSING


def test_nothing_to_judge_without_a_patch_and_a_conflict_failed():
    project, tasks = _project(checks.VERIFIED, {"a": "running"})
    project.integration = {"status": "none"}
    assert outcome.of(project, tasks)["level"] == ""
    project.integration = {"status": "conflict"}
    assert outcome.of(project, tasks)["level"] == outcome.FAILED


def test_the_terminal_and_acp_show_the_outcome():
    sys.path.insert(0, str(ROOT / "integrations" / "cli"))
    from carlegid_cli import project as cli

    shown = cli.render({"id": "3f2a9c00", "title": "x", "status": "done", "budget": {}, "tasks": [],
                        "outcome": {"level": "plausible_fix", "label": "plausible fix", "why": "3 passed; nothing "
                                    "reproduced the problem first", "evidence": ["combined change: 3 passed"]}})
    assert "  outcome: PLAUSIBLE FIX — 3 passed; nothing reproduced the problem first" in shown.splitlines()
    assert "    combined change: 3 passed" in shown.splitlines()
