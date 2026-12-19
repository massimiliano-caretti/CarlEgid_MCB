"""
PC-8 A1: the integrated patch of a project is checked on EXACTLY the combined change before it is offered as
verified. The tests run (a fake test runner reading the scratch tree: no model, no GPU) on the base plus the combined
patch in a scratch worktree; a failure the base has too is partial, a new one failed; a recorded reproduction is run
red on the base and green on the combination; a timeout or zero tests never verify; a patch prepared again into a
different one loses its checks (stale); a stop or an engine restart leaves it unverified; and an unverified patch is
applied only with the user's explicit word.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.projects import actions, checks, integration, runtime
from engine.agents.projects.handoff import RESULT_FENCE
from engine.agents.projects.roles import Execution
from engine.agents.projects.store import ProjectStore
from engine.coding.strategies.arena import arena_store
from engine.coding.workspace.worktrees import FileChange, text_hash


def block(evidence=None, artifacts=None):
    return "```" + RESULT_FENCE + "\n" + json.dumps(
        {"status": "done", "summary": "ok", "evidence": evidence or [{"kind": "command", "text": "edited"}],
         "artifacts": artifacts or []}) + "\n```"


@pytest.fixture()
def folder(tmp_path):
    path = tmp_path / "code"
    path.mkdir()
    (path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    return path


class Writer:
    """Task a fixes calc.py, task b adds a test that needs a's fix (it waits for a)."""

    def __init__(self, reproduce=False):
        self.reproduce = reproduce

    async def __call__(self, brief, run):
        if run.task.id == "a":
            before = "def add(a, b):\n    return a - b\n"
            return Execution(text=block(), changes=[FileChange(
                "calc.py", before, "def add(a, b):\n    return a + b\n", text_hash(before))])
        art = [json.dumps({"kind": "reproduction", "reproduced": True, "command": "pytest",
                           "first_result": "1 failed", "regression_test": "test_calc.py"})] if self.reproduce else []
        return Execution(text=block(artifacts=art), changes=[FileChange("test_calc.py", None, "add(1, 1) == 2\n", "")])


class FakeTests:
    """Reads the scratch tree like a test run would: test_calc passes only when calc.py adds; `broken` = a test the
    base already fails (pre-existing); `extra` = one the combination breaks."""

    def __init__(self, broken=False, extra=False, timed_out=False, nothing=False):
        self.broken, self.extra, self.timed_out, self.nothing = broken, extra, timed_out, nothing
        self.seen: list[tuple[str, str]] = []

    async def __call__(self, worktree, target):
        calc = (worktree.path / "calc.py").read_text()
        fixed = "a + b" in calc
        self.seen.append((target, "fixed" if fixed else "base"))
        if self.nothing:
            return None
        failing = []
        if (worktree.path / "test_calc.py").exists() and not fixed:
            failing.append("test_calc.py::test_add")
        if self.broken and not target:
            failing.append("test_old.py::test_legacy")
        if self.extra and fixed and not target:
            failing.append("test_other.py::test_side")
        suite = ["test_calc.py::test_add", "test_old.py::test_legacy", "test_other.py::test_side"]
        if not (worktree.path / "test_calc.py").exists():
            suite[0] = "test_more.py::test_more"
        passing = [name for name in (suite[:1] if target else suite) if name not in failing]
        return {"passed": len(passing), "failed": len(failing), "errors": 0, "failing_names": failing,
                "passed_names": passing, "timed_out": self.timed_out, "command": "pytest -q " + target}


def run_project(services, folder, writer, tests, plan=None):
    store = ProjectStore(services.database)
    project = actions.create(services, None, {"goal": "Fix add", "folder": str(folder), "plan": plan or [
        {"id": "a", "title": "Fix", "role": "implementer", "files": ["calc.py"]},
        {"id": "b", "title": "Test", "role": "tester", "files": ["test_calc.py"], "needs": ["a"]}]})

    async def verify(current, tasks):
        return await checks.verify(services, current, tasks, tests)

    async def go():
        return await runtime.coordinator_for(services, store, store.load(project.id), writer,
                                             known=lambda name: False, verify=verify).run()
    return store, asyncio.run(go())


def test_the_checks_run_on_exactly_the_combination_and_verify_it(services, folder):
    tests = FakeTests()
    store, finished = run_project(services, folder, Writer(), tests)
    found = finished.integration["checks"]
    assert found["state"] == checks.VERIFIED and found["patch"] == finished.integration["patch"]
    assert tests.seen == [("", "fixed")], "the checks did not run on the combined change"
    assert [row["what"] for row in found["runs"]] == [checks.COMBINED] and found["runs"][0]["passed"] == 3
    assert (folder / "calc.py").read_text().endswith("a - b\n") and not (folder / "test_calc.py").exists()
    attempt = arena_store(services).get(finished.integration["arena_id"]).attempt(integration.INTEGRATED)
    assert attempt.tests_ran and attempt.tests_passed == 3 and attempt.status == "done"   # the Arena record still reads
    assert any(d.kind == "checks" and "verified" in d.text for d in store.decisions(finished.id))
    written = actions.apply(services, store, finished)
    assert sorted(written) == ["calc.py", "test_calc.py"] and "a + b" in (folder / "calc.py").read_text()


