"""
PC-7 gaps, the life of a project's data: an account's deletion stops and removes its projects (their running tasks
first, then the tasks, decisions and saved patch), a project's integrated patch outlives the Arena's two-week clean-up
and goes with its project, same-file tasks are put in order before they run (logged), and "Rebase and retry" runs
only the later of two clashing tasks again, on top of the earlier one's changes. Fake roles: no model, no GPU.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest

from engine.agents.projects import actions, integration, ordering, plan, runtime
from engine.agents.projects.coordinator import Coordinator
from engine.agents.projects.handoff import RESULT_FENCE
from engine.agents.projects.model import DONE, READY, RUNNING, WAITING
from engine.agents.projects.roles import Execution
from engine.agents.projects.store import ProjectStore
from engine.coding.strategies.arena import arena_store
from engine.coding.workspace.worktrees import FileChange

DONE_BLOCK = "```" + RESULT_FENCE + "\n" + json.dumps(
    {"status": "done", "summary": "ok", "evidence": [{"kind": "command", "text": "edited"}]}) + "\n```"


@pytest.fixture()
def folder(tmp_path):
    path = tmp_path / "code"
    path.mkdir()
    (path / "a.py").write_text("a = 0\n")
    return path


def rows(services, table, project_id):
    column = "id" if table == "agent_projects" else "project_id"
    return services.database.query(f"SELECT * FROM {table} WHERE {column} = ?", (project_id,))


def with_patch(services, project, task_id="w"):
    """A saved patch for the project (its Arena record), as a finished writing task leaves it."""
    store = ProjectStore(services.database)
    task = store.task(project.id, task_id)
    integration.save_changes(services, project, task, [FileChange("a.py", "a = 0\n", "a = 1\n", "")])
    store.save_project(project)
    return project.integration["arena_id"]


class Hanging:
    """A worker that never ends by itself: the account's deletion must stop it."""

    def __init__(self):
        self.started, self.cancelled = asyncio.Event(), False

    async def __call__(self, brief, run):
        self.started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return Execution(text=DONE_BLOCK)


def test_deleting_an_account_stops_and_removes_its_projects(services, folder):
    from engine.security.auth.account_cleanup import delete_account_and_data

    store = ProjectStore(services.database)
    plan_ = [{"id": "w", "title": "Write", "role": "implementer", "files": ["a.py"]}]
    mine = actions.create(services, "u1", {"goal": "Mine", "folder": str(folder), "plan": plan_})
    theirs = actions.create(services, "u2", {"goal": "Theirs", "folder": str(folder), "plan": plan_})
    arena_ids = [with_patch(services, mine), with_patch(services, theirs)]
    worker = Hanging()

    async def nothing(*args, **kwargs):
        return None

    async def go():
        await runtime.start(services, None, store, mine, executor=worker, known=lambda name: False)
        await asyncio.wait_for(worker.started.wait(), 5)
        assert store.task(mine.id, "w").status == RUNNING
        await delete_account_and_data(services, SimpleNamespace(stop_and_wait=nothing), "u1")
        return runtime.is_running(mine.id)

    assert asyncio.run(go()) is False and worker.cancelled, "the account's running task was not stopped"
    for table in ("agent_projects", "agent_project_tasks", "agent_project_decisions"):
        assert rows(services, table, mine.id) == [], table
        assert rows(services, table, theirs.id), f"another account's {table} went too"
    records = arena_store(services)
    assert records.get(arena_ids[0]) is None and records.get(arena_ids[1]) is not None
    assert store.ids_of("u1") == [] and store.ids_of("u2") == [theirs.id]


def test_a_projects_patch_lives_as_long_as_the_project(services, folder):
    store = ProjectStore(services.database)
    project = actions.create(services, None, {"goal": "Keep it", "folder": str(folder), "plan": [
        {"id": "w", "title": "Write", "role": "implementer", "files": ["a.py"]}]})
    kept = with_patch(services, project)
    records = arena_store(services)
    other = records.create("c-other", folder, "an ordinary arena")
    old = time.time() - 30 * 24 * 3600
    for arena_id in (kept, other.id):
        os.utime(records._file(arena_id), (old, old))
    assert integration.kept_records(services.database) == {kept}
    assert records.remove_old(keep=integration.kept_records(services.database)) == 1
    assert records.get(kept) is not None and records.get(other.id) is None, "Arena's retention changed"
    records.delete_conversation(project.conversation_id, keep=integration.kept_records(services.database))
    assert records.get(kept) is not None, "deleting the project's chat took its patch"
    actions.delete(services, store, project)
    assert records.get(kept) is None and store.load(project.id) is None


