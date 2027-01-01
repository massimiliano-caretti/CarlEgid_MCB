"""
A streaming watch through the real ChatRunner (T18, multi-turn): turn 1 starts a server in the background with
shell_session, watches its output until "ready", keeps working (read_file) while the server boots, and the next step's
request carries the step note with the ready line, once; the watch ended with it, so nothing wakes the chat after the
turn. Turn 2, written by the person, works and sees the history. The server prints its ready line only after a delay,
the model "thinks" longer than that on the read_file step (a delayed answer of the scripted model).
"""

from __future__ import annotations

import asyncio

from engine.agents.runs import background_registry as br
from engine.agents.runs import output_watch as ow
from tests.unit.agents.chat.test_background_wake_turns import allowing, contents, request, setup
from tests.unit.agents.chat.test_workflow_examples import call

SERVER = "sleep 0.3; echo 'compiling assets'; echo 'Server ready on http://127.0.0.1:8000'; sleep 60"


def shell(**arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "shell_session", "arguments": arguments}}]},
            "done": True}


def slowed(services, fake):
    """The scripted model answers a script entry with "_delay" after that many seconds."""
    original = fake.chat_stream

    def chat_stream(*args, **kwargs):
        stream = original(*args, **kwargs)

        async def answer():
            async for chunk in stream:
                delay = chunk.pop("_delay", 0)
                if delay:
                    await asyncio.sleep(delay)
                yield chunk
        return answer()
    services.ollama.chat_stream = chat_stream


def test_a_server_watched_until_ready_reports_the_line_at_the_next_step(services, tmp_path, monkeypatch):
    monkeypatch.setattr(ow, "FIRST_DELAY_S", 0.02)
    monkeypatch.setattr(ow, "MAX_DELAY_S", 0.1)
    runner, fake, conversation, told = setup(services, tmp_path, monkeypatch)
    slowed(services, fake)
    cid = conversation["id"]
    drain = allowing(services)

    async def scenario():
        fake.scripts = [shell(action="start", name="server", command=SERVER),
                        shell(action="watch", name="server", until="ready"),
                        {**call("read_file", path="calc.py"), "_delay": 2.0},
                        {"message": {"content": "The server is ready on port 8000."}, "done": True}]
        first = await drain(runner.stream_turn(request(conversation, "Start the dev server and tell me when it is up")))
        turn_one = list(fake.calls)
        await asyncio.sleep(0.5)                                # a wake would come now: none must
        calls_after_first = len(fake.calls)
        fake.scripts = [{"message": {"content": "It stays up."}, "done": True}]
        second = await drain(runner.stream_turn(request(conversation, "Thanks")))
        tasks = services.background_tasks.tasks(cid)
        await services.shells.close_conversation(cid)
        return first, turn_one, calls_after_first, fake.calls[calls_after_first:], second, tasks

    first, turn_one, calls_after_first, later, second, tasks = asyncio.run(scenario())
    assert first[-1]["type"] == "done" and not [e for e in first if e["type"] == "error"]
    watch_results = [text for text in contents(turn_one[-1]) if "Watching the output of 'server'" in text]
    assert watch_results                                        # the watch call returned at once
    noted = [i for i, messages in enumerate(turn_one)
             if any("[Watch] 'watch:server'" in text for text in contents(messages))]
    assert noted, "no request carried the watch note"
    note = next(text for text in contents(turn_one[noted[0]]) if "[Watch] 'watch:server'" in text)
    assert "[Watch] 'watch:server' (until /ready/): 1 new matching line: Server ready on http://127.0.0.1:8000; " \
           "Watch ended: the until pattern matched." in note and "compiling assets" not in note
    # the note came after the read_file call (the model kept working), at the step boundary after it
    assert any("read_file" in str(m.get("tool_calls") or "")
               for m in turn_one[noted[0]] if m.get("role") == "assistant")
    assert sum(text.count("[Watch] 'watch:server'") for text in contents(turn_one[-1])) == 1     # told once
    assert calls_after_first == len(turn_one)                    # nothing woke the chat after turn 1
    assert "background_done" not in [moment for moment, _, _ in told]
    watch = next(task for task in tasks if task.kind == br.KIND_WATCH)
    assert watch.status == br.EXITED and watch.label == "watch:server"
    assert any(task.kind == br.KIND_SHELL and task.label == "server" for task in tasks)
    # turn 2, by the person: it works, its request carries turn 1's answer
    assert second[-1]["type"] == "done" and not [e for e in second if e["type"] == "error"]
    assert "The server is ready on port 8000." in contents(later[-1])
    assert contents(services.conversations.list_messages(cid))[-1] == "It stays up."
