"""
I218 P1-1: a Stop (or a second Stop, a chat delete, the shutdown, an API client's disconnect) that arrives while a turn
is already in its cleanup (engine/agents/chat/turn_phases/cleanup.py) must not cut the cleanup short: before the fix
the cancellation landed in one of its awaits and the turn slot was never released (the next turns queued forever
once server.max_parallel_turns slots had leaked).

Through the real ChatRunner with a scripted model: the cleanup is held at its first await, then the turn is stopped
(once, then twice); the slot count, the "done" event and the turn's end are checked.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.unit.agents.chat.test_agents_turns import new_chat, setup


def _slots(runner) -> int:
    return runner._turn_slots._value


@pytest.mark.parametrize("stops", [1, 2])
def test_a_stop_during_the_cleanup_never_leaks_the_turn_slot(services, tmp_path, monkeypatch, stops):
    from engine.agents.chat.runner import ChatTurnRequest

    project, runner, fake, _ = setup(services, tmp_path, monkeypatch)
    conversation = new_chat(services, project)
    free = _slots(runner)
    fake.scripts = [{"message": {"content": "Done."}, "done": True}]
    in_cleanup, go_on = asyncio.Event(), asyncio.Event()
    release_model = runner._release_model

    async def held_release(ticket):                      # the cleanup's first await: the window of the bug
        in_cleanup.set()
        await go_on.wait()
        await release_model(ticket)

    monkeypatch.setattr(runner, "_release_model", held_release)

    async def scenario():
        events = []

        async def listen():
            async for sse in runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="hi",
                                                                model=MODEL, language="en", verification="light")):
                events.append(sse)

        listener = asyncio.create_task(listen())
        await asyncio.wait_for(in_cleanup.wait(), 10)
        task = runner._active[conversation["id"]]
        for _ in range(stops):
            runner.stop(conversation["id"])
            await asyncio.sleep(0)
        go_on.set()
        await asyncio.wait_for(listener, 10)
        await asyncio.wait({task}, timeout=10)
        return events, task

    events, task = asyncio.run(scenario())
    assert task.done()
    assert _slots(runner) == free                         # the slot came back
    assert any('"type": "done"' in sse or '"done"' in sse for sse in events)


from tests.unit.agents.chat.test_workflow_examples import MODEL  # noqa: E402
