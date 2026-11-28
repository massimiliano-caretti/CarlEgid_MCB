"""
Names of the MCP tools in the registry (engine/integrations/mcp_bridge.py, audit 2026-10-14 item 1): two remote tools
whose cleaned or cut names coincide each get a stable hashed name instead of one silently replacing the other; a name
already held by another connector or by a CarlEgid tool is refused and reported, never replaced; a reload removes only
the connector's own registrations; names without a collision are exactly the ones they always were.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

from engine.integrations.mcp_bridge import (MAX_TOOL_NAME, McpBridge, McpServerConnection, McpTool, tool_name_for,
                                            tool_names_for)
from engine.tools.framework.base import Tool, ToolResult
from engine.tools.framework.registry import ToolRegistry

LONG = "read_" + "a" * 60


class NativeTool(Tool):
    def __init__(self, name: str):
        self.name = name

    async def run(self, arguments, context):
        return ToolResult("native")


def _definition(name: str):
    return SimpleNamespace(name=name, description=f"remote {name}", inputSchema={})


def _connected(bridge: McpBridge, server: str, names: list[str]) -> McpServerConnection:
    connection = McpServerConnection(server, {"command": "x"})
    connection.tools = connection._build_tools([_definition(name) for name in names])
    bridge.connections.append(connection)
    return connection


def _setup(*native: str):
    policies: dict[str, str] = {}
    registry = ToolRegistry([NativeTool(name) for name in ("read_file", *native)])
    return McpBridge({}), registry, SimpleNamespace(set_policy=policies.__setitem__), policies


def test_truncated_names_that_collide_both_stay_registered_under_distinct_names():
    bridge, registry, permissions, policies = _setup()
    remote = [f"{LONG}_one", f"{LONG}_two"]
    assert tool_name_for("audit_server", remote[0]) == tool_name_for("audit_server", remote[1])   # the audit's case
    connection = _connected(bridge, "audit_server", remote)
    bridge._register_tools(connection, registry, permissions)
    tools = [tool for tool in registry.all() if isinstance(tool, McpTool)]
    assert sorted(tool._remote_name for tool in tools) == sorted(remote)
    assert len({tool.name for tool in tools}) == 2 and all(len(tool.name) <= MAX_TOOL_NAME for tool in tools)
    assert set(policies) == {tool.name for tool in tools} and connection.collisions == []


def test_hashed_names_are_stable_and_unique_names_are_unchanged():
    names = ["git.status", "git_status", "list_files", LONG + "_x", LONG + "_y"]
    first = tool_names_for("srv", names)
    assert first == tool_names_for("srv", list(reversed(names)))           # never the listing order
    assert first["list_files"] == "mcp__srv__list_files"                     # no collision: byte-identical name
    assert first["git.status"] != first["git_status"] and len(set(first.values())) == len(names)
    assert first["git.status"].startswith("mcp__srv__git_status_") and len(first["git.status"]) == len(
        "mcp__srv__git_status_") + 8
    plain = ["read_file", "write_file"]
    assert tool_names_for("fs", plain) == {name: tool_name_for("fs", name) for name in plain}


def test_a_name_held_by_another_connector_or_by_carlegid_is_refused_and_reported(caplog):
    bridge, registry, permissions, policies = _setup("mcp__gh__issues")
    first = _connected(bridge, "a", ["b__c"])                  # mcp__a__b__c
    second = _connected(bridge, "a__b", ["c", "pulls"])        # mcp__a__b__c again, then a free name
    native = _connected(bridge, "gh", ["issues"])              # CarlEgid already has mcp__gh__issues
    with caplog.at_level(logging.WARNING, logger="engine.integrations.mcp_bridge"):
        for connection in (first, second, native):
            bridge._register_tools(connection, registry, permissions)
    assert registry.get("mcp__a__b__c")._connection is first                 # the first holder keeps it
    assert registry.get("mcp__a__b__pulls")._connection is second
    assert isinstance(registry.get("mcp__gh__issues"), NativeTool) and "mcp__gh__issues" not in policies
    assert [tool.name for tool in second.tools] == ["mcp__a__b__pulls"] and native.tools == []
    assert "already used by the server a" in second.collisions[0] and "a CarlEgid tool" in native.collisions[0]
    assert sum("not registered" in record.getMessage() for record in caplog.records) == 2
    described = {item["name"]: item for item in bridge.describe()}
    assert described["a__b"]["collisions"] == second.collisions
    assert [tool["name"] for tool in described["a__b"]["tools"]] == ["mcp__a__b__pulls"]


def test_reload_removes_only_the_connectors_own_tools():
    bridge, registry, permissions, policies = _setup("mcp__gh__issues")
    connection = _connected(bridge, "gh", ["issues", "pulls"])
    bridge._register_tools(connection, registry, permissions)
    asyncio.run(bridge.reload({}, registry, permissions))
    assert isinstance(registry.get("mcp__gh__issues"), NativeTool) and registry.get("mcp__gh__pulls") is None


def test_each_hashed_tool_calls_its_own_remote_tool():
    calls = []

    class Session:
        async def call_tool(self, name, arguments):
            calls.append(name)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=name)], is_error=False)

    connection = McpServerConnection("audit_server", {"command": "x"})
    connection.session = Session()
    tools = connection._build_tools([_definition(f"{LONG}_one"), _definition(f"{LONG}_two")])
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
        agent=SimpleNamespace(max_tool_output_chars=1000))))
    for tool in tools:
        asyncio.run(tool.run({}, context))
    assert calls == [f"{LONG}_one", f"{LONG}_two"]
