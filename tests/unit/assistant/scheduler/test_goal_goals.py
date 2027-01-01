"""
Goals (/goal): parsing of the command, of the budget and of the verifiable stop conditions; iterations as unattended
turns IN the chat through the real ChatRunner (the model's turns are scripted); the verifier, not the model's
"LOOP: DONE", deciding the stop; the time and token budgets running out; pause / resume persisted across an engine
restart; a check that cannot run never counting as reached; the routes' per-user access; plain loops unchanged.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from engine.assistant.scheduler import goals, loops
from engine.assistant.scheduler.loops import LoopError


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, check", [
    ("tests pass", {"type": "tests", "target": ""}),
    ("the tests pass in tests/test_api.py", {"type": "tests", "target": "tests/test_api.py"}),
    ("i test passano", {"type": "tests", "target": ""}),
    ("`make check` succeeds", {"type": "command", "command": "make check"}),
    ("command: cargo build", {"type": "command", "command": "cargo build"}),
    ("file dist/app.js exists", {"type": "file", "path": "dist/app.js"}),
    ("report.pdf exists", {"type": "file", "path": "report.pdf"}),
    ("the summary reads well", None),
    ("", None),
])
def test_checks_a_program_can_verify(text, check):
    assert goals.parse_check(text) == check


def test_budget_at_either_end_and_never_a_bare_number():
    assert goals.parse_budget("fix the parser 30m") == ("fix the parser", 1800, None)
    assert goals.parse_budget("2h budget 50k tokens fix 3 bugs") == ("fix 3 bugs", 7200, 50000)
    assert goals.parse_budget("fix 3 bugs") == ("fix 3 bugs", None, None)
    assert goals.parse_budget("write it 20ktok") == ("write it", None, 20000)


def test_command_forms():
    assert goals.parse_command("") == {"action": "status"}
    assert goals.parse_command("pause")["action"] == "pause"
    assert goals.parse_command("stop")["action"] == "stop"
    assert goals.parse_command("resume 30m") == {"action": "resume", "seconds": 1800, "tokens": None}
    started = goals.parse_command("make dates parse 45m 10k tokens until tests pass")
    assert started == {"action": "start", "objective": "make dates parse", "seconds": 2700, "tokens": 10000,
                       "until": "tests pass"}
    with pytest.raises(LoopError):
        goals.parse_command("30m until tests pass")
    with pytest.raises(LoopError):
        goals.parse_command("resume the work")


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #

@pytest.fixture()
def services(services):
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore

    services.scheduler = SchedulerService(services, TaskStore(services.database))
    return services


class Script:
    """The model's side of the turns: one answer per iteration (with its written tokens); each turn asks a permission."""

    def __init__(self, services, answers, tokens=0):
        self.services, self.answers, self.tokens, self.messages, self.permissions = services, list(answers), tokens, [], []

    async def __call__(self, request, conversation, emit):
        from engine.core import stream_events as ev

        self.messages.append((request.conversation_id, request.message, request.autonomous))
        allowed = await self.services.permissions.request(request.conversation_id, "run_shell", {"command": "ls"},
                                                          "Run ls", emit, force_ask=True)
        self.permissions.append(allowed)
        await emit(ev.message_start("m1", "fake"))
        if self.tokens:
            await emit(ev.activity({"output_tokens": self.tokens}))
        await emit(ev.token(self.answers.pop(0)))
        await emit(ev.done())


@pytest.fixture()
def running(services):
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)
    services.scheduler.attach_runner(runner)
    return services, runner


def _chat(services, user_id=None):
    return services.conversations.create_conversation(user_id=user_id)["id"]


def _iterate(services, task_id):
    task = services.scheduler.tasks.get(task_id)
    asyncio.run(services.scheduler._run_user_task(task))
    return services.scheduler.tasks.get(task_id)


def _exit_codes(monkeypatch, codes):
    """The command check's sandbox replaced: the given exit codes in order; the commands are recorded."""
    seen = []

    async def runner(command, root, timeout_s):
        seen.append(command)
        code = codes.pop(0)
        return code, "1 failed" if code else "all good", ""
    monkeypatch.setattr(goals, "command_runner", runner)
    return seen


