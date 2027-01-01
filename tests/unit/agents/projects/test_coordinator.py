"""
PC-7.1 / PC-7.4: the coordinator of a project run by several agents, with fake roles (no model, no GPU):
dependencies, one generation at a time with the tests overlapped, the blocked branch held back while the others go
on, the planner's replan of that branch only, the resume after a stop or a crash (done tasks never again, a task with
side effects never repeated blindly), the shared budget and the stop of one worker.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.projects import plan, runtime
from engine.agents.projects.concurrency import Gate
from engine.agents.projects.coordinator import Coordinator
from engine.agents.projects.handoff import RESULT_FENCE, Budget, Evidence
from engine.agents.projects.model import (BLOCKED, BUDGET_NOTE, DONE, P_BLOCKED, P_DONE, P_RUNNING, P_STOPPED, RUNNING,
                                          STOPPED, WAITING, Permissions, Project)
from engine.agents.projects.roles import Execution
from engine.agents.projects.store import ProjectStore
from engine.storage.database import Database


def block(status="done", summary="ok", evidence=("3 passed",), blockers=()):
    data = {"status": status, "summary": summary, "blockers": list(blockers),
            "evidence": [{"kind": "test", "text": text} for text in evidence]}
    return f"answer\n```{RESULT_FENCE}\n{json.dumps(data)}\n```"


class Roles:
    """A fake Executor: each task's answers in order; the model part holds the gate, the tests part does not."""

    def __init__(self, answers=None, model_s=0.0, tests_s=0.0):
        self.answers = {key: list(value) for key, value in (answers or {}).items()}
        self.model_s, self.tests_s = model_s, tests_s
        self.calls: list[str] = []
        self.briefs: dict[str, object] = {}
        self.overlap = 0
        self.testing = 0

    async def __call__(self, brief, run):
        self.calls.append(run.task.id)
        self.briefs[run.task.id] = brief
        async with run.gate.generation():
            if self.testing:
                self.overlap += 1                  # a generation while another task runs its tests
            await asyncio.sleep(self.model_s)
        self.testing += 1
        try:
            await asyncio.sleep(self.tests_s)
        finally:
            self.testing -= 1
        queue = self.answers.get(run.task.id) or []
        text = queue.pop(0) if queue else block()
        if isinstance(text, Execution):
            return text
        return Execution(text=text, seconds=0.5, tokens=100, run_id=f"r-{run.task.id}")


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "main.sqlite3")
    yield ProjectStore(database)
    database.close()


def make(store, tasks, **fields):
    project = Project(id="", title="P", goal="Improve the parser", **fields)
    return store.create(project, plan.parse_plan(tasks))


def run(store, project, roles, **options):
    async def go():
        return await Coordinator(store, project.id, roles, **options).run()
    return asyncio.run(go())


def status(store, project):
    return {task.id: task.status for task in store.tasks(project.id)}


def test_tasks_run_in_dependency_order_with_the_earlier_summaries_in_the_brief(store):
    project = make(store, [{"id": "a", "title": "Explore", "role": "planner"},
                           {"id": "b", "title": "Implement", "role": "implementer", "needs": ["a"],
                            "files": ["src/"]},
                           {"id": "c", "title": "Test", "role": "tester", "needs": ["b"]}])
    roles = Roles({"a": [block(summary="the parser is in src/parse.py")]})
    finished = run(store, project, roles)
    assert finished.status == P_DONE and roles.calls == ["a", "b", "c"]
    assert status(store, project) == {"a": DONE, "b": DONE, "c": DONE}
    brief = roles.briefs["c"]
    assert "the parser is in src/parse.py" in brief.context and "b (implementer, done)" in brief.context
    assert roles.briefs["b"].files == ["src/"] and "handoff-result" in brief.render()
    task = store.task(project.id, "c")
    assert task.brief["task_id"] == "c" and task.result["status"] == "done" and task.assignee.endswith("c-1")
    assert finished.spent.tokens == 300 and finished.spent.attempts == 3


def test_one_generation_at_a_time_while_another_task_runs_its_tests(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "implementer"},
                           {"id": "c", "title": "C", "role": "implementer"}])
    roles = Roles(model_s=0.02, tests_s=0.05)
    gate = Gate()

    async def room():
        return 3
    finished = run(store, project, roles, gate=gate, room=room)
    assert finished.status == P_DONE
    assert gate.most == 1, "two model generations at once"
    assert roles.overlap >= 1, "the tests of one task never overlapped another's generation"


def test_a_blocked_task_holds_back_only_its_branch(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "tester", "needs": ["a"]},
                           {"id": "x", "title": "X", "role": "implementer"},
                           {"id": "y", "title": "Y", "role": "tester", "needs": ["x"]}])
    roles = Roles({"a": [block("blocked", "the schema is unknown", (), ["which schema?"])]})
    finished = run(store, project, roles, auto_replan=False)
    assert status(store, project) == {"a": BLOCKED, "b": WAITING, "x": DONE, "y": DONE}
    assert finished.status == P_BLOCKED
    assert store.task(project.id, "a").note == "which schema?"
    assert [d.kind for d in store.decisions(project.id)] == ["blocked"]


