"""
How an iteration of a loop or goal ends when the user or the turn's own evidence disagree with it: a stop, pause or
resume during a turn that had written nothing yet stays the user's decision (never "paused by an error"), a real error
still pauses, and a "LOOP: DONE" over failing tests is sent back once before it is accepted.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.assistant.scheduler import goals, loops


@pytest.fixture()
def running(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore

    services.scheduler = SchedulerService(services, TaskStore(services.database))
    runner = ChatRunner(services)
    services.scheduler.attach_runner(runner)
    return services, runner


def _create(services, kind):
    chat = services.conversations.create_conversation(user_id=None)["id"]
    if kind == "goal":
        return chat, goals.create(services, None, chat, "fix it", "", None, None, restricted=False)
    return chat, loops.create(services, None, chat, "ping", "", None, restricted=False)


def _iterate(services, task):
    asyncio.run(services.scheduler._run_user_task(services.scheduler.tasks.get(task["id"])))
    return services.scheduler.tasks.get(task["id"])


def _silent(action=None):
    """A turn that only used tools: it ends without a word (as when it is stopped at that point)."""
    async def turn(request, conversation, emit):
        from engine.core import stream_events as ev
        if action:
            action()
        await emit(ev.activity({"output_tokens": 40}))
        await emit(ev.done())
    return turn


def _notices(services):
    return services.scheduler.tasks.notifications(None)


@pytest.mark.parametrize("final, outcome", [(True, goals.STOPPED), (False, goals.PAUSED)])
def test_a_goal_stopped_before_any_text_stays_stopped(running, final, outcome):
    services, runner = running
    chat, task = _create(services, "goal")
    runner._run_turn = _silent(lambda: goals.pause(services, runner, None, chat, final=final))
    task = _iterate(services, task)
    assert not task["enabled"] and task["state"]["outcome"] == outcome
    assert not task["last_status"].startswith("error") and not _notices(services)
    assert task["state"]["iteration"] == 1 and task["state"]["used_seconds"] > 0      # the cut turn still counts
    if final:
        with pytest.raises(loops.LoopError):
            goals.resume(services, None, chat)


def test_a_goal_resumed_while_the_paused_turn_ends_keeps_running(running):
    services, runner = running
    chat, task = _create(services, "goal")

    def pause_and_resume():
        goals.pause(services, None, None, chat)
        goals.resume(services, None, chat, seconds=600)
    runner._run_turn = _silent(pause_and_resume)
    task = _iterate(services, task)
    assert task["enabled"] and task["state"]["outcome"] == "" and task["state"]["extra_seconds"] == 600
    assert not _notices(services)


def test_a_loop_stopped_before_any_text_stays_stopped(running):
    services, runner = running
    chat, task = _create(services, "loop")
    runner._run_turn = _silent(lambda: loops.stop(services, runner, None, chat))
    task = _iterate(services, task)
    assert not task["enabled"] and task["last_status"] == "stopped by the user" and not _notices(services)


@pytest.mark.parametrize("kind", ["goal", "loop"])
def test_a_turn_without_an_answer_is_still_an_error(running, kind):
    services, runner = running
    _, task = _create(services, kind)
    runner._run_turn = _silent()
    task = _iterate(services, task)
    assert not task["enabled"] and task["last_status"].startswith("error") and len(_notices(services)) == 1


@pytest.mark.parametrize("kind", ["goal", "loop"])
def test_done_over_failing_tests_is_sent_back_once(running, kind):
    services, runner = running
    _, task = _create(services, kind)
    messages, tests = [], ["failed", "failed"]

    async def turn(request, conversation, emit):
        from engine.core import stream_events as ev
        messages.append(request.message)
        await emit(ev.token("LOOP: DONE"))
        await emit(ev.attachment({"kind": "delivery_report", "tests": {"status": tests.pop(0)}}))
        await emit(ev.done())
    runner._run_turn = turn
    task = _iterate(services, task)
    assert task["enabled"] and not _notices(services) and "tests fail" not in messages[0]
    task = _iterate(services, task)
    assert "its own evidence says: tests fail" in messages[1]
    assert not task["enabled"] and len(_notices(services)) == 1            # said again with the same evidence: accepted


def test_the_doubt_is_dropped_when_the_next_turn_goes_on(running):
    services, runner = running
    _, task = _create(services, "goal")
    messages, script = [], [("LOOP: DONE", "failed"), ("LOOP: CONTINUE", "failed"), ("LOOP: DONE", "passed")]

    async def turn(request, conversation, emit):
        from engine.core import stream_events as ev
        text, tests = script.pop(0)
        messages.append(request.message)
        await emit(ev.token(text))
        await emit(ev.attachment({"kind": "delivery_report", "tests": {"status": tests}}))
        await emit(ev.done())
    runner._run_turn = turn
    for _ in range(3):
        task = _iterate(services, task)
    assert ["evidence" in message for message in messages] == [False, True, False]
    assert not task["enabled"] and task["state"]["outcome"] == goals.ACHIEVED