# --------------------------------------------------------------------------- #
# Creation
# --------------------------------------------------------------------------- #

def test_creation_budget_and_one_goal_per_chat(services):
    chat = _chat(services)
    task = goals.create(services, None, chat, "fix it", "tests pass", None, None, restricted=False)
    goal = task["schedule"]["goal"]
    assert task["kind"] == "loop" and goals.is_goal(task) and task["schedule"]["deadline"] == ""
    assert goal == {"budget_seconds": int(services.settings.loops.goal_default_minutes * 60), "budget_tokens": 0,
                    "check": {"type": "tests", "target": ""}}
    with pytest.raises(LoopError):
        goals.create(services, None, chat, "another", "", None, None, restricted=False)
    other = goals.create(services, None, _chat(services), "big", "", 10 ** 7, 500, restricted=False)
    assert other["schedule"]["goal"]["budget_seconds"] == int(services.settings.loops.goal_max_minutes * 60)
    with pytest.raises(LoopError):                       # a network user's goal never runs commands on the computer
        goals.create(services, "u", _chat(services), "fix", "`make`", None, None, restricted=True)
    assert goals.create(services, "u", _chat(services), "fix", "it is done", None, None, restricted=True)


# --------------------------------------------------------------------------- #
# Iterations through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_the_verifier_decides_the_stop_not_the_model(running, monkeypatch):
    services, runner = running
    chat = _chat(services)
    seen = _exit_codes(monkeypatch, [1, 0])
    # The model claims success at once; the check disagrees; then it says "continue" while the check passes
    script = Script(services, ["done!\nLOOP: DONE", "still working\nLOOP: CONTINUE"], tokens=120)
    runner._run_turn = script
    task = goals.create(services, None, chat, "make the build pass", "`make check`", None, None, restricted=False)

    task = _iterate(services, task["id"])
    assert task["enabled"] and task["state"]["iteration"] == 1 and task["state"]["last_check"]["status"] == "failed"
    assert task["state"]["used_tokens"] == 120 and task["state"]["used_seconds"] >= 0
    conversation_id, message, autonomous = script.messages[0]
    assert conversation_id == chat and autonomous is True
    assert message.startswith("[Goal iteration 1 of") and "`make check` exits with code 0" in message
    assert "Last check: not run yet." in message and message.endswith("make the build pass")
    assert script.permissions == [False]                                   # unattended: denied
    assert "check failed" in task["last_status"] and "iteration 1" in task["last_status"]

    task = _iterate(services, task["id"])
    second = script.messages[1][1]
    assert "Goal iteration 2" in second and "Last check: failed (exit code 1)" in second and "1 failed" in second
    assert not task["enabled"] and task["state"]["outcome"] == goals.ACHIEVED and task["state"]["used_tokens"] == 240
    assert seen == ["make check", "make check"]
    note = services.scheduler.tasks.notifications(None)[0]
    assert note["conversation_id"] == chat and "verified after iteration 2; budget used:" in note["body"]
    assert note["body_key"].startswith("Goal reached:")


def test_free_text_condition_falls_back_to_the_models_word(running):
    services, runner = running
    runner._run_turn = Script(services, ["working\nLOOP: CONTINUE", "LOOP: DONE"])
    task = goals.create(services, None, _chat(services), "tidy the notes", "they read well", None, None, restricted=False)
    task = _iterate(services, task["id"])
    assert task["enabled"]
    floor = loops.floor_seconds(services, False)
    wait = (datetime.fromisoformat(task["next_run_at"]) - datetime.now().astimezone()).total_seconds()
    assert 0 < wait <= floor                                                # a goal keeps going at the floor pace
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["state"]["outcome"] == goals.ACHIEVED


