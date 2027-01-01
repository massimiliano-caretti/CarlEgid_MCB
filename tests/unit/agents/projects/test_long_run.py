"""
A63-01 durable goal runs: a project run in the explicit long-run mode (engine/agents/projects/long_run.py), off by
default. Fake roles and short clocks (no model, no GPU, no long run): a checkpoint at every safe point keeps the goal,
the evidence (never lost when a task runs again), the budget left, the deadline, the pending decisions and the next
step; the deadline, a pause, a cancel and a spent budget stop the run and release what it held; new tasks wait while a
chat turn runs; a run cut by a restart resumes by itself only after its account, chat and folder are checked again,
never runs a done task again and never repeats a task whose outside effect is unknown ("needs reconciliation").
Ordinary projects (the switch off, or no long run) run exactly as before.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from types import SimpleNamespace

import pytest

from engine.agents.projects import actions, long_run, plan, runtime, workers
from engine.agents.projects.concurrency import Gate
from engine.agents.projects.coordinator import Coordinator, requeue
from engine.agents.projects.handoff import RESULT_FENCE, Budget
from engine.agents.projects.long_run import LongRun, LongRunState, LongRunStore
from engine.agents.projects.long_run_resume import recheck, resume_interrupted
from engine.agents.projects.model import (BLOCKED, BUDGET_NOTE, CANCEL_NOTE, DEADLINE_NOTE, DONE, P_DONE, P_RUNNING,
                                          P_STOPPED, PAUSE_NOTE, RECONCILE_NOTE, RUNNING, STOPPED, Project)
from engine.agents.projects.roles import Execution
from engine.agents.projects.store import ProjectStore
from engine.core.settings import AgentSettings
from engine.storage.database import Database


def block(task_id: str, attempt: int = 1, status: str = "done") -> str:
    data = {"status": status, "summary": f"{task_id} ok", "blockers": [],
            "evidence": [{"kind": "test", "text": f"{task_id} attempt {attempt}: 3 passed"}]}
    return f"answer\n```{RESULT_FENCE}\n{json.dumps(data)}\n```"


class Roles:
    """A fake Executor: done with evidence at once; `hang` tasks wait until they are cancelled."""

    def __init__(self, hang=(), gate_hold: bool = True):
        self.hang = set(hang)
        self.calls: list[str] = []
        self.cancelled: list[str] = []
        self.started = asyncio.Event()
        self.gate_hold = gate_hold

    async def __call__(self, brief, run):
        self.calls.append(run.task.id)
        attempt = self.calls.count(run.task.id)
        if run.task.id in self.hang:
            self.started.set()
            try:
                async with run.gate.generation():         # holds the generation gate until it is stopped
                    await asyncio.sleep(60)
            except asyncio.CancelledError:
                self.cancelled.append(run.task.id)
                raise
        return Execution(text=block(run.task.id, attempt), tokens=10, run_id=f"r-{run.task.id}")


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "main.sqlite3")
    yield ProjectStore(database)
    database.close()


def on(hours: float = 4.0):
    return SimpleNamespace(agent=SimpleNamespace(project_long_runs=True, project_long_run_hours=hours,
                                                 project_gpu_generations=1))


def make(store, tasks, **fields):
    return store.create(Project(id="", title="P", goal="Make the parser handle dates", **fields),
                        plan.parse_plan(tasks))


def long_of(store, project, hours=4.0, clock=time.time) -> LongRun:
    rows = LongRunStore(store.database)
    rows.save(LongRunState(project.id, hours=hours))
    return LongRun(rows, rows.get(project.id), clock)


def statuses(store, project):
    return {task.id: task.status for task in store.tasks(project.id)}


def table_exists(database) -> bool:
    return bool(database.query("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (long_run.TABLE,)))


# ---------------------------------------------------------------------- off by default: the regression fixtures

def test_the_mode_is_off_by_default_and_an_ordinary_project_runs_as_before(store):
    assert AgentSettings().project_long_runs is False
    assert 0 < AgentSettings().project_long_run_hours < 24 and long_run.clamp_hours(100) == long_run.MAX_HOURS
    assert long_run.clamp_hours(0, 6) == 6 and long_run.default_hours(on(99)) == 24
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "tester", "needs": ["a"]}])
    assert long_run.controller(SimpleNamespace(agent=AgentSettings()), store.database, project.id) is None
    roles = Roles()
    finished = asyncio.run(Coordinator(store, project.id, roles).run())
    assert finished.status == P_DONE and roles.calls == ["a", "b"]
    assert not table_exists(store.database), "the switch off made the long runs' table"
    assert [d.kind for d in store.decisions(project.id)] == []


def test_the_ordinary_limits_hold_in_a_long_run(store):
    """A task's share (its seconds, tokens, attempts) and its brief are the same with and without the long run."""
    shares: dict[str, list] = {"ordinary": [], "long": []}

    class Seen(Roles):
        def __init__(self, kind):
            super().__init__()
            self.kind = kind

        async def __call__(self, brief, run):
            shares[self.kind].append((run.task.id, run.share, brief.goal, brief.success))
            return await super().__call__(brief, run)
    for kind in shares:
        project = make(store, [{"id": "a", "title": "A", "role": "implementer",
                                "budget": {"attempts": 2, "tokens": 50, "seconds": 600}},
                               {"id": "b", "title": "B", "role": "tester", "needs": ["a"]}],
                       budget=Budget(tokens=500, attempts=0))
        run = long_of(store, project) if kind == "long" else None
        asyncio.run(Coordinator(store, project.id, Seen(kind), long_run=run).run())
    assert shares["long"] == shares["ordinary"] and shares["long"][0][1] == Budget(seconds=600, tokens=50, attempts=2)


