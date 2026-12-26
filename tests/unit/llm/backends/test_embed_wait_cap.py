"""A coding turn waits a short time for its request's embedding (agent.coding_embed_wait_cap, embed_guard.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.chat.turn_context import TurnContextMixin
from engine.llm.backends.embed_guard import EmbedGuard


class Client:
    def __init__(self, seconds, error=None):
        self.embed_guard, self.seconds, self.error, self.stored = EmbedGuard(), seconds, error, False

    async def embed(self, _model, _texts):
        await asyncio.sleep(self.seconds)
        if self.error:
            raise self.error
        self.stored = True


def runner(client):
    made = object.__new__(TurnContextMixin)
    made._services = SimpleNamespace(ollama=client, tool_selector=object(), knowledge=None,
                                     settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="bge-m3")))
    return made


def test_a_slow_embedding_goes_on_behind_the_turn_and_short_lookups_do_not_queue():
    async def run():
        client = Client(0.2)
        await runner(client)._embed_turn_text("fix the parser", wait_s=0.02)
        assert not client.stored and client.embed_guard.paused(["fix the parser"])
        assert not client.embed_guard.paused(["text"] * 20)          # an indexing batch keeps its own time
        await asyncio.sleep(0.3)
        assert client.stored and not client.embed_guard.paused(["fix the parser"])
    asyncio.run(run())


def test_a_fast_one_is_used_and_without_the_cap_the_turn_waits():
    async def run():
        fast, slow = Client(0), Client(0.1)
        await runner(fast)._embed_turn_text("fix the parser", wait_s=1)
        await runner(slow)._embed_turn_text("fix the parser")
        assert fast.stored and slow.stored and not fast.embed_guard.paused(["x"]) and not slow.embed_guard.paused(["x"])
    asyncio.run(run())


@pytest.mark.parametrize("seconds", [0, 0.05])
def test_an_error_never_reaches_the_turn_before_or_after_the_cap(seconds):
    async def run():
        failures = []
        asyncio.get_running_loop().set_exception_handler(lambda _loop, context: failures.append(context))
        client = Client(seconds, RuntimeError("no model"))
        await runner(client)._embed_turn_text("fix the parser", wait_s=0.02)
        await asyncio.sleep(0.1)
        assert not client.embed_guard.paused(["x"]) and failures == []
    asyncio.run(run())


def test_stop_during_the_wait_stops_the_request_too():
    async def run():
        client = Client(0.1)
        turn = asyncio.create_task(runner(client)._embed_turn_text("fix the parser", wait_s=5))
        await asyncio.sleep(0.02)
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn
        await asyncio.sleep(0.15)
        assert not client.stored
    asyncio.run(run())