def test_same_file_tasks_are_ordered_in_plan_order_and_logged(services):
    tasks = plan.parse_plan([
        {"id": "api", "title": "API", "role": "implementer", "files": ["src/api/"]},
        {"id": "route", "title": "Route", "role": "implementer", "files": ["src/api/routes.py"]},
        {"id": "docs", "title": "Docs", "role": "implementer", "files": ["docs/"]},
        {"id": "look", "title": "Look", "role": "reviewer", "files": ["src/api/"]},
        {"id": "more", "title": "More", "role": "implementer", "files": ["src/api/x.py"], "needs": ["api"]}])
    ordered = ordering.order_overlaps(tasks)
    by_id = {task.id: task for task in tasks}
    assert ordered == [("route", "api", ["src/api/routes.py"])]       # "more" already waits for api
    assert by_id["route"].depends == ["api"] and by_id["docs"].depends == []
    assert by_id["look"].depends == [], "a read-only role got a dependency"
    assert ordering.order_overlaps(tasks) == [], "ordering twice added edges again"
    project = actions.create(services, None, {"goal": "Two on one file", "plan": [
        {"id": "a", "title": "A", "role": "implementer", "files": ["src/x.py"]},
        {"id": "b", "title": "B", "role": "implementer", "files": ["src/"]}]})
    store = ProjectStore(services.database)
    assert store.task(project.id, "b").depends == ["a"]
    decision = store.decisions(project.id)[-1]
    assert decision.kind == "order" and decision.who == "coordinator" and decision.task_id == "b"
    assert "src/x.py" in decision.why and "plan order" in decision.why


def test_a_started_task_is_never_given_a_dependency():
    tasks = plan.parse_plan([{"id": "a", "title": "A", "role": "implementer", "files": ["x.py"]},
                             {"id": "b", "title": "B", "role": "implementer", "files": ["x.py"]}])
    tasks[1].status = DONE
    assert ordering.order_overlaps(tasks) == [] and tasks[1].depends == []
    tasks[1].status = READY
    assert [later for later, _, _ in ordering.order_overlaps(tasks)] == ["b"]


class Writer:
    """Each task writes a.py: b's content depends on what its tree holds (a's change when it waits for a)."""

    def __init__(self):
        self.calls: list[str] = []

    async def __call__(self, brief, run):
        self.calls.append(run.task.id)
        seen = {task.id for task in run.earlier}
        before = "a = 1\n" if "a" in seen else "a = 0\n"
        after = {"a": "a = 1\n", "b": before + "b = 2\n"}[run.task.id]
        return Execution(text=DONE_BLOCK, changes=[FileChange("a.py", before, after, "")])


def test_rebase_and_retry_runs_only_the_later_task_on_top_of_the_earlier(services, folder):
    store = ProjectStore(services.database)
    # undeclared files: nothing orders them at plan time, so they clash in the patch
    project = actions.create(services, None, {"goal": "Clash", "folder": str(folder), "plan": [
        {"id": "a", "title": "A", "role": "implementer"}, {"id": "b", "title": "B", "role": "implementer"}]})
    writer = Writer()

    def run():
        async def go():
            return await runtime.coordinator_for(services, store, store.load(project.id), writer,
                                                 known=lambda name: False).run()
        return asyncio.run(go())

    first = run()
    assert first.integration["status"] == "conflict"
    assert first.integration["clashes"] == [{"path": "a.py", "earlier": "a", "later": "b"}]
    with pytest.raises(actions.ProjectError):
        actions.rebase(services, store, first, "a")              # the earlier task has nothing to rebase
    task = actions.rebase(services, store, first, "b", note="keep a's line")
    assert task.status == WAITING and task.depends == ["a"] and "Rebased on a" in task.goal
    assert integration.task_changes(services, first, task) == [], "its old changes were kept"
    assert store.decisions(project.id)[-1].kind == "rebase"
    writer.calls.clear()
    second = run()
    assert writer.calls == ["b"], "a task other than the rebased one ran again"
    assert second.integration["status"] == "ready" and second.integration["clashes"] == []
    diff = integration.diff(services, second)
    assert "+a = 1" in diff and "+b = 2" in diff


def test_the_combined_order_follows_a_dependency_on_a_later_task(services, folder):
    project = actions.create(services, None, {"goal": "Reverse", "folder": str(folder), "plan": [
        {"id": "late", "title": "Late", "role": "implementer", "needs": ["early"]},
        {"id": "early", "title": "Early", "role": "implementer"}]})
    store = ProjectStore(services.database)
    tasks = store.tasks(project.id)
    integration.save_changes(services, project, tasks[1], [FileChange("a.py", "a = 0\n", "a = 1\n", "")])
    integration.save_changes(services, project, tasks[0], [FileChange("a.py", "a = 1\n", "a = 2\n", "")])
    for task in tasks:
        task.status = DONE
    state = integration.prepare(services, project, tasks, {"late": ["early"], "early": []})
    assert state["status"] == "ready" and state["clashes"] == []
    assert "+a = 2" in integration.diff(services, project), "the later task's content did not win"


def test_the_coordinator_orders_a_planners_plan(services):
    store = ProjectStore(services.database)
    project = actions.create(services, None, {"goal": "Split it"})
    planner_plan = [{"id": "x", "title": "X", "role": "implementer", "files": ["src/m.py"]},
                    {"id": "y", "title": "Y", "role": "implementer", "files": ["src/m.py"]}]
    text = f"```{plan.PLAN_FENCE}\n{json.dumps(planner_plan)}\n```\n" + DONE_BLOCK

    async def roles(brief, run):
        return Execution(text=text if run.task.id == "plan" else DONE_BLOCK)

    asyncio.run(Coordinator(store, project.id, roles).run())
    assert store.task(project.id, "y").depends == ["plan", "x"]
    assert any(d.kind == "order" and d.task_id == "y" and "src/m.py" in d.why for d in store.decisions(project.id))