def test_pre_existing_failures_are_partial_and_a_new_one_failed(services, folder):
    tests = FakeTests(broken=True)
    _, finished = run_project(services, folder, Writer(), tests)
    found = finished.integration["checks"]
    assert found["state"] == checks.PARTIAL and found["pre_existing"] == ["test_old.py::test_legacy"]
    assert [row["what"] for row in found["runs"]] == [checks.COMBINED, checks.BASE]
    assert tests.seen[-1] == ("", "base"), "the base run did not undo the patch"
    _, broken = run_project(services, folder, Writer(), FakeTests(extra=True))
    assert broken.integration["checks"]["state"] == checks.FAILED
    assert broken.integration["checks"]["new_failures"] == ["test_other.py::test_side"]


def test_a_recorded_reproduction_is_run_red_on_the_base_and_green_on_the_combination(services, folder):
    tests = FakeTests()
    _, finished = run_project(services, folder, Writer(reproduce=True), tests)
    found = finished.integration["checks"]
    assert found["reproduction"] == {"test": "test_calc.py", "task": "b"}
    assert tests.seen == [("", "fixed"), ("test_calc.py", "fixed"), ("test_calc.py", "base")]
    assert found["proven"] == {"how": "reproduction", "red": True, "green": True,
                               "fates": {"fixed": ["test_calc.py::test_add"]}}
    assert found["state"] == checks.VERIFIED


@pytest.mark.parametrize("tests,why", [(FakeTests(timed_out=True), "timed out"), (FakeTests(nothing=True),
                                                                                    "no tests recognised")])
def test_a_timeout_or_no_tests_never_verify(services, folder, tests, why):
    store, finished = run_project(services, folder, Writer(), tests)
    assert finished.integration["checks"]["state"] == checks.UNVERIFIED and why in finished.integration["checks"]["why"]
    with pytest.raises(actions.ProjectError, match="not verified"):
        actions.apply(services, store, finished)
    assert (folder / "calc.py").read_text().endswith("a - b\n")
    assert actions.apply(services, store, finished, unverified=True)
    assert "UNVERIFIED" in store.decisions(finished.id)[-1].text


def test_verdicts_from_the_runs_alone():
    ok = {"passed": 2, "failed": 0, "errors": 0}
    assert checks.verdict(ok, None)[0] == checks.VERIFIED
    assert checks.verdict({"passed": 0, "failed": 0, "errors": 0}, None)[:2] == (checks.UNVERIFIED, "no test ran")
    assert checks.verdict({**ok, "passed": 0, "uncounted": True}, None)[0] == checks.UNVERIFIED
    bad = {"passed": 1, "failed": 1, "errors": 0, "failing_names": ["t::x"]}
    assert checks.verdict(bad, None)[0] == checks.FAILED                       # the base not run: never partial
    assert checks.verdict(bad, {**bad, "failing_names": None})[0] == checks.FAILED    # names unknown
    assert checks.verdict(bad, bad)[0] == checks.PARTIAL
    assert checks.verdict(bad, {**bad, "timed_out": True})[0] == checks.FAILED


def test_a_different_patch_loses_its_checks_and_a_stop_or_restart_leaves_it_unverified(services, folder):
    store, finished = run_project(services, folder, Writer(), FakeTests())
    tasks = store.tasks(finished.id)
    again = integration.prepare(services, finished, tasks, {"a": [], "b": ["a"]})
    assert again["checks"]["state"] == checks.VERIFIED, "the same patch lost its checks"
    integration.save_changes(services, finished, tasks[1], [FileChange("test_calc.py", None, "other\n", "")])
    stale = integration.prepare(services, finished, tasks, {"a": [], "b": ["a"]})
    assert stale["checks"]["state"] == checks.UNVERIFIED and stale["checks"]["stale"] is True
    assert stale["checks"]["runs"], "the earlier runs (what to run again) were dropped"

    async def hang(current, tasks):
        await asyncio.sleep(60)

    async def stopped():
        job = asyncio.ensure_future(checks.run_and_log(store, finished, tasks, hang))
        await asyncio.sleep(0.05)
        assert checks.state_of(store.load(finished.id)) == checks.RUNNING
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
    asyncio.run(stopped())
    assert "stopped" in store.load(finished.id).integration["checks"]["why"]
    left = store.load(finished.id)
    checks.set_state(left, checks.RUNNING, "running")
    store.save_project(left)
    assert runtime.reconcile(store, store.load(finished.id)).integration["checks"]["why"] == \
        runtime.CHECKS_INTERRUPTED


def test_checks_off_keep_the_patch_unverified(services, folder):
    from engine.agents.projects.workers import AgentWorkers

    store, finished = run_project(services, folder, Writer(), FakeTests())
    services.settings.agent.project_patch_checks = False
    workers = AgentWorkers.__new__(AgentWorkers)
    workers.services = services
    found = asyncio.run(workers.verify_patch(finished, store.tasks(finished.id)))
    assert found["state"] == checks.UNVERIFIED and "project_patch_checks" in found["why"]