def test_a_check_that_cannot_run_is_never_reached(running):
    services, runner = running
    runner._run_turn = Script(services, ["LOOP: DONE"])
    task = goals.create(services, None, _chat(services), "clean up", "`rm -rf build`", None, None, restricted=False)
    task = _iterate(services, task["id"])                  # destructive: screened out, not run
    assert not task["enabled"] and task["state"]["outcome"] == goals.NOT_VERIFIED
    assert task["state"]["last_check"]["status"] == goals.NOT_RUN


def test_tests_and_file_checks(running, monkeypatch):
    services, runner = running
    calls = []

    async def fake_tests(target, context, timeout_s):
        calls.append(target)
        return {"status": goals.PASSED, "exit_code": 0, "detail": "", "output": "3 passed"}
    monkeypatch.setattr(goals, "run_tests_check", fake_tests)
    runner._run_turn = Script(services, ["LOOP: CONTINUE", "LOOP: CONTINUE", "LOOP: CONTINUE"])
    task = goals.create(services, None, _chat(services), "fix", "tests pass in tests/unit", None, None, restricted=False)
    assert not _iterate(services, task["id"])["enabled"] and calls == ["tests/unit"]

    chat = _chat(services)
    task = goals.create(services, None, chat, "write the report", "file out/report.md exists", None, None,
                        restricted=False)
    task = _iterate(services, task["id"])
    assert task["enabled"] and task["state"]["last_check"]["status"] == goals.FAILED
    from engine.agents.recipes.runner import check_context
    workspace = check_context(services, services.conversations.get_conversation(chat), None, False).workspace
    (workspace / "out").mkdir()
    (workspace / "out" / "report.md").write_text("done", encoding="utf-8")
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["state"]["outcome"] == goals.ACHIEVED


def test_token_budget_runs_out_and_resume_adds_budget(running, monkeypatch):
    services, runner = running
    _exit_codes(monkeypatch, [1, 1, 0])
    script = Script(services, ["LOOP: CONTINUE"] * 3, tokens=80)
    runner._run_turn = script
    chat = _chat(services)
    task = goals.create(services, None, chat, "speed it up", "`make bench`", None, 150, restricted=False)
    task = _iterate(services, task["id"])
    assert task["enabled"] and task["state"]["used_tokens"] == 80
    task = _iterate(services, task["id"])                  # 160 of 150 tokens: paused, the turn was not cut
    assert not task["enabled"] and task["state"]["outcome"] == goals.BUDGET
    with pytest.raises(LoopError):
        goals.resume(services, None, chat)                 # nothing added: still used up
    task = goals.resume(services, None, chat, tokens=100)
    assert task["enabled"] and goals.budget_of(task) == (task["schedule"]["goal"]["budget_seconds"], 250)
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["state"]["outcome"] == goals.ACHIEVED and len(script.messages) == 3


def test_time_budget_used_up_ends_before_a_turn(running):
    services, runner = running
    script = Script(services, ["LOOP: CONTINUE"])
    runner._run_turn = script
    task = goals.create(services, None, _chat(services), "fix", "", 120, None, restricted=False)
    services.scheduler.tasks.set_state(task["id"], {"iteration": 3, "used_seconds": 130})
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["state"]["outcome"] == goals.BUDGET and not script.messages


def test_pause_and_resume_survive_an_engine_restart(running, isolated_settings, monkeypatch):
    services, runner = running
    _exit_codes(monkeypatch, [1])
    runner._run_turn = Script(services, ["LOOP: CONTINUE"], tokens=50)
    chat = _chat(services)
    task = goals.create(services, None, chat, "port the module", "`make test`", 3600, None, restricted=False)
    task = _iterate(services, task["id"])
    paused = goals.pause(services, runner, None, chat)
    assert not paused["enabled"] and paused["state"]["outcome"] == goals.PAUSED and paused["next_run_at"] is None
    assert services.scheduler.tasks.due(datetime.now().astimezone()) == []         # a paused goal never runs

    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore
    from engine.app.container import build_services
    restarted = build_services(isolated_settings)          # a new engine on the same data folder
    try:
        restarted.scheduler = SchedulerService(restarted, TaskStore(restarted.database))
        listed = goals.of_conversation(restarted, None, chat)
        assert len(listed) == 1 and listed[0]["state"]["iteration"] == 1 and listed[0]["state"]["used_tokens"] == 50
        resumed = goals.resume(restarted, None, chat, seconds=600)
        assert resumed["enabled"] and goals.budget_of(resumed)[0] == 4200 and resumed["state"]["iteration"] == 1
        stopped = goals.pause(restarted, None, None, chat, final=True)
        assert stopped["state"]["outcome"] == goals.STOPPED
        with pytest.raises(LoopError):
            goals.resume(restarted, None, chat)            # a stopped goal is not taken back by /goal resume
    finally:
        restarted.database.close()


