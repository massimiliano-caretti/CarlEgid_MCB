"""
Loops (/loop): parsing of the command and of the loop line of the answers, the floors (owner below the 5-minute
minimum, network users not), iterations as unattended turns IN the chat through the real ChatRunner (the model's turn
is scripted), self-paced waits, the condition ending the loop, limits, a busy chat, the user's stop, the routes'
per-user access, and the model's schedule_task / the generic task route never creating a loop.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from engine.assistant.scheduler import loops
from engine.assistant.scheduler.loops import LoopError, parse_command, parse_duration, parse_verdict


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, seconds", [("90", 90), ("90s", 90), ("2m", 120), ("1.5h", 5400), ("10 min", 600),
                                           ("abc", None)])
def test_durations(text, seconds):
    assert parse_duration(text) == seconds


def test_command_forms():
    assert parse_command("") == {"action": "status"}
    assert parse_command("stop")["action"] == "stop"
    started = parse_command("2m check the build until it passes")
    assert started == {"action": "start", "every_seconds": 120, "prompt": "check the build", "until": "it passes"}
    self_paced = parse_command("check the deploy finché è verde")
    assert self_paced["every_seconds"] is None and self_paced["until"] == "è verde"
    assert parse_command("wait until x until done")["prompt"] == "wait until x"
    with pytest.raises(LoopError):
        parse_command("5m until done")


def test_verdict_last_line_wins():
    assert parse_verdict("all good\nLOOP: DONE") == {"done": True, "seconds": None}
    assert parse_verdict("not yet\nloop: next 3m") == {"done": False, "seconds": 180}
    assert parse_verdict("LOOP: DONE?\nno wait\nLOOP: NEXT 45s")["seconds"] == 45
    assert parse_verdict("nothing to say") == {"done": False, "seconds": None}


# --------------------------------------------------------------------------- #
# Creation and floors
# --------------------------------------------------------------------------- #

@pytest.fixture()
def services(services):
    """The engine's services with the scheduler main.py attaches (not started: iterations are run by hand)."""
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore

    services.scheduler = SchedulerService(services, TaskStore(services.database))
    return services


def _chat(services, user_id=None):
    return services.conversations.create_conversation(user_id=user_id)["id"]


def test_owner_floor_is_below_five_minutes_network_floor_is_not(services):
    chat = _chat(services)
    task = loops.create(services, None, chat, "check", "done", 60, restricted=False)
    assert task["kind"] == "loop" and task["conversation_id"] == chat and task["schedule"]["every_seconds"] == 60
    with pytest.raises(LoopError):
        loops.create(services, None, chat, "check", "", 20, restricted=False)
    with pytest.raises(LoopError):
        loops.create(services, None, chat, "check", "", 120, restricted=True)
    assert loops.create(services, None, chat, "check", "", 300, restricted=True)["schedule"]["every_seconds"] == 300
    assert loops.clamp_seconds(services, 5, restricted=False) == 60
    assert loops.clamp_seconds(services, None, restricted=False) == services.settings.loops.default_interval_seconds
    assert loops.clamp_seconds(services, 10 ** 9, restricted=False) == services.settings.loops.max_interval_seconds


def test_loops_are_not_created_by_the_model_or_the_task_route(services):
    from engine.tools.framework.base import ToolContext
    from engine.tools.personal.scheduling import ScheduleTaskTool

    tool = ScheduleTaskTool()
    assert "loop" not in tool.input_schema["properties"]["schedule_type"]["enum"]
    assert "loop" not in tool.input_schema["properties"]["kind"]["enum"]

    async def ignore(event):
        return None
    context = ToolContext(conversation_id="c", model_name="m", services=services, emit=ignore)
    result = asyncio.run(tool.run({"title": "t", "kind": "loop", "prompt": "p", "schedule_type": "loop",
                                   "schedule": {"every_seconds": 60}}, context))
    assert not result.ok
    with pytest.raises(ValueError):
        services.scheduler.tasks.create(None, "t", "loop", "p", "loop", {})


# --------------------------------------------------------------------------- #
# Iterations through the real ChatRunner
# --------------------------------------------------------------------------- #

class Script:
    """The model's side of the turns: one answer per iteration; every turn also asks a permission."""

    def __init__(self, services, answers):
        self.services, self.answers, self.messages, self.permissions = services, list(answers), [], []

    async def __call__(self, request, conversation, emit):
        from engine.core import stream_events as ev

        self.messages.append((request.conversation_id, request.message, request.autonomous))
        allowed = await self.services.permissions.request(request.conversation_id, "run_shell", {"command": "ls"},
                                                          "Run ls", emit, force_ask=True)
        self.permissions.append(allowed)
        await emit(ev.message_start("m1", "fake"))
        await emit(ev.token(self.answers.pop(0)))
        await emit(ev.done())


@pytest.fixture()
def looping(services):
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)
    services.scheduler.attach_runner(runner)
    return services, runner


def _iterate(services, task_id):
    task = services.scheduler.tasks.get(task_id)
    asyncio.run(services.scheduler._run_user_task(task))
    return services.scheduler.tasks.get(task_id)


def _seconds_until(task):
    return (datetime.fromisoformat(task["next_run_at"]) - datetime.now().astimezone()).total_seconds()


