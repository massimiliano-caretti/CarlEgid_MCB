"""
find_tools as the on-demand detail of an operation catalogue (agent.tool_operation_help, engine/tools/framework/
operations.py): "<tool> <operation>" returns that operation's full argument schema and enables the tool; off = the
plain search, and the find_tools description is the class's own.
"""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.operations import OperationSpec, operations_input_schema
from engine.tools.framework.tool_variants import sync_tool_variants
from engine.tools.orchestration.turn_control import FindToolsTool


class CatalogueTool(Tool):
    name = "zz_catalogue_tool"
    description = "Computes zz things."
    read_only = True
    operations = {"area": OperationSpec("Area of a rectangle", {
        "type": "object", "properties": {"w": {"type": "number", "description": "width, m"}}, "required": ["w"]})}
    input_schema = operations_input_schema(operations, tool_name="zz_catalogue_tool")

    async def run(self, arguments, context):
        return ToolResult("ok")


def _context(services) -> ToolContext:
    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       active_tools=["find_tools"])


def test_tool_and_operation_return_the_full_arguments(services, monkeypatch):
    services.tools.register(CatalogueTool())
    try:
        context = _context(services)
        result = asyncio.run(FindToolsTool().run({"query": "zz_catalogue_tool area"}, context))
        assert result.output.startswith("zz_catalogue_tool operation='area': Area of a rectangle")
        assert '"w":{"type":"number","description":"width, m"}' in result.output
        assert result.enable_tools[0] == "zz_catalogue_tool"
        listing = asyncio.run(FindToolsTool().run({"query": "zz_catalogue_tool"}, context))
        assert "- area: Area of a rectangle" in listing.output
        monkeypatch.setattr(services.settings.agent, "tool_operation_help", False)
        plain = asyncio.run(FindToolsTool().run({"query": "zz_catalogue_tool area"}, context))
        assert plain.output.startswith("Tools enabled") and "JSON Schema" not in plain.output
    finally:
        services.tools.unregister("zz_catalogue_tool")


def test_the_description_names_the_detail_only_with_the_setting_on(services, monkeypatch):
    tool = services.tools.get("find_tools")
    sync_tool_variants(services)
    assert tool.description == FindToolsTool.description + FindToolsTool.OPERATION_HELP_NOTE
    monkeypatch.setattr(services.settings.agent, "tool_operation_help", False)
    sync_tool_variants(services)
    assert tool.description == FindToolsTool.description              # off: byte-identical to before