def test_creating_a_long_run_needs_the_switch(services, tmp_path):
    with pytest.raises(actions.ProjectError, match="long runs are off"):
        actions.create(services, None, {"goal": "Long", "long_run": True})
    services.settings.agent.project_long_runs = True
    project = actions.create(services, None, {"goal": "Long", "long_run": True, "long_run_hours": 30})
    state = LongRunStore(services.database).get(project.id)
    assert state.state == long_run.PLANNED and state.hours == 24.0
    assert [d.kind for d in ProjectStore(services.database).decisions(project.id)][-1] == "long run"
    ProjectStore(services.database).delete(project.id)
    assert LongRunStore(services.database).get(project.id) is None, "the checkpoint outlived its project"


# ---------------------------------------------------------------------- checkpoints

def test_every_safe_point_keeps_goal_evidence_budget_deadline_decisions_and_next_step(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "tester", "needs": ["a"]}],
                   budget=Budget(tokens=1000, attempts=0))
    seen: list[dict] = []
    run = long_of(store, project)
    saving = run.store.save

    def save(state):
        seen.append(json.loads(state.to_json()))
        saving(state)
    run.store.save = save
    finished = asyncio.run(Coordinator(store, project.id, Roles(), long_run=run).run())
    state = LongRunStore(store.database).get(project.id)
    assert finished.status == P_DONE and state.state == long_run.ENDED and state.window == 1
    assert state.goal == "Make the parser handle dates" and state.done == ["a", "b"] and state.next == []
    assert {item["text"] for item in state.evidence} == {"a attempt 1: 3 passed", "b attempt 1: 3 passed"}
    assert state.remaining["tokens"] == 980 and 0 < state.remaining["deadline_seconds"] <= 4 * 3600
    assert state.deadline_at - state.started_at == 4 * 3600
    # one at the start, one per task that starts, one per attempt, one per task that ended, one at the end
    assert state.checkpoints == 8 and len(seen) >= 8
    assert seen[1]["next"] == ["a", "b"] and seen[1]["state"] == long_run.ACTIVE


