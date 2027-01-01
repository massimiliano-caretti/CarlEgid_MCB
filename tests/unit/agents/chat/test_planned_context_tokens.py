"""PERF-2: the turn's planned context serialises the tool definitions once (same result as computing them twice)."""

import asyncio
from types import SimpleNamespace

from engine.agents.chat.turn_context import TurnContextMixin
from engine.agents.loop.agent_loop import required_context
from engine.agents.prompts.prompts import PromptParts
from engine.llm.context.context_builder import estimate_text_tokens, reply_reserve


class _Tool:
    def __init__(self, name: str, calls: list):
        self.name, self._calls = name, calls

    def schema(self) -> dict:
        self._calls.append(self.name)
        return {"type": "function", "function": {"name": self.name, "description": "d " * 40,
                                                 "parameters": {"type": "object", "properties": {}}}}


class _Planner:
    def __init__(self):
        self.min_ctx = None

    async def options_for(self, model, window, min_ctx):
        self.min_ctx = min_ctx
        return {"num_ctx": 16384}


def _runner(planner):
    runner = TurnContextMixin.__new__(TurnContextMixin)
    runner._services = SimpleNamespace(memory_planner=planner,
                                       context_builder=SimpleNamespace(context_window=lambda model: 32768))
    return runner


def test_the_definitions_are_serialised_once_and_the_plan_is_unchanged():
    calls: list = []
    tools = [_Tool(f"t{i}", calls) for i in range(5)]
    model = SimpleNamespace(has_tools=True, name="m")
    parts = PromptParts(stable="system " * 200, dynamic="note " * 30)
    planner = _Planner()
    num_ctx, reserved = asyncio.run(_runner(planner)._planned_context(model, parts, tools, reply_tokens=3000))
    assert calls == [f"t{i}" for i in range(5)]                     # one serialisation per tool, not two
    tools_tokens = TurnContextMixin._tools_tokens(model, tools)
    assert planner.min_ctx == required_context(estimate_text_tokens(parts.stable) + tools_tokens
                                               + estimate_text_tokens(parts.dynamic), reply_tokens=3000)
    extra = max(0, reply_reserve(16384, 3000) - reply_reserve(16384))
    assert (num_ctx, reserved) == (16384, estimate_text_tokens(parts.dynamic) + tools_tokens + extra)


def test_without_tools_support_nothing_is_serialised():
    calls: list = []
    model = SimpleNamespace(has_tools=False, name="m")
    planner = _Planner()
    asyncio.run(_runner(planner)._planned_context(model, PromptParts(stable="s", dynamic=""), [_Tool("a", calls)]))
    assert calls == []
