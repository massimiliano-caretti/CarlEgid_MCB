"""
The shared terminal through the real ChatRunner (T44 + T41, multi-turn): turn 1 starts a development server in the
background with shell_session; the panel's state shows the local address it printed (the "Preview" button); the person
types a command into the chat's terminal (the shell_session permission path); turn 2's first model request carries
the note "[Terminal] the user ran: ..." once, and turn 3 does not get it again.
"""

from __future__ import annotations

import asyncio

from engine.agents.runs import user_terminal
from tests.unit.agents.chat.test_background_wake_turns import allowing, request, setup
from tests.unit.agents.chat.test_workflow_examples import call

SERVER = "echo '  VITE ready'; echo '  Local:   http://localhost:5173/'; sleep 60"
START = {"message": {"content": "", "tool_calls": [{"function": {"name": "shell_session", "arguments": {
    "action": "start", "name": "dev", "command": SERVER}}}]}, "done": True}


def user_texts(messages) -> list[str]:
    return [str(m.get("content") or "") for m in messages if m.get("role") == "user"]


def test_the_agent_s_next_step_sees_what_the_person_ran_in_the_terminal(services, tmp_path, monkeypatch):
    runner, fake, conversation, _ = setup(services, tmp_path, monkeypatch, wake=False)
    cid = conversation["id"]
    drain = allowing(services)

    async def scenario():
        fake.scripts = [START, {"message": {"content": "The dev server is starting."}, "done": True}]
        first = await drain(runner.stream_turn(request(conversation, "Start the dev server")))
        urls: list = []
        for _ in range(200):                                    # the server prints its address
            state = user_terminal.terminal_state(services, cid)
            urls = state["processes"][0]["urls"] if state["processes"] else []
            if urls:
                break
            await asyncio.sleep(0.025)
        events = []

        async def emit(event):
            events.append(event)

        typed = await user_terminal.run_user_command(services, services.conversations.get_conversation(cid), None,
                                                     "echo checked-by-hand; echo second line", emit)
        before = len(fake.calls)
        fake.scripts = [call("read_file", path="calc.py"), {"message": {"content": "I see your check."}, "done": True}]
        second = await drain(runner.stream_turn(request(conversation, "Did my check pass?")))
        second_calls = fake.calls[before:]
        fake.scripts = [{"message": {"content": "Fine."}, "done": True}]
        third = await drain(runner.stream_turn(request(conversation, "Thanks")))
        third_call = fake.calls[-1]
        await services.shells.close_conversation(cid)
        return first, urls, typed, second, second_calls, third, third_call

    first, urls, typed, second, second_calls, third, third_call = asyncio.run(scenario())
    for turn in (first, second, third):
        assert turn[-1]["type"] == "done" and not [e for e in turn if e["type"] == "error"]
    assert urls == ["http://localhost:5173/"]
    assert typed["ran"] is True and typed["exit_code"] == 0 and "checked-by-hand" in typed["output"]
    notes = [text for text in user_texts(second_calls[0]) if "[Terminal] the user ran:" in text]
    assert len(notes) == 1
    note = notes[0][notes[0].index("[Terminal]"):]
    assert note.startswith("[Terminal] the user ran: echo checked-by-hand; echo second line in ")
    assert note.endswith("(exit 0, last lines: checked-by-hand | second line)")
    assert sum("[Terminal] the user ran:" in text for text in user_texts(third_call)) <= 1     # history, never a new note
    assert not services.shells.take_user_runs(cid)
