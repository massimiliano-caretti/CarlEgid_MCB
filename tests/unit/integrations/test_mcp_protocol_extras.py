"""
MCP client extras (MCP-W, 2026-10-24): measured quality per connector, progress of long calls, resources and prompts.
"""

from __future__ import annotations

import asyncio
import types

from engine.integrations import mcp_stats
from engine.integrations.mcp_remote_tool import progress_reporter
from engine.tools.web.mcp_resources import McpResourcesTool


def test_quality_per_connector_is_measured_and_saved(tmp_path):
    mcp_stats.configure(tmp_path)
    mcp_stats.forget()
    for seconds, ok in ((0.1, True), (0.2, True), (0.3, False), (2.0, True)):
        mcp_stats.record("parallel", seconds, ok)
    mcp_stats.record("parallel", 300, False, timeout=True)
    view = mcp_stats.summary("parallel")
    assert view["calls"] == 5 and view["failures"] == 2 and view["timeouts"] == 1 and view["failure_rate"] == 0.4
    assert view["median_ms"] == 300 and view["p95_ms"] == 2000 and mcp_stats.summary("other") is None
    mcp_stats._save()
    mcp_stats._stats.clear()
    mcp_stats._state["loaded"] = False
    assert mcp_stats.summary("parallel")["calls"] == 5                       # read back from data/mcp/stats.json
    mcp_stats.forget()


def test_progress_becomes_a_status_line_at_most_once_a_second(monkeypatch):
    lines = []

    async def status(text):
        lines.append(text)

    clock = iter([10.0, 10.2, 11.5])
    report = progress_reporter(types.SimpleNamespace(status=status), "maps", clock=lambda: next(clock))
    asyncio.run(report(40, 100, "routing"))
    asyncio.run(report(50, 100, None))                                         # 0.2 s later: skipped
    asyncio.run(report(3, None, None))
    assert lines == ["maps: 40% - routing", "maps: 3"]


class FakeSession:
    async def list_resources(self, params=None):
        if getattr(params, "cursor", None) == "page2":                         # the second page of a paginated list
            return types.SimpleNamespace(resources=[types.SimpleNamespace(uri="file:///notes", name="notes",
                                                                          description="more")], next_cursor=None)
        return types.SimpleNamespace(resources=[types.SimpleNamespace(uri="file:///readme", name="readme", description="docs")],
                                     next_cursor="page2")

    async def list_resource_templates(self, params=None):
        return types.SimpleNamespace(resource_templates=[types.SimpleNamespace(uri_template="file:///{path}", name="file",
                                                                               description="any file")])

    async def read_resource(self, uri):
        return types.SimpleNamespace(contents=[types.SimpleNamespace(text="hello", blob=None),
                                               types.SimpleNamespace(text=None, blob="AAAA", mime_type="image/png")])

    async def list_prompts(self, params=None):
        raise RuntimeError("Method not found")

    async def get_prompt(self, name, arguments):
        return types.SimpleNamespace(messages=[types.SimpleNamespace(role="user", content=types.SimpleNamespace(text=f"{name} {arguments}"))])


def test_resources_and_prompts_of_a_connector(services, tmp_path):
    connection = types.SimpleNamespace(name="docs", config={"command": "x"}, session=FakeSession())
    services.mcp = types.SimpleNamespace(connections=[connection])

    async def emit(event):
        pass

    from engine.tools.framework.base import ToolContext

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)
    run = lambda arguments: asyncio.run(McpResourcesTool().run(arguments, context))     # noqa: E731
    listed = run({"server": "docs", "action": "list_resources"}).output
    assert "file:///readme readme: docs" in listed and "file:///notes notes: more" in listed     # both pages
    assert "file:///{path} file: any file" in run({"server": "docs", "action": "list_resource_templates"}).output
    read = run({"server": "docs", "action": "read_resource", "uri": "file:///readme"}).output
    assert "hello" in read and "[binary image/png ~3 bytes]" in read
    refused = run({"server": "docs", "action": "list_prompts"})
    assert not refused.ok and "Method not found" in refused.output
    assert "summary {'lang': 'it'}" in run({"server": "docs", "action": "get_prompt", "prompt": "summary",
                                             "arguments": {"lang": "it"}}).output
    assert not run({"server": "nope", "action": "list_resources"}).ok


def test_resources_of_another_chats_server_are_refused_like_its_tools(services):
    connection = types.SimpleNamespace(name="docs", config={"command": "x", "chat_id": "other"}, session=FakeSession())
    services.mcp = types.SimpleNamespace(connections=[connection])

    async def emit(event):
        pass

    from engine.tools.framework.base import ToolContext

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)
    refused = asyncio.run(McpResourcesTool().run({"server": "docs", "action": "list_resources"}, context))
    assert not refused.ok and "another chat" in refused.output


def test_a_result_against_the_output_schema_is_the_tools_fault_not_a_dead_server(services):
    from engine.integrations import mcp_breaker as B
    from engine.integrations.mcp_remote_tool import McpTool, schema_violation
    from engine.tools.framework.base import ToolContext

    assert schema_violation(RuntimeError("Invalid structured content returned by tool route: bad"))
    assert schema_violation(RuntimeError("Tool route has an output schema but did not return structured content"))
    assert not schema_violation(ConnectionError("connection reset"))
    B.forget()

    class Rejected:
        async def call_tool(self, name, arguments, **extra):
            raise RuntimeError(f"Invalid structured content returned by tool {name}: 'km' is a required property")

    connection = types.SimpleNamespace(name="maps", config={"url": "https://maps.example/mcp"}, session=Rejected())
    tool = McpTool(connection, types.SimpleNamespace(name="route", description="Route", inputSchema={}))

    async def emit(event):
        pass

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)
    for _ in range(3):
        result = asyncio.run(tool.run({}, context))
        assert not result.ok and "Invalid structured content" in result.output
    assert B.state("maps") == B.CLOSED                                       # still called: the server answers
    B.forget()
