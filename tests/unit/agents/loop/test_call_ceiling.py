"""L6.1b (owner 2026-11-12): one tool call of a turn is stopped past agent.tool_call_ceiling_s."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import call_ceiling
from engine.tools.framework.base import ToolResult


class Slow:
    def __init__(self, name, seconds):
        self.name, self.seconds = name, seconds

    async def run(self, arguments, context):
        await asyncio.sleep(self.seconds)
        return ToolResult("done")


def loop_with(**agent):
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**agent))), _ctx=None)


def test_a_hanging_call_is_stopped_and_the_model_reads_it_timed_out():
    result = asyncio.run(call_ceiling.bounded(loop_with(tool_call_ceiling_s=0.05), Slow("fetch_webpage", 5), {"arguments": {}}))
    assert not result.ok and "timed out" in result.output and "fetch_webpage" in result.output


def test_a_call_within_the_ceiling_and_the_switch_off():
    fast = asyncio.run(call_ceiling.bounded(loop_with(tool_call_ceiling_s=5), Slow("web_search", 0.01), {"arguments": {}}))
    off = asyncio.run(call_ceiling.bounded(loop_with(tool_call_ceiling_s=0), Slow("web_search", 0.05), {"arguments": {}}))
    assert fast.ok and off.ok


def test_long_tools_the_exempt_list_and_an_asked_time():
    agent = SimpleNamespace(tool_call_ceiling_s=600)
    for name in ("run_shell", "delegate_task", "generate_video", "ml_train", "install_package"):
        assert call_ceiling.ceiling_for(SimpleNamespace(name=name), {}, agent) is None, name
    tool = SimpleNamespace(name="fetch_webpage")
    assert call_ceiling.ceiling_for(tool, {}, agent) == 600
    assert call_ceiling.ceiling_for(tool, {"timeout": 1200}, agent) == 1230          # what the call asked, plus a margin
    assert call_ceiling.ceiling_for(tool, {"timeout": 10, "seconds": True}, agent) == 600
    assert call_ceiling.ceiling_for(tool, {}, SimpleNamespace()) == call_ceiling.DEFAULT_CEILING_S



def test_every_name_of_the_long_list_is_a_tool_of_the_engine():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[4] / "engine"
    names = set()
    for path in root.rglob("*.py"):
        names |= set(re.findall(r'^    name(?:: str)? = "([a-z0-9_]+)"', path.read_text("utf-8", "replace"), re.M))
    assert not call_ceiling.LONG_BY_NATURE - names, sorted(call_ceiling.LONG_BY_NATURE - names)