def test_the_evidence_of_an_earlier_attempt_is_never_lost(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"}])
    run = long_of(store, project)
    task = store.task(project.id, "a")
    task.assignee, task.result = "coder · a-1", {"status": "failed", "evidence": [{"kind": "test", "text": "1 failed"}]}
    task.status, task.note = STOPPED, PAUSE_NOTE
    store.save_task(task)
    run.safe_point(store.load(project.id), store.tasks(project.id))
    asyncio.run(Coordinator(store, project.id, Roles(), long_run=run).run())
    texts = [item["text"] for item in LongRunStore(store.database).get(project.id).evidence]
    assert texts == ["1 failed", "a attempt 1: 3 passed"]
    assert store.task(project.id, "a").result["evidence"][0]["text"] == "a attempt 1: 3 passed"


def test_the_checkpoint_stays_bounded_under_load(store):
    """Load check: many tasks with many evidence lines; the row stays small, the left-out evidence is counted."""
    project = make(store, [{"id": f"t{i}", "title": f"T{i}", "role": "implementer"} for i in range(40)])
    run = long_of(store, project)
    tasks = store.tasks(project.id)
    for task in tasks:
        task.status, task.assignee = DONE, f"coder · {task.id}-1"
        task.result = {"evidence": [{"kind": "test", "text": f"{task.id} line {n} " + "x" * 900} for n in range(20)]}
        store.save_task(task)
    started = time.perf_counter()
    for _ in range(20):
        run.safe_point(store.load(project.id), store.tasks(project.id))
    per_point = (time.perf_counter() - started) / 20
    state = LongRunStore(store.database).get(project.id)
    assert len(state.evidence) == long_run.MAX_EVIDENCE and len(state.omitted) == 800 - long_run.MAX_EVIDENCE
    assert len(state.to_json()) < 250_000 and per_point < 0.5
    assert all(len(item["text"]) <= long_run.EVIDENCE_CHARS for item in state.evidence)


# ---------------------------------------------------------------------- deadline, pause, cancel, quota

def test_the_deadline_stops_the_running_tasks_and_releases_the_gate(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "tester", "needs": ["a"]}])
    run = long_of(store, project, hours=0.0001)              # 0.36 s
    roles, gate = Roles(hang={"a"}), Gate()

    async def go():
        coordinator = Coordinator(store, project.id, roles, gate=gate, long_run=run)
        finished = await asyncio.wait_for(coordinator.run(), 10)
        return finished, coordinator
    finished, coordinator = asyncio.run(go())
    assert finished.status == P_STOPPED and finished.note.startswith(DEADLINE_NOTE)
    assert roles.cancelled == ["a"] and gate.busy == 0 and coordinator.flights == {}
    task = store.task(project.id, "a")
    assert task.status == STOPPED and task.note.startswith(DEADLINE_NOTE)
    state = LongRunStore(store.database).get(project.id)
    assert state.state == long_run.DEADLINE and state.next == ["a", "b"]
    assert "deadline" in [d.kind for d in store.decisions(project.id)]
    assert [item.id for item in requeue(store, store.load(project.id), store.tasks(project.id))] == ["a"]
    again = LongRun(run.store, LongRunStore(store.database).get(project.id))
    asyncio.run(Coordinator(store, project.id, Roles(), long_run=again).run())
    assert LongRunStore(store.database).get(project.id).window == 2, "a Run after the deadline opens a new window"


def test_pause_then_resume_in_the_same_window_and_cancel(services, tmp_path):
    services.settings.agent.project_long_runs = True
    store = ProjectStore(services.database)
    project = actions.create(services, None, {"goal": "Pause me", "long_run": True, "plan": [
        {"id": "d", "title": "Deploy", "role": "implementer", "side_effects": True},
        {"id": "a", "title": "A", "role": "implementer", "side_effects": False}]})
    roles = Roles(hang={"a", "d"})

    async def go():
        await runtime.start(services, None, store, project, executor=roles, known=lambda name: False)
        await asyncio.wait_for(roles.started.wait(), 5)
        await asyncio.sleep(0.05)
        deadline = LongRunStore(services.database).get(project.id).deadline_at
        assert await runtime.pause(store, store.load(project.id)) is True
        paused = (runtime.is_running(project.id), LongRunStore(services.database).get(project.id))
        roles.hang = {"a"}
        roles.started.clear()
        await runtime.start(services, None, store, store.load(project.id), executor=roles, known=lambda name: False)
        await asyncio.wait_for(roles.started.wait(), 5)
        resumed = LongRunStore(services.database).get(project.id)
        assert await runtime.pause(store, store.load(project.id), cancel=True) is True
        return deadline, paused, resumed, runtime.is_running(project.id)
    deadline, paused, resumed, running = asyncio.run(go())
    assert paused[0] is False and paused[1].state == long_run.PAUSED and running is False
    assert resumed.state == long_run.ACTIVE and resumed.deadline_at == deadline and resumed.window == 1
    state = LongRunStore(services.database).get(project.id)
    assert state.state == long_run.CANCELLED and store.load(project.id).note == CANCEL_NOTE
    tasks = {task.id: task for task in store.tasks(project.id)}
    assert tasks["a"].status == STOPPED and tasks["a"].note == CANCEL_NOTE
    assert tasks["d"].status == BLOCKED and tasks["d"].note == RECONCILE_NOTE, "a cut side effect may be retried"
    assert roles.calls == ["d", "a"], "the task with side effects ran again after the pause"
    assert state.pending[0] == {"task": "d", "kind": "reconcile", "why": RECONCILE_NOTE}
    kinds = [d.kind for d in store.decisions(project.id)]
    assert "pause" in kinds and "cancel" in kinds and "reconcile" in kinds
    assert asyncio.run(resume_interrupted(services, None)) == [], "a cancelled run resumed by itself"


