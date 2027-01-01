"""
A watch's matches wake its idle chat (engine/agents/chat/background_wake.py with engine/agents/runs/output_watch.py,
T18): the same path, debounce and caps as a finished task: one wake for a burst of lines, its note the watch's own
"[Watch] ..." line and a "background_task" card whose task is of kind "watch"; never during a turn (the step note),
what is left when the turn ends wakes it; the hourly cap holds (the lines wait, bounded, for the next note); a stopped
watch never wakes. The runner is the stand-in of test_background_wake.py (no model).
"""

from __future__ import annotations

import asyncio
import re

from engine.agents.runs import background_registry as br
from engine.agents.runs import output_watch as ow
from engine.agents.runs.output_watch import OutputWatch
from tests.unit.agents.chat.test_background_wake import settle, woken  # noqa: F401  (the fixture)


def watched(services, conversation_id, log, monkeypatch):
    monkeypatch.setattr(ow, "FIRST_DELAY_S", 0.01)
    monkeypatch.setattr(ow, "MAX_DELAY_S", 0.02)
    log.write_text("")
    watch = OutputWatch("watch:app.log", log, on=re.compile("error"), timeout_s=60)
    registry = services.background_tasks

    async def stop():
        watch.stop()
        return True

    task = registry.register(conversation_id, br.KIND_WATCH, watch.label, command=watch.describe(), output_path=log,
                             notify_on_exit=False, wait=watch.run, stop=stop, events=watch)
    watch.on_events = lambda: registry.report_events(task)
    return task


def append(path, text):
    with open(path, "a") as handle:
        handle.write(text)


async def matched(task, seconds=3.0):
    deadline = asyncio.get_running_loop().time() + seconds
    while not task.events.has_events() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)


def test_matches_wake_the_idle_chat_once_per_burst(woken, tmp_path, monkeypatch):  # noqa: F811
    services, runner = woken

    async def scenario():
        chat = services.conversations.create_conversation(title="Logs")
        task = watched(services, chat["id"], tmp_path / "app.log", monkeypatch)
        append(tmp_path / "app.log", "error: disk full\ninfo\nerror: disk full\nerror: retry failed\n")
        await matched(task)
        await settle(runner)
        first = list(runner.requests)
        append(tmp_path / "app.log", "error: second burst\n")
        await matched(task)
        await settle(runner)
        await services.background_tasks.stop(chat["id"], task.id)
        return chat, task, first

    chat, task, first = asyncio.run(scenario())
    assert len(first) == 1 and len(runner.requests) == 2
    note = first[0].message.splitlines()[0]
    assert note == (f"[Watch] 'watch:app.log' (on /error/): 3 new matching lines: error: disk full (x2) | error: retry "
                    f"failed; still watching. Full output: {tmp_path / 'app.log'}")
    assert first[0].background_task["tasks"] == [{"id": task.id, "kind": "watch", "label": "watch:app.log",
                                                   "status": "running", "exit_code": None}]
    assert "error: second burst" in runner.requests[1].message and "disk full" not in runner.requests[1].message
    assert services.background_tasks.with_events(chat["id"]) == []


def test_no_wake_during_a_turn_and_what_is_left_wakes_it_at_its_end(woken, tmp_path, monkeypatch):  # noqa: F811
    services, runner = woken

    async def scenario():
        chat = services.conversations.create_conversation(title="Busy")
        runner.busy.add(chat["id"])
        task = watched(services, chat["id"], tmp_path / "app.log", monkeypatch)
        append(tmp_path / "app.log", "error: one\n")
        await matched(task)
        await settle(runner)
        during = list(runner.requests)
        runner.busy.discard(chat["id"])
        runner.wake.turn_finished(chat["id"])               # no step boundary took it
        await settle(runner)
        await services.background_tasks.stop(chat["id"], task.id)
        return during

    during = asyncio.run(scenario())
    assert during == [] and len(runner.requests) == 1 and "error: one" in runner.requests[0].message


def test_the_hourly_cap_holds_and_a_stopped_watch_never_wakes(woken, tmp_path, monkeypatch):  # noqa: F811
    services, runner = woken
    services.settings.agent.background_wake_per_hour = 1

    async def scenario():
        chat = services.conversations.create_conversation(title="Noisy")
        task = watched(services, chat["id"], tmp_path / "app.log", monkeypatch)
        for burst in range(3):
            append(tmp_path / "app.log", "".join(f"error: {burst}-{n}\n" for n in range(20)))
            await matched(task)
            await settle(runner)
        pending = task.events.note()
        quiet = services.conversations.create_conversation(title="Quiet")
        other = watched(services, quiet["id"], tmp_path / "other.log", monkeypatch)
        await services.background_tasks.stop(quiet["id"], other.id)
        append(tmp_path / "other.log", "error: after the stop\n")
        await settle(runner)
        await services.background_tasks.stop(chat["id"], task.id)
        return chat, quiet, pending

    chat, quiet, pending = asyncio.run(scenario())
    assert [r.conversation_id for r in runner.requests] == [chat["id"]]      # one wake in the hour, none for Quiet
    assert "40 new matching lines" in pending and "(+32 more not shown)" in pending   # bounded, for the next note
