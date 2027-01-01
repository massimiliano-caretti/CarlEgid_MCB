"""
A scheduled run cut by a power failure (engine/assistant/scheduler/cut_runs.py): what it had already done is not done
twice. The engine "dies" while the model writes, after a mail was sent; a new engine on the same database takes the
due task up again. The model is scripted, the mail tool records its calls: no network, no model.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from engine.agents.chat.runner import ChatRunner
from engine.agents.runs import auto_resume
from engine.assistant.scheduler import cut_runs
from engine.assistant.scheduler.scheduler_service import SchedulerService
from engine.assistant.scheduler.task_store import TaskStore, to_utc_iso
from engine.tools.framework.base import ToolResult
from tests.unit.agents.runs.test_crash_resume import MODEL, offline, restart, tool_call_chunk

MAIL = {"to": ["ann@example.org"], "subject": "Report", "body": "The weekly report."}


async def _never():
    await asyncio.Event().wait()


def _engine(services, runner, scripts, sent):
    """The scripted engine: its scheduler attached, only the mail tool offered, its calls recorded in `sent`."""
    script = offline(services, scripts)
    tool = services.tools.get("send_email")

    async def run(arguments, context):
        sent.append(arguments)
        return ToolResult(output="Email sent")

    async def select(*args, **kwargs):
        return [tool]
    tool.run = run
    services.tool_selector.select = select
    services.settings.ollama.default_model = MODEL
    services.scheduler = SchedulerService(services, TaskStore(services.database))
    services.scheduler.attach_runner(runner)
    return script


def _due(tasks, task):
    with tasks.database.transaction() as conn:
        conn.execute("UPDATE scheduled_tasks SET next_run_at = ? WHERE id = ?",
                     (to_utc_iso(datetime.now().astimezone() - timedelta(minutes=1)), task["id"]))
    return tasks.get(task["id"])


def _task(services, kind="agent_task", **extra):
    task = services.scheduler.tasks.create(None, "Weekly report", kind, "Send the weekly report to Ann", "interval",
                                           {"every_minutes": 60}, allowed_tools=["send_email"], **extra)
    return _due(services.scheduler.tasks, task)


async def _cut(services, task, when):
    """The run started, and the engine lost once `when()` holds."""
    job = asyncio.ensure_future(services.scheduler._run_user_task(task))
    async with asyncio.timeout(30):
        while not when():
            assert not job.done(), job
            await asyncio.sleep(0.01)
    return job


def test_a_mail_already_sent_is_not_sent_again_after_a_crash(services, isolated_settings):
    async def scenario():
        sent, sent_again = [], []
        script = _engine(services, ChatRunner(services), [[tool_call_chunk("send_email", MAIL)], [_never]], sent)
        task = _task(services)
        job = await _cut(services, task, lambda: len(script.calls) == 2)
        assert sent == [MAIL]
        left = services.scheduler.tasks.get(task["id"])
        assert left["last_status"] == cut_runs.RUNNING and left["conversation_id"]      # on disk before the crash

        services2, runner2, recovered = restart(isolated_settings)
        try:
            script2 = _engine(services2, runner2, [[tool_call_chunk("send_email", MAIL)],
                                                   [{"message": {"content": "The report was sent."}, "done": True}]],
                              sent_again)
            tasks = services2.scheduler.tasks
            assert auto_resume.schedule(services2, runner2, recovered) is None          # the due run takes it up
            cut_runs.settle(tasks)
            due = tasks.due(datetime.now().astimezone())
            assert [item["id"] for item in due] == [task["id"]]
            await services2.scheduler._run_user_task(due[0])
            assert sent_again == []                                                    # granted, yet not repeated
            told = " ".join(str(message.get("content")) for message in script2.calls[0])
            assert "ALREADY DONE" in told and "send_email" in told
            done = tasks.get(task["id"])
            assert done["conversation_id"] == left["conversation_id"] and done["last_status"] != cut_runs.RUNNING
            assert not tasks.due(datetime.now().astimezone())
        finally:
            services2.database.close()
            job.cancel()
            await asyncio.sleep(0.05)
    asyncio.run(scenario())


def test_a_run_cut_before_any_action_starts_over_and_may_act(services, isolated_settings):
    async def scenario():
        sent = []
        script = _engine(services, ChatRunner(services), [[_never]], sent)
        task = _task(services)
        job = await _cut(services, task, lambda: len(script.calls) == 1)
        services2, runner2, _ = restart(isolated_settings)
        try:
            script2 = _engine(services2, runner2, [[tool_call_chunk("send_email", MAIL)],
                                                   [{"message": {"content": "Sent."}, "done": True}]], sent)
            await services2.scheduler._run_user_task(services2.scheduler.tasks.get(task["id"]))
            assert sent == [MAIL]
            assert "Resuming an interrupted task" not in str(script2.calls[0])
        finally:
            services2.database.close()
            job.cancel()
            await asyncio.sleep(0.05)
    asyncio.run(scenario())


@pytest.fixture()
def tasks(services):
    services.scheduler = SchedulerService(services, TaskStore(services.database))
    return services.scheduler.tasks


def test_a_cut_recipe_with_granted_tools_is_not_started_over(tasks):
    task = tasks.create(None, "r", "recipe", "x", "interval", {"every_minutes": 60}, allowed_tools=["send_email"],
                        allow_recipe=True)
    cut_runs.refuse_repeat(tasks, task)                                     # the first run: recorded as started
    with pytest.raises(RuntimeError):
        cut_runs.refuse_repeat(tasks, tasks.get(task["id"]))
    harmless = tasks.create(None, "r", "recipe", "x", "interval", {"every_minutes": 60}, allow_recipe=True)
    for _ in range(2):                                                      # nothing granted: starts over as before
        cut_runs.refuse_repeat(tasks, tasks.get(harmless["id"]))


def test_only_a_run_that_is_not_due_again_is_settled(tasks):
    due = tasks.create(None, "due", "agent_task", "x", "interval", {"every_minutes": 60})
    by_hand = tasks.create(None, "by hand", "agent_task", "x", "interval", {"every_minutes": 60})
    for task in (due, by_hand):
        cut_runs.started(tasks, task, "c-" + task["title"])
    _due(tasks, due)
    assert cut_runs.due_chats(tasks) == {"c-due"}
    cut_runs.settle(tasks)
    assert tasks.get(due["id"])["last_status"] == cut_runs.RUNNING
    assert tasks.get(by_hand["id"])["last_status"] == cut_runs.CUT
