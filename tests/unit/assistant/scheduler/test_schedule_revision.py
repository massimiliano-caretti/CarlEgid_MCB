"""
CRIT-7 (owner 2026-12-19, P1): the user's last decision on a schedule wins. A schedule paused while it was running was
re-enabled when the run ended, and an interval changed during a run was overwritten by the next time the run computed
from the old interval. Each schedule has a revision, raised by every change of the user (edit, pause, resume); a
finishing run writes its own fields (last run, status, chat) always, the schedule's (next run, enabled) only when the
revision is still the one it started with. Real scheduler, a fake chat runner paused mid-run.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from engine.assistant.scheduler.scheduler_service import SchedulerService
from engine.assistant.scheduler.task_store import TaskStore
from engine.core import stream_events as E


class PausedRunner:
    """A turn that waits until the test lets it finish (the user acts meanwhile)."""

    def __init__(self):
        self.started, self.go = asyncio.Event(), asyncio.Event()

    async def stream_turn(self, request):
        self.started.set()
        await self.go.wait()
        for event in (E.message_start("m", "x"), E.token("Done."), E.done()):
            yield event.to_sse()


def _during_a_run(services, change):
    scheduler = SchedulerService(services, TaskStore(services.database))
    services.scheduler = scheduler
    runner = PausedRunner()
    scheduler.attach_runner(runner)
    task = scheduler.tasks.create(None, "Digest", "agent_task", "summarise", "interval", {"every_minutes": 60})

    async def scenario():
        run = asyncio.ensure_future(scheduler._run_user_task(task))
        await runner.started.wait()
        change(scheduler.tasks, task["id"])                    # the user, while the run is going on
        runner.go.set()
        await run
    asyncio.run(scenario())
    return scheduler.tasks.get(task["id"])


def test_a_schedule_paused_while_running_stays_paused(services):
    after = _during_a_run(services, lambda tasks, task_id: tasks.set_enabled(task_id, False))
    assert after["enabled"] is False and after["next_run_at"] is None, after
    assert after["last_status"] == "completed" and after["last_run_at"]          # the run's own fields are written


def test_an_interval_changed_while_running_is_kept(services):
    kept = {}

    def change(tasks, task_id):
        current = tasks.get(task_id)
        kept["next"] = tasks.update(task_id, current["title"], current["prompt"], "interval",
                                    {"every_minutes": 5})["next_run_at"]
    after = _during_a_run(services, change)
    assert after["schedule"]["every_minutes"] == 5 and after["next_run_at"] == kept["next"], after
    minutes = (datetime.fromisoformat(after["next_run_at"]) - datetime.now().astimezone()).total_seconds() / 60
    assert minutes <= 5.5


def test_without_a_change_the_run_moves_the_schedule_and_each_change_raises_the_revision(services):
    after = _during_a_run(services, lambda tasks, task_id: None)
    assert after["enabled"] is True and after["next_run_at"] and after["revision"] == 0
    tasks = TaskStore(services.database)
    paused = tasks.set_enabled(after["id"], False)
    resumed = tasks.set_enabled(after["id"], True)
    assert (paused["revision"], resumed["revision"]) == (1, 2)
    edited = tasks.update(after["id"], "Digest 2", "summarise", "interval", {"every_minutes": 30})
    assert edited["revision"] == 3


def test_a_loops_reschedule_respects_the_revision(services):
    tasks = TaskStore(services.database)
    task = tasks.create(None, "Loop", "agent_task", "go", "interval", {"every_minutes": 60})
    tasks.set_enabled(task["id"], False)                       # paused after the iteration read revision 0
    tasks.reschedule(task["id"], datetime.now().astimezone(), "iteration 1", {"n": 1}, revision=task["revision"])
    after = tasks.get(task["id"])
    assert after["enabled"] is False and after["last_status"] == "iteration 1" and after["state"] == {"n": 1}