def test_the_project_budget_spent_ends_the_long_run_as_quota(store):
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"},
                           {"id": "b", "title": "B", "role": "implementer", "needs": ["a"]}],
                   budget=Budget(tokens=10, attempts=0))
    run = long_of(store, project)
    gate = Gate()
    finished = asyncio.run(Coordinator(store, project.id, Roles(), gate=gate, long_run=run).run())
    state = LongRunStore(store.database).get(project.id)
    assert finished.status == P_STOPPED and finished.note.startswith(BUDGET_NOTE)
    assert state.state == long_run.QUOTA and state.remaining["tokens"] == 0 and gate.busy == 0
    assert asyncio.run(resume_interrupted(SimpleNamespace(settings=on(), database=store.database), None)) == []


def test_new_tasks_wait_while_a_chat_turn_runs(store, monkeypatch):
    from engine.agents.projects import coordinator as module

    monkeypatch.setattr(module, "YIELD_POLL_S", 0.02)
    project = make(store, [{"id": "a", "title": "A", "role": "implementer"}])
    chat = {"turn": True}
    roles = Roles()

    async def go():
        job = asyncio.create_task(Coordinator(store, project.id, roles, long_run=long_of(store, project),
                                              yield_to=lambda: chat["turn"]).run())
        await asyncio.sleep(0.2)
        waited = list(roles.calls)
        chat["turn"] = False
        return waited, await asyncio.wait_for(job, 5)
    waited, finished = asyncio.run(go())
    assert waited == [] and roles.calls == ["a"] and finished.status == P_DONE
    ordinary = make(store, [{"id": "a", "title": "A", "role": "implementer"}])
    assert asyncio.run(Coordinator(store, ordinary.id, Roles(), yield_to=lambda: True).run()).status == P_DONE, \
        "an ordinary project waited for the chat"


# ---------------------------------------------------------------------- restart

class Workers(Roles):
    """The executor runtime.start builds for a resumed run (workers.executor_for)."""

    def __init__(self):
        super().__init__()
        self.context = SimpleNamespace(model_name="fake-model")

    def known(self, name):
        return False


@pytest.fixture()
def restarted(services, tmp_path, monkeypatch):
    """A long run of three tasks cut by a crash: a done, b running (its first attempt's evidence checkpointed), d
    running with side effects; nothing of it runs in this engine."""
    services.settings.agent.project_long_runs = True
    folder = tmp_path / "code"
    folder.mkdir()
    (folder / "app.py").write_text("x = 1\n")
    fake = Workers()
    monkeypatch.setattr(workers, "executor_for", lambda services, project: fake)
    monkeypatch.setattr(runtime, "batch_room", lambda services, runner, model: None)
    store = ProjectStore(services.database)
    project = actions.create(services, None, {"goal": "Survive a restart", "folder": str(folder), "long_run": True,
                                              "plan": [{"id": "a", "title": "A", "role": "implementer"},
                                                       {"id": "b", "title": "B", "role": "tester", "needs": ["a"]},
                                                       {"id": "d", "title": "Deploy", "role": "implementer",
                                                        "side_effects": True}]})
    tasks = {task.id: task for task in store.tasks(project.id)}
    tasks["a"].status, tasks["a"].assignee = DONE, "coder · a-1"
    tasks["a"].result = {"status": "done", "evidence": [{"kind": "test", "text": "a: 2 passed"}]}
    tasks["b"].status, tasks["b"].assignee = RUNNING, "tester · b-1"
    tasks["b"].result = {"status": "failed", "evidence": [{"kind": "test", "text": "b: 1 failed before the crash"}]}
    tasks["d"].status = RUNNING
    for task in tasks.values():
        store.save_task(task)
    project.status = P_RUNNING
    store.save_project(project)
    run = LongRun(LongRunStore(services.database), LongRunStore(services.database).get(project.id))
    run.begin(project)
    run.safe_point(project, store.tasks(project.id))
    return SimpleNamespace(services=services, store=store, project=project, fake=fake, folder=folder)