def test_self_paced_loop_runs_in_the_chat_until_the_condition(looping):
    services, runner = looping
    chat = _chat(services)
    script = Script(services, ["still building\nLOOP: NEXT 2m", "nothing yet", "green!\nLOOP: DONE"])
    runner._run_turn = script
    task = loops.create(services, None, chat, "check the build", "the build is green", None, restricted=False)

    task = _iterate(services, task["id"])
    assert task["enabled"] and 100 < _seconds_until(task) <= 120            # the assistant's choice
    assert task["state"]["iteration"] == 1
    conversation_id, message, autonomous = script.messages[0]
    assert conversation_id == chat and autonomous is True                  # a turn in the user's chat, unattended
    assert "Loop iteration 1 of" in message and "the build is green" in message and message.endswith("check the build")
    assert script.permissions == [False]                                   # nobody approves: denied

    task = _iterate(services, task["id"])
    default = services.settings.loops.default_interval_seconds
    assert task["enabled"] and default - 20 < _seconds_until(task) <= default   # no choice: the default wait

    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["last_status"] == "condition met" and task["state"]["iteration"] == 3
    notes = services.scheduler.tasks.notifications(None)
    assert notes and notes[0]["conversation_id"] == chat
    assert len(script.messages) == 3


def test_fixed_interval_ignores_the_assistants_wait(looping):
    services, runner = looping
    runner._run_turn = Script(services, ["LOOP: NEXT 5h"])
    task = loops.create(services, None, _chat(services), "ping", "", 90, restricted=False)
    task = _iterate(services, task["id"])
    assert 70 < _seconds_until(task) <= 90


def test_iteration_limit_and_missing_chat_stop_the_loop(looping):
    services, runner = looping
    services.settings.loops.max_iterations = 1
    runner._run_turn = Script(services, ["LOOP: CONTINUE"])
    task = loops.create(services, None, _chat(services), "ping", "", None, restricted=False)
    task = _iterate(services, task["id"])
    assert task["enabled"]
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["last_status"] == "iteration limit"

    orphan = loops.create(services, None, "no-such-chat", "ping", "", None, restricted=False)
    orphan = _iterate(services, orphan["id"])
    assert not orphan["enabled"] and orphan["last_status"] == "chat not found"


def test_busy_chat_is_not_interrupted(looping, monkeypatch):
    services, runner = looping
    script = Script(services, ["LOOP: DONE"])
    runner._run_turn = script
    chat = _chat(services)
    task = loops.create(services, None, chat, "ping", "", None, restricted=False)
    monkeypatch.setattr(runner, "is_busy", lambda conversation_id: conversation_id == chat)
    task = _iterate(services, task["id"])
    assert task["enabled"] and not script.messages and int((task["state"] or {}).get("iteration") or 0) == 0
    assert _seconds_until(task) <= loops.BUSY_RETRY_SECONDS


def test_stop_during_an_iteration_is_final(looping):
    services, runner = looping
    chat = _chat(services)

    async def turn(request, conversation, emit):
        from engine.core import stream_events as ev
        loops.stop(services, runner, None, chat)               # the user types /loop stop meanwhile
        await emit(ev.token("LOOP: NEXT 60s"))
        await emit(ev.done())
    runner._run_turn = turn
    task = loops.create(services, None, chat, "ping", "", None, restricted=False)
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["next_run_at"] is None and task["last_status"] == "stopped by the user"
    assert task["state"]["iteration"] == 1


def test_an_error_ends_the_loop_without_a_tight_retry(looping):
    services, runner = looping

    async def broken(request, conversation, emit):
        raise RuntimeError("boom")
    runner._run_turn = broken
    task = loops.create(services, None, _chat(services), "ping", "", None, restricted=False)
    services.scheduler._consume = None                         # the turn cannot even be read
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["last_status"].startswith("error")


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

def _register(api, username):
    body = api.post("/api/auth/register", json={"username": username, "password": "secret1234-test-passphrase"}).json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_routes_are_per_user(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        _, boss = _register(local, "boss")
        _, member = _register(local, "member")
        mine = local.post("/api/conversations", json={}, headers=boss).json()["id"]
        theirs = local.post("/api/conversations", json={}, headers=member).json()["id"]
        started = local.post("/api/loops/command", headers=boss,
                             json={"conversation_id": mine, "text": "1m check the queue until it is empty"})
        assert started.status_code == 200, started.text
        assert started.json()["loop"]["every_seconds"] == 60 and started.json()["message_key"]
        status = local.post("/api/loops/command", headers=boss, json={"conversation_id": mine, "text": ""}).json()
        assert status["loops"][0]["active"] and status["loops"][0]["until"] == "it is empty"
        assert local.get(f"/api/loops?conversation_id={mine}", headers=member).status_code == 404
        assert local.post("/api/loops/command", headers=boss,
                          json={"conversation_id": theirs, "text": "ping"}).status_code == 404
        assert local.post("/api/loops/stop", headers=member, json={"conversation_id": mine}).status_code == 404
        stopped = local.post("/api/loops/command", headers=boss, json={"conversation_id": mine, "text": "stop"}).json()
        assert stopped["stopped"] == 1
        assert not local.get(f"/api/loops?conversation_id={mine}", headers=boss).json()["loops"][0]["active"]
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        too_fast = lan.post("/api/loops/command", headers=member, json={"conversation_id": theirs, "text": "1m ping"})
        assert too_fast.status_code == 400                       # a network user keeps the 5-minute floor
        assert lan.post("/api/loops/command", headers=member,
                        json={"conversation_id": theirs, "text": "5m ping"}).status_code == 200