def test_no_result_block_is_blocked_never_done(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"}])
    finished = run(store, project, Roles({"a": ["All done, trust me"]}))
    assert status(store, project) == {"a": BLOCKED} and finished.status == P_BLOCKED


def test_the_planner_replans_only_the_blocked_branch(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "tester", "needs": ["a"]},
                           {"id": "x", "title": "X", "role": "implementer"}])
    new_plan = [{"id": "a2", "title": "A, smaller", "role": "implementer"},
                {"id": "a3", "title": "A, the rest", "role": "implementer", "needs": ["a2"]},
                {"id": "b2", "title": "B again", "role": "tester", "needs": ["a3"]}]
    roles = Roles({"a": [block("blocked", "too big", (), ["split it"])],
                   "a-replan": [f"```{plan.PLAN_FENCE}\n{json.dumps(new_plan)}\n```"]})
    finished = run(store, project, roles)
    tasks = {task.id: task for task in store.tasks(project.id)}
    assert set(tasks) == {"x", "a2", "a3", "b2"} and finished.status == P_DONE
    assert tasks["a2"].depends == [] and tasks["b2"].depends == ["a3"] and tasks["a2"].replans == 1
    assert roles.calls.count("x") == 1, "the other branch was run again"
    replans = [d for d in store.decisions(project.id) if d.kind == "replan"]
    assert replans and replans[0].who == "planner" and "split it" in replans[0].why


def test_a_planner_task_nobody_waits_for_adds_its_plan(store):
    project = make(store, [{"id": "plan", "title": "Split", "role": "planner"}])
    tasks = [{"id": "t1", "title": "Write", "role": "implementer"}, {"id": "t2", "title": "Test", "role": "tester",
                                                                     "needs": ["t1"]}]
    roles = Roles({"plan": [f"```{plan.PLAN_FENCE}\n{json.dumps(tasks)}\n```\n" + block()]})
    finished = run(store, project, roles)
    assert roles.calls == ["plan", "t1", "t2"] and finished.status == P_DONE
    assert store.task(project.id, "t1").depends == ["plan"]


def test_resume_after_a_crash_never_redoes_a_done_task_nor_repeats_a_side_effect(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "implementer", "needs": ["a"]},
                           {"id": "d", "title": "Deploy", "role": "implementer", "side_effects": True}])
    tasks = {task.id: task for task in store.tasks(project.id)}
    tasks["a"].status = DONE
    tasks["b"].status = RUNNING
    tasks["d"].status = RUNNING
    for task in tasks.values():
        store.save_task(task)
    project.status = P_RUNNING
    store.save_project(project)
    found = runtime.reconcile(store, store.load(project.id))           # the engine restarted meanwhile
    assert found.status == P_STOPPED and status(store, project) == {"a": DONE, "b": STOPPED, "d": BLOCKED}
    roles = Roles()
    run(store, project, roles)
    assert roles.calls == ["b"], "a done task ran again, or a side effect was repeated blindly"
    assert status(store, project)["d"] == BLOCKED
    assert any(d.kind == "interrupted" for d in store.decisions(project.id))


def test_the_task_share_of_the_budget_stops_it_cleanly(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer", "budget": {"attempts": 3, "tokens": 150}},
                           {"id": "b", "title": "B", "role": "implementer", "needs": ["a"]}])
    failing = Execution(text=block("failed", "no luck", ()), tokens=100)
    run(store, project, Roles({"a": [failing, failing, failing]}))
    task = store.task(project.id, "a")
    assert task.status == STOPPED and task.note.startswith(BUDGET_NOTE) and task.spent.attempts == 2
    assert status(store, project)["b"] == WAITING


def test_the_project_budget_spent_starts_nothing_more(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "implementer", "needs": ["a"]}],
                   budget=Budget(tokens=100, attempts=0))
    roles = Roles()
    finished = run(store, project, roles)
    assert roles.calls == ["a"] and finished.status == P_STOPPED and finished.note.startswith(BUDGET_NOTE)
    assert "tokens" in finished.note


def test_the_user_stops_one_worker_and_the_others_go_on(store):
    project = make(store, [{"id": "slow", "title": "Slow", "role": "implementer"},
                           {"id": "quick", "title": "Quick", "role": "implementer"}])

    class Slow(Roles):
        async def __call__(self, brief, run):
            if run.task.id == "slow":
                await asyncio.sleep(30)
            return await super().__call__(brief, run)

    async def go():
        async def room():
            return 2
        coordinator = Coordinator(store, project.id, Slow(), room=room)
        job = asyncio.create_task(coordinator.run())
        while "slow" not in coordinator.flights:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert coordinator.stop_task("slow")
        return await job
    finished = asyncio.run(go())
    assert status(store, project) == {"slow": STOPPED, "quick": DONE} and finished.status == P_BLOCKED


def test_engine_evidence_counts_and_a_failed_run_is_retried_within_its_attempts(store):
    project = make(store, [{"id": "a", "title": "A", "role": "tester", "budget": {"attempts": 2}}])
    measured = Execution(text=block("done", "tests written", ()), evidence=[Evidence("test", "5 passed")])
    roles = Roles({"a": [Execution(ok=False, error="model stopped"), measured]})
    run(store, project, roles)
    task = store.task(project.id, "a")
    assert task.status == DONE and task.spent.attempts == 2
    assert task.result["evidence"] == [{"kind": "test", "text": "5 passed"}]


def test_a_read_only_project_refuses_writing_roles():
    with pytest.raises(plan.PlanError):
        plan.parse_plan([{"title": "Fix", "role": "implementer"}], mode=Permissions(mode="read_only").mode)
