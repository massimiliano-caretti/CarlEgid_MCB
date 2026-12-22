"""
A finished background task wakes its idle chat, through the real ChatRunner (T17, multi-turn): turn 1 starts a
background command with shell_session and ends; the command exits; turn 2 starts by itself on the engine note (exit
code, last lines, output path) with a "background_task" card on its message, answers and ends (the person is told:
background_done); turn 3, written by the person, works and sees the history of both. With agent.background_wake off
nothing starts after turn 1 and the next turn's step note tells the model, as before.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat import background_wake as bw
from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model
from tests.support.reliability_chat import drain as drain_events

# 3 s: the first turn (two scripted steps) must end before the build does, also on a loaded machine (with 0.3 s the
# build ended inside the first turn under load, its step note told the model and no wake was left to test)
COMMAND = "sleep 3; echo 'compiling'; echo 'error: missing header foo.h'; exit 3"
START = {"message": {"content": "", "tool_calls": [{"function": {"name": "shell_session", "arguments": {
    "action": "start", "name": "build", "command": COMMAND}}}]}, "done": True}


def setup(services, tmp_path, monkeypatch, wake=True):
    monkeypatch.setattr(bw, "DEBOUNCE_S", 0.05)
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.background_wake = wake
    services.settings.agent.think_tool = "off"

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("shell_session", "read_file")]

    services.tool_selector.select = select
    told = []
    runner.attention.needs_user = lambda moment, cid, user, body, **flags: told.append((moment, cid, body))
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    return runner, fake, conversation, told


def allowing(services):
    """The turns' stream, every permission dialog answered "allow" (the person approves the background command)."""
    async def drain(stream):
        return await drain_events(stream, lambda event: services.permissions.resolve(event["request_id"], "allow_once"))
    return drain


def request(conversation, message):
    from engine.agents.chat.runner import ChatTurnRequest

    return ChatTurnRequest(conversation_id=conversation["id"], message=message, model=MODEL, language="en",
                           verification="off")


async def idle(services, runner, conversation, seconds=20.0):
    """Waits for the background task to end and for every woken turn to be over."""
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        pending = list(runner.links._tasks)
        ended = not any(task.running for task in services.background_tasks.tasks(conversation["id"]))
        if ended and not pending and not runner.is_busy(conversation["id"]) and not runner.background_wake._timers:
            await asyncio.sleep(bw.DEBOUNCE_S * 2)
            if not runner.links._tasks and not runner.background_wake._timers:
                return
        await asyncio.sleep(0.05)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


def contents(messages):
    return [str(m.get("content") or "") for m in messages]


def test_a_finished_background_command_starts_the_next_turn_by_itself(services, tmp_path, monkeypatch):
    runner, fake, conversation, told = setup(services, tmp_path, monkeypatch)
    cid = conversation["id"]
    drain = allowing(services)

    async def scenario():
        fake.scripts = [START,
                        {"message": {"content": "The build runs in the background."}, "done": True}]
        first = await drain(runner.stream_turn(request(conversation, "Build the project in the background")))
        calls_after_first = len(fake.calls)
        fake.scripts = [{"message": {"content": "The build failed: foo.h is missing."}, "done": True},
                        {"message": {"content": "The build failed: foo.h is missing."}, "done": True}]
        await idle(services, runner, conversation)
        woken = fake.calls[calls_after_first:]
        fake.scripts = [{"message": {"content": "You are welcome."}, "done": True},
                        {"message": {"content": "You are welcome."}, "done": True}]
        third = await drain(runner.stream_turn(request(conversation, "Thanks, I will add it")))
        return first, woken, fake.calls[-1], third

    first, woken, third_call, third = asyncio.run(scenario())
    assert first[-1]["type"] == "done" and not [e for e in first if e["type"] == "error"]
    assert woken                                                        # turn 2 ran, on the note
    notes = [str(m.get("content")) for m in woken[0] if m.get("role") == "user"
             and str(m.get("content")).split("] ", 1)[-1].startswith("[Background task finished]")]   # after the stamp
    assert len(notes) == 1
    note = notes[0][notes[0].index("[Background task finished]"):]
    assert note.startswith("[Background task finished] 'build' (sleep 3;") and "exit 3; last lines:" in note
    assert "error: missing header foo.h" in note and "full output: " in note and "build.log" in note
    assert not any("[Background process]" in text for call in woken for text in contents(call))   # told once
    messages = services.conversations.list_messages(cid)
    users = [m for m in messages if m["role"] == "user"]
    assert [a.get("kind") for a in users[1]["attachments"]] == ["background_task"]
    card = users[1]["attachments"][0]
    assert card["tasks"][0]["label"] == "build" and card["tasks"][0]["exit_code"] == 3
    assert "The build failed: foo.h is missing." in contents(messages)
    assert [moment for moment, _, _ in told] == ["permission", "background_done"]   # turn 1 asked; turn 2 ended
    # turn 3, by the person: it works and its request carries the woken turn in the history
    assert third[-1]["type"] == "done" and not [e for e in third if e["type"] == "error"]
    assert any("] [Background task finished] 'build'" in text for text in contents(third_call))   # after its stamp
    assert contents(services.conversations.list_messages(cid))[-1] == "You are welcome."
    task = services.background_tasks.tasks(cid)[0]
    assert task.status == "failed" and task.noticed


def test_off_starts_nothing_and_the_next_turn_gets_the_step_note(services, tmp_path, monkeypatch):
    runner, fake, conversation, told = setup(services, tmp_path, monkeypatch, wake=False)
    drain = allowing(services)


    async def scenario():
        fake.scripts = [START,
                        {"message": {"content": "The build runs in the background."}, "done": True}]
        await drain(runner.stream_turn(request(conversation, "Build the project in the background")))
        calls_after_first = len(fake.calls)
        await idle(services, runner, conversation)
        idle_calls = len(fake.calls) - calls_after_first
        fake.scripts = [call("read_file", path="calc.py"), {"message": {"content": "Read."}, "done": True}]
        await drain(runner.stream_turn(request(conversation, "Read calc.py")))
        return idle_calls, fake.calls[calls_after_first:]

    idle_calls, later = asyncio.run(scenario())
    assert idle_calls == 0 and "background_done" not in [moment for moment, _, _ in told]
    users = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "user"]
    assert len(users) == 2                                                          # two turns only
    notes = [str(m.get("content")) for m in later[-1] if str(m.get("content")).startswith("[Background process]")]
    assert len(notes) == 1 and "exited with code 3" in notes[0]
