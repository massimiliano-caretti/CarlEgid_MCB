"""
CRIT-6 (owner 2026-12-19, P1): a failed automation is never "completed". With the model unavailable the scheduler
recorded completed and prepared an empty positive notice. The turn's own events decide (run_outcome.py): an error, a
stream cut before its end or no answer is an ERROR (inbox "failed", task "error: ...", the ⚠️ notice, the failed
webhook); this turn's delivery report says PARTIAL (tests fail, work not finished) or VERIFIED (tests pass); an
answer with nothing to verify is DONE. "Run now" follows the same rule. A fake chat runner, no model.
"""

from __future__ import annotations

import asyncio

from engine.assistant.scheduler.automations import run_saved_now
from engine.assistant.scheduler.run_outcome import DONE, ERROR, PARTIAL, VERIFIED, RunOutcome
from engine.assistant.scheduler.scheduler_service import SchedulerService
from engine.assistant.scheduler.task_store import TaskStore
from engine.core import stream_events as E


class FakeRunner:
    def __init__(self, *events):
        self.events = events

    async def stream_turn(self, request):
        for event in self.events:
            yield event.to_sse()


def _scheduler(services, *events):
    services.scheduler = SchedulerService(services, TaskStore(services.database))
    services.scheduler.attach_runner(FakeRunner(*events))
    notices: list[tuple[str, str]] = []
    services.scheduler.tasks.notify = lambda user, title, body, *a, **k: notices.append((str(title), str(body)))
    return services.scheduler, notices


def _run(scheduler, title="Morning digest"):
    task = scheduler.tasks.create(None, title, "agent_task", "summarise the news", "daily", {"time": "08:00"})
    asyncio.run(scheduler._run_user_task(task))
    return scheduler.tasks.get(task["id"]), scheduler.inbox.list(None)[0]


def _answer(text):
    return [E.message_start("m1", "x"), E.token(text), E.message_end({"id": "m1", "role": "assistant",
                                                                        "content": text})]


def test_the_model_unavailable_is_a_failure_never_completed(services):
    scheduler, notices = _scheduler(services, E.error("Model not available: qwen. Import it or choose another one."),
                                    E.done())
    task, item = _run(scheduler)
    assert item["status"] == "failed", item
    assert task["last_status"].startswith("error:") and "Model not available" in task["last_status"]
    assert notices and not notices[-1][0].startswith("✅") and "Model not available" in notices[-1][1]
    assert item["payload"]["outcome"]["status"] == ERROR


def test_a_stream_cut_before_its_end_or_without_an_answer_is_a_failure(services):
    scheduler, notices = _scheduler(services, *_answer("Half of the"))                  # no "done"
    _, item = _run(scheduler)
    assert item["status"] == "failed" and "no final event" in item["detail"]
    scheduler, notices = _scheduler(services, E.done())                                  # nothing said
    _, item = _run(scheduler, "Empty")
    assert item["status"] == "failed" and "no answer" in item["detail"]


def test_partial_and_verified_come_from_this_turns_delivery_report(services):
    failing = {"kind": "delivery_report", "tests": {"status": "failed"}, "goal": {}}
    scheduler, notices = _scheduler(services, *_answer("Changed two files."), E.attachment(failing), E.done())
    task, item = _run(scheduler)
    assert item["status"] == "completed" and item["payload"]["outcome"]["status"] == PARTIAL
    assert task["last_status"].startswith("partial:") and notices[-1][0].startswith("⚠️")
    passing = {"kind": "delivery_report", "tests": {"status": "passed"}, "goal": {}}
    scheduler, notices = _scheduler(services, *_answer("Fixed."), E.attachment(passing), E.done())
    task, item = _run(scheduler, "Fix")
    assert item["payload"]["outcome"]["status"] == VERIFIED and task["last_status"] == "completed"
    assert notices[-1][0].startswith("✅")
    scheduler, notices = _scheduler(services, *_answer("Three headlines."), E.done())
    _, item = _run(scheduler, "News")
    assert item["payload"]["outcome"]["status"] == DONE and item["detail"] == "Three headlines."


def test_run_now_follows_the_same_rule(services):
    scheduler, notices = _scheduler(services, E.error("Model not available: qwen."), E.done())
    task = scheduler.tasks.create(None, "Backup check", "agent_task", "check", "manual", {})

    async def go():
        run_saved_now(services, task)
        while scheduler._job_tasks:
            await asyncio.sleep(0.01)
    asyncio.run(go())
    assert scheduler.inbox.list(None)[0]["status"] == "failed"
    assert scheduler.tasks.get(task["id"])["last_status"].startswith("error:")


def test_the_outcome_rules():
    outcome = RunOutcome()
    for event in (*_answer("ok"), E.StreamEvent("recipe_result", {"outcome": "passed"}), E.done()):
        outcome.observe(E.from_sse(event.to_sse()))
    assert outcome.status == VERIFIED
    failed = RunOutcome(report="x", finished=True, recipe="failed", errors=["checks fail"])
    assert failed.decide() == (ERROR, "recipe failed: checks fail")
    assert RunOutcome(report="x", finished=True, delivery={"kind": "delivery_report", "resume": {"x": 1},
                                                           "tests": {"status": "passed"}}).status == PARTIAL
