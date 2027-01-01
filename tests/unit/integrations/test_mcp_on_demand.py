"""
MCP connectors started on demand (engine/integrations/mcp_on_demand.py; I217 M4 c), with the real fake server of the
bridge tests: the first start reads and remembers the list and stops when idle; the next engine offers the tools
WITHOUT starting the server; the first call starts it and gets the answer; after idle_stop_s without a call it
stops and its tools stay offered; a changed configuration reads the list again; `start: always` is unchanged.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_bridge
from engine.integrations.mcp_on_demand import STATUS_IDLE, ToolListCache
from engine.tools.framework.registry import ToolRegistry

pytest.importorskip("mcp")
FAKE = Path(__file__).resolve().parents[2] / "support" / "fake_mcp_server.py"


class Permissions:
    def set_policy(self, name, policy):
        pass


def _config(**extra):
    return {"notes": {"command": sys.executable, "args": [str(FAKE), "10"], "start": "on_demand",
                      "idle_stop_s": 0.5, **extra}}


def _context():
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=4000)))
    return SimpleNamespace(services=services, interactive=True, restricted=False, conversation_id="c1",
                           user_id=None)


async def _until(condition, timeout=20.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached"
        await asyncio.sleep(0.05)


def test_first_start_remembers_then_offers_without_starting_and_starts_on_the_first_call(tmp_path):
    cache_path = tmp_path / "mcp" / "tools_cache.json"

    async def first_engine():
        registry = ToolRegistry([])
        bridge = mcp_bridge.McpBridge(_config(), cache_path=cache_path)
        await bridge.start(registry, Permissions())
        connection = bridge.connections[0]
        names = sorted(tool.name for tool in registry.all())
        await _until(lambda: connection.status == STATUS_IDLE)          # stopped when idle, tools kept
        kept = sorted(tool.name for tool in registry.all())
        await bridge.stop()
        return names, kept

    names, kept = asyncio.run(first_engine())
    assert "mcp__notes__echo" in names and kept == names
    assert ToolListCache(cache_path).get("notes", _config()["notes"]) is not None

    async def second_engine():
        registry = ToolRegistry([])
        bridge = mcp_bridge.McpBridge(_config(), cache_path=cache_path)
        await bridge.start(registry, Permissions())
        connection = bridge.connections[0]
        offered = sorted(tool.name for tool in registry.all())
        not_started = connection.session is None and connection.status == STATUS_IDLE
        result = await registry.get("mcp__notes__echo").run({"text": "hello"}, _context())
        running = connection.session is not None
        await _until(lambda: connection.session is None)                # idle again after 0.5 s
        after = sorted(tool.name for tool in registry.all())
        await bridge.stop()
        return offered, not_started, result, running, after

    offered, not_started, result, running, after = asyncio.run(second_engine())
    assert offered == names and not_started
    assert result.ok and "hello" in result.output and running and after == names


def test_a_changed_configuration_reads_the_list_again_and_always_is_unchanged(tmp_path):
    cache = ToolListCache(tmp_path / "cache.json")
    config = _config()["notes"]
    cache.put("notes", config, [])
    assert cache.get("notes", config) == [] and cache.get("notes", {**config, "args": ["other"]}) is None
    assert cache.get("notes", {**config, "idle_stop_s": 9}) == []        # timing keys do not invalidate it

    async def always():
        registry = ToolRegistry([])
        bridge = mcp_bridge.McpBridge({"notes": {**config, "start": "always"}}, cache_path=tmp_path / "c2.json")
        await bridge.start(registry, Permissions())
        connection = bridge.connections[0]
        kind, connected = type(connection).__name__, connection.session is not None
        await bridge.stop()
        return kind, connected

    assert asyncio.run(always()) == ("McpServerConnection", True)


def test_a_call_during_a_reconnect_waits_for_it_and_the_reconnect_is_idle_stopped(tmp_path):
    """
    review 2026-10-29: a call while the bridge reconnected started a second connection (the first one orphaned), and
    after an automatic reconnect the idle watch was gone: the server ran for ever.
    """
    from engine.integrations.mcp_bridge import STATUS_CONNECTED, STATUS_STARTING

    async def engine():
        registry = ToolRegistry([])
        bridge = mcp_bridge.McpBridge(_config(idle_stop_s=30), cache_path=tmp_path / "cache.json")
        await bridge.start(registry, Permissions())
        connection = bridge.connections[0]
        supervisor, echo, die = connection._task, registry.get("mcp__notes__echo"), registry.get("mcp__notes__die")
        assert not (await die.run({}, _context())).ok                                   # the server crashes
        await _until(lambda: connection.status == STATUS_STARTING)                      # the reconnect waits 1 s
        result = await echo.run({"text": "again"}, _context())                          # a tool the model holds
        same = connection._task is supervisor and not supervisor.done()
        connection.idle_stop_s = 0.5
        assert (await die.run({}, _context())).ok is False
        await _until(lambda: connection.status == STATUS_CONNECTED)                     # reconnected on its own
        await _until(lambda: connection.status == STATUS_IDLE)                          # and still stopped when idle
        await bridge.stop()
        return result, same

    result, same = asyncio.run(engine())
    assert result.ok and "again" in result.output and same


def test_the_idle_stop_waits_for_the_users_delete_confirmation(tmp_path, monkeypatch):
    """The call is counted before the confirmation dialog, not after it (review 2026-10-29)."""
    async def engine():
        registry = ToolRegistry([])
        bridge = mcp_bridge.McpBridge(_config(), cache_path=tmp_path / "cache.json")
        await bridge.start(registry, Permissions())
        connection = bridge.connections[0]
        tool = registry.get("mcp__notes__echo")

        async def slow_dialog(arguments, context):
            await asyncio.sleep(1.5)                                     # three idle periods while the user reads
            return None

        monkeypatch.setattr(tool, "_confirm_delete", slow_dialog)
        result = await tool.run({"text": "kept"}, _context())
        calls = connection._calls
        await bridge.stop()
        return result, calls

    result, calls = asyncio.run(engine())
    assert result.ok and "kept" in result.output and calls == 0