def test_pause_during_an_iteration_keeps_the_count(running):
    services, runner = running
    chat = _chat(services)

    async def turn(request, conversation, emit):
        from engine.core import stream_events as ev
        goals.pause(services, runner, None, chat)          # the user types /goal pause meanwhile
        await emit(ev.token("LOOP: CONTINUE"))
        await emit(ev.done())
    runner._run_turn = turn
    task = goals.create(services, None, chat, "fix", "", None, None, restricted=False)
    task = _iterate(services, task["id"])
    assert not task["enabled"] and task["state"]["iteration"] == 1 and task["state"]["outcome"] == goals.PAUSED


def test_plain_loops_are_unchanged(running):
    services, runner = running
    script = Script(services, ["LOOP: DONE"])
    runner._run_turn = script
    task = loops.create(services, None, _chat(services), "ping", "pong", None, restricted=False)
    assert "goal" not in task["schedule"] and "goal" not in loops.public(task)
    assert task["description"].startswith("loop self-paced")
    task = _iterate(services, task["id"])
    assert script.messages[0][1].startswith("[Loop iteration 1 of") and task["last_status"] == "condition met"
    assert goals.of_conversation(services, None, task["conversation_id"]) == []


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

def _register(api, username):
    body = api.post("/api/auth/register", json={"username": username, "password": "secret1234-test-passphrase"}).json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_goal_route_is_per_user(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        _, boss = _register(local, "boss")
        _, member = _register(local, "member")
        mine = local.post("/api/conversations", json={}, headers=boss).json()["id"]
        theirs = local.post("/api/conversations", json={}, headers=member).json()["id"]
        started = local.post("/api/loops/goal", headers=boss,
                             json={"conversation_id": mine, "text": "fix the parser 30m until tests pass"})
        assert started.status_code == 200, started.text
        body = started.json()
        assert body["message_key"] and body["goal"]["goal"]["budget_seconds"] == 1800
        assert body["goal"]["goal"]["check"] == "the project's tests pass"
        assert local.post("/api/loops/goal", headers=boss,
                          json={"conversation_id": mine, "text": "again"}).status_code == 400   # one per chat
        status = local.post("/api/loops/goal", headers=boss, json={"conversation_id": mine, "text": ""}).json()
        assert status["goal"]["active"] and status["goal"]["goal"]["iteration"] == 0
        assert local.post("/api/loops/goal", headers=member, json={"conversation_id": mine, "text": ""}).status_code == 404
        assert local.post("/api/loops/goal", headers=member,
                          json={"conversation_id": mine, "text": "pause"}).status_code == 404
        paused = local.post("/api/loops/goal", headers=boss, json={"conversation_id": mine, "text": "pause"}).json()
        assert not paused["goal"]["active"]
        resumed = local.post("/api/loops/goal", headers=boss, json={"conversation_id": mine, "text": "resume"}).json()
        assert resumed["goal"]["active"]
        assert local.get(f"/api/loops?conversation_id={mine}", headers=boss).json()["loops"][0]["goal"]
        local.post("/api/loops/goal", headers=boss, json={"conversation_id": mine, "text": "stop"})
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        refused = lan.post("/api/loops/goal", headers=member,
                           json={"conversation_id": theirs, "text": "fix it until `make test`"})
        assert refused.status_code == 400                    # a network user's goal never runs commands
        assert lan.post("/api/loops/goal", headers=member,
                        json={"conversation_id": theirs, "text": "write a poem until it rhymes"}).status_code == 200