def test_a_run_cut_by_a_restart_resumes_without_redoing_a_write_or_losing_evidence(restarted):
    services, store, project, fake = restarted.services, restarted.store, restarted.project, restarted.fake

    async def go():
        resumed = await resume_interrupted(services, None)
        await runtime.wait(project.id)
        return resumed
    assert asyncio.run(go()) == [project.id]
    assert fake.calls == ["b"], "a done task ran again, or a task with an unknown outside effect was retried"
    state = LongRunStore(services.database).get(project.id)
    assert {item["text"] for item in state.evidence} >= {"a: 2 passed", "b: 1 failed before the crash",
                                                          "b attempt 1: 3 passed"}
    assert state.resumes == 1 and state.checks["ok"] is True and state.window == 1
    assert statuses(store, project) == {"a": DONE, "b": DONE, "d": BLOCKED}
    assert store.task(project.id, "d").note == RECONCILE_NOTE
    assert state.state == long_run.WAITING and state.pending == [
        {"task": "d", "kind": "reconcile", "why": RECONCILE_NOTE}]
    kinds = [d.kind for d in store.decisions(project.id)]
    assert kinds.count("reconcile") == 1 and "resume" in kinds and "interrupted" in kinds
    assert asyncio.run(resume_interrupted(services, None)) == [], "a waiting run resumed again"


def test_a_changed_workspace_or_a_gone_account_keeps_the_run_waiting(restarted):
    services, store, project, fake = restarted.services, restarted.store, restarted.project, restarted.fake
    shutil.rmtree(restarted.folder)
    assert asyncio.run(resume_interrupted(services, None)) == [] and fake.calls == []
    state = LongRunStore(services.database).get(project.id)
    assert state.state == long_run.WAITING and "no longer exists" in state.reason
    assert state.checks["ok"] is False and not runtime.is_running(project.id)
    assert store.decisions(project.id)[-1].text == "the long run was not resumed after a restart"
    stranger = store.load(project.id)
    stranger.user_id = "gone"
    assert "its account no longer exists" in asyncio.run(recheck(services, stranger))


def test_past_its_deadline_or_resumed_too_often_it_never_resumes_by_itself(restarted):
    services, store, project, fake = restarted.services, restarted.store, restarted.project, restarted.fake
    rows = LongRunStore(services.database)
    state = rows.get(project.id)
    state.resumes = long_run.MAX_AUTO_RESUMES
    rows.save(state)
    assert asyncio.run(resume_interrupted(services, None)) == []
    assert rows.get(project.id).state == long_run.WAITING and "resumed 3 times" in rows.get(project.id).reason
    state = rows.get(project.id)
    state.state, state.resumes, state.deadline_at = long_run.ACTIVE, 0, time.time() - 1
    rows.save(state)
    assert asyncio.run(resume_interrupted(services, None)) == [] and fake.calls == []
    assert rows.get(project.id).state == long_run.DEADLINE
    assert store.load(project.id).note.startswith(DEADLINE_NOTE)


def test_the_resume_job_exists_only_with_the_switch_on(services):
    from engine.app.main import register_system_jobs

    class Jobs:
        def __init__(self):
            self.names: list[str] = []
            self.runner = None

        def add_system_job(self, name, interval_s, action, run_soon=False):
            self.names.append(str(name))

        def __getattr__(self, name):                     # the scheduler's other calls: nothing started here
            return lambda *args, **kwargs: None
    for switch in (False, True):
        services.settings.agent.project_long_runs = switch
        services.scheduler = Jobs()
        register_system_jobs(services)
        assert ("Resume long project runs" in services.scheduler.names) is switch
    services.scheduler = None
    assert asyncio.run(resume_interrupted(SimpleNamespace(settings=SimpleNamespace(agent=AgentSettings())), None)) == []


def test_a_cut_run_paused_before_the_job_looks_stays_paused(restarted):
    services, store, project, fake = restarted.services, restarted.store, restarted.project, restarted.fake
    assert asyncio.run(runtime.pause(store, store.load(project.id))) is True
    assert asyncio.run(resume_interrupted(services, None)) == [] and fake.calls == []
    assert LongRunStore(services.database).get(project.id).state == long_run.PAUSED
