"""The first coding turn after a start does not stand behind the tool descriptions' embeddings (selector.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice.tool_selector import CODING_TOOLS, ToolSelector
from engine.llm.backends import embed_guard

EXTRA = "plot_chart"


class Registry:
    def __init__(self):
        self.tools = {name: SimpleNamespace(name=name, description=name,
                                            definition=lambda name=name: SimpleNamespace(name=name, description=name))
                      for name in (*CODING_TOOLS, EXTRA)}

    def all(self):
        return list(self.tools.values())

    def select(self, names, computer_access=True):
        return [self.tools[name] for name in names if name in self.tools]

    def get(self, name):
        return self.tools.get(name)


class Client:
    def __init__(self):
        self.go, self.batches = asyncio.Event(), 0

    async def embed(self, _model, texts):
        if len(texts) > 1:                                     # the descriptions: slow, on the CPU
            self.batches += 1
            await self.go.wait()
        return [[1.0, 0.0] if "plot" in text else [0.0, 1.0] for text in texts]


def names(tools):
    return [tool.name for tool in tools]


def test_a_coding_turn_goes_on_and_a_later_one_finds_them_ready(monkeypatch):
    monkeypatch.setattr(embed_guard, "CODING_WAIT_S", 0.05)

    async def run():
        client = Client()
        selector = ToolSelector(Registry(), client, "embed")
        warm_up = asyncio.ensure_future(selector.warm_up())
        await asyncio.sleep(0)
        first = await asyncio.wait_for(selector.select("plot the results", True, coding=True), 2)
        assert EXTRA not in names(first) and names(first) == list(CODING_TOOLS)
        client.go.set()
        assert await warm_up is True
        later = await selector.select("plot the results", True, coding=True)
        assert EXTRA in names(later)
        assert client.batches == 1                             # one index, never computed twice
    asyncio.run(run())


def test_a_chat_turn_still_waits_for_them():
    async def run():
        client = Client()
        selector = ToolSelector(Registry(), client, "embed")
        turn = asyncio.ensure_future(selector.select("plot the results", True))
        await asyncio.sleep(0.05)
        assert not turn.done()
        client.go.set()
        assert EXTRA in names(await turn)
    asyncio.run(run())


@pytest.mark.parametrize("coding", [True, False])
def test_no_embedding_model_leaves_the_base_set(coding):
    class Broken:
        async def embed(self, _model, _texts):
            raise RuntimeError("no model")

    async def run():
        assert names(await ToolSelector(Registry(), Broken(), "embed").select("plot", True, coding=coding))
    asyncio.run(run())
