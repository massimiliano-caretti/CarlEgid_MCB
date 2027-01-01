"""
PC-7 gaps, what a task uses: the seconds budget counts only WORKING time (the time spent waiting for the generation
gate, a slot or the model is kept apart and shown on the board and in `carlegid project show`), and the tokens are
what the attempt's agents registry counted for every model call of the task's sub-agents, also for a role that
reports none and for an attempt that is stopped or runs out of time. Fakes only: no model, no GPU.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from engine.agents.projects import plan, usage, views
from engine.agents.projects.concurrency import Gate
from engine.agents.projects.coordinator import Coordinator
from engine.agents.projects.handoff import RESULT_FENCE
from engine.agents.projects.model import BUDGET_NOTE, DONE, STOPPED, Project
from engine.agents.projects.roles import Execution
from engine.agents.projects.store import ProjectStore
from engine.agents.runs import agent_runs
from engine.storage.database import Database

DONE_BLOCK = "```" + RESULT_FENCE + "\n" + json.dumps(
    {"status": "done", "summary": "ok", "evidence": [{"kind": "test", "text": "1 passed"}]}) + "\n```"


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "main.sqlite3")
    yield ProjectStore(database)
    database.close()


def make(store, tasks, **fields):
    return store.create(Project(id="", title="P", goal="g", **fields), plan.parse_plan(tasks))


def test_the_clock_counts_waiting_apart_from_work():
    now = [100.0]
    clock = usage.Clock(lambda: now[0])
    now[0] += 2
    with clock.wait():
        now[0] += 5
        assert clock.waited() == 5 and clock.working() == 2          # a wait going on is already waiting
        with clock.wait():                                            # nested: counted once
            now[0] += 1
    now[0] += 3
    assert clock.waited() == 6 and clock.working() == 5


class Model:
    """Each task: model_s holding the gate (one generation at a time), then tests_s of work outside it."""

    def __init__(self, model_s=0.0, tests_s=0.0):
        self.model_s, self.tests_s = model_s, tests_s

    async def __call__(self, brief, run):
        async with run.gate.generation():
            await asyncio.sleep(self.model_s)
        await asyncio.sleep(self.tests_s)
        return Execution(text=DONE_BLOCK)


def run(store, project, roles, **options):
    async def go():
        return await Coordinator(store, project.id, roles, **options).run()
    return asyncio.run(go())


def test_waiting_for_the_gate_is_not_charged_to_the_seconds_budget(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer", "budget": {"seconds": 1}},
                           {"id": "b", "title": "B", "role": "implementer", "budget": {"seconds": 1}}])

    async def room():
        return 2

    finished = run(store, project, Model(model_s=0.6), gate=Gate(1), room=room)
    tasks = {task.id: task for task in store.tasks(project.id)}
    assert {task.status for task in tasks.values()} == {DONE}, [task.note for task in tasks.values()]
    waited = max(tasks.values(), key=lambda task: task.spent.waiting)
    assert waited.spent.waiting >= 0.4, "the second task's wait for the gate was not measured"
    assert all(task.spent.seconds < 1 for task in tasks.values()), "a wait was charged as work"
    assert finished.spent.waiting == pytest.approx(sum(t.spent.waiting for t in tasks.values()), abs=0.11)
    view = views.summary_view(store, finished)
    assert view["waiting_s"] == finished.spent.waiting and view["budget"]["seconds"]["used"] < 2
    assert views.task_view(waited)["spent"]["waiting"] == waited.spent.waiting


def test_working_time_over_the_share_still_stops_the_task(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer", "budget": {"seconds": 1}}])
    run(store, project, Model(tests_s=3))
    task = store.task(project.id, "a")
    assert task.status == STOPPED and task.note.startswith(BUDGET_NOTE)
    assert 0.9 <= task.spent.seconds < 2 and task.spent.attempts == 1, "a stopped attempt was not charged"


class SubAgents:
    """A role that reports no tokens: its sub-agent's model calls are in the agents registry the attempt has."""

    def __init__(self, tokens=0, hang=False):
        self.reported, self.hang = tokens, hang

    async def __call__(self, brief, run):
        registry = agent_runs.current()
        assert registry is not None, "the attempt has no agents registry"
        run_id = registry.start("coder", "specialist", brief.goal)
        registry.record(run_id)["tokens"] = 300
        try:
            if self.hang:
                await asyncio.sleep(60)
        finally:
            registry.end(run_id)
        return Execution(text=DONE_BLOCK, tokens=self.reported)


def test_every_model_call_of_the_sub_agents_is_counted(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "implementer", "needs": ["a"]}])
    finished = run(store, project, SubAgents(tokens=0))
    assert [task.spent.tokens for task in store.tasks(project.id)] == [300, 300]
    assert finished.spent.tokens == 600
    assert agent_runs.current() is None, "the attempt's registry was left installed"
    other = make(store, [{"id": "a", "title": "A", "role": "implementer"}])
    run(store, other, SubAgents(tokens=500))                  # the role's own higher figure is never lowered
    assert store.task(other.id, "a").spent.tokens == 500


def test_a_stopped_or_timed_out_attempt_is_charged_its_tokens(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"}])

    async def stop_it():
        coordinator = Coordinator(store, project.id, SubAgents(hang=True))
        job = asyncio.create_task(coordinator.run())
        while "a" not in coordinator.flights:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert coordinator.stop_task("a")
        return await job
    asyncio.run(stop_it())
    task = store.task(project.id, "a")
    assert task.status == STOPPED and task.spent.tokens == 300 and task.spent.attempts == 1
    timed = make(store, [{"id": "a", "title": "A", "role": "implementer", "budget": {"seconds": 1}}])
    run(store, timed, SubAgents(hang=True))
    task = store.task(timed.id, "a")
    assert task.status == STOPPED and task.note.startswith(BUDGET_NOTE) and task.spent.tokens == 300


def test_the_cli_shows_the_waiting_time_apart():
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "integrations" / "cli"))
    from carlegid_cli import project

    view = {"id": "p1234567", "title": "T", "status": "done", "waiting_s": 41.6,
            "budget": {"seconds": {"limit": 60, "used": 12}, "tokens": {"limit": 0, "used": 9},
                       "attempts": {"limit": 0, "used": 1}},
            "tasks": [{"id": "a", "role": "implementer", "status": "done", "title": "A", "files": [],
                       "spent": {"seconds": 12, "waiting": 41.6}, "result": {}}]}
    text = project.render(view)
    assert "12/60 s" in text and "waited 42 s for the model (not counted)" in text
    assert text.count("waited 42 s") == 2
    assert project.waiting_text(0) == ""
