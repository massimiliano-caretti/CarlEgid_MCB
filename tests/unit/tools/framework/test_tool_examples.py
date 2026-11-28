"""
The executable examples of docs/TOOL_MODEL.md (tests/support/examples/), run as the suite runs everything else:
(a) a static tool with input_schema, annotations and an operation catalogue, (b) a tool whose output_schema is filled
through ToolResult.structured, (c) a call through invoke_tool, (d) tools/list and tools/call of the example tools
through `carlegid mcp-serve` in process.
"""

from __future__ import annotations

import asyncio

import jsonschema
import pytest

from engine.agents.loop.invoke import ORIGIN_API
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.base import ERROR_INVALID_INPUT
from engine.tools.framework.operations import operation_help
from engine.tools.framework.validation import OUTPUT_STRICT, OUTPUT_WARN, check_structured
from tests.support.examples import invoke_example, mcp_example
from tests.support.examples.tools import WORD_COUNT_OUTPUT, ExampleUnitsTool, ExampleWordCountTool
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of


def _run(tool, arguments):
    return asyncio.run(tool.run(arguments, None))


def test_a_static_tool_with_a_catalogue_and_annotations():
    tool = ExampleUnitsTool()
    descriptor = tool.definition().to_mcp()
    assert descriptor["title"] == "Unit conversion (example)"
    assert descriptor["annotations"] == {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
    assert descriptor["inputSchema"]["properties"]["operation"]["enum"] == ["length", "temperature"]
    jsonschema.Draft202012Validator.check_schema(descriptor["inputSchema"])
    assert findings_of(tool.definition(), _catalogue_args(tool)) == set()          # the description lint
    assert "unit_from" in operation_help(tool, "length")                           # what find_tools shows
    # strict check: the args of the operation the call names; "12" -> 12 and an enum's case are normalised
    checked = tool_argument_check(tool, {"operation": "length", "args": {"value": "12", "unit_from": "KM",
                                                                         "unit_to": "mi"}}, True)
    assert not checked.violations and checked.arguments["args"] == {"value": 12, "unit_from": "km", "unit_to": "mi"}
    assert _run(tool, checked.arguments).output == "12 km = 7.45645 mi"
    refused = tool_argument_check(tool, {"operation": "temperature", "args": {"value": 20}}, True)
    assert "unit_from" in refused.refusal(tool.name)


def test_b_output_schema_filled_through_structured():
    tool = ExampleWordCountTool()
    assert tool.definition().to_mcp()["outputSchema"] == WORD_COUNT_OUTPUT
    result = _run(tool, {"text": "the canonical tool model"})
    assert result.structured == {"words": 4, "characters": 24, "longest": "canonical"}
    assert check_structured(tool, result, OUTPUT_STRICT) is result             # conforms: kept as it is
    result.structured = {"words": "four"}                                       # a payload that breaks the schema
    failed = check_structured(tool, result, OUTPUT_STRICT)                      # strict (MCP): an execution error
    assert not failed.ok and "does not match its output schema" in failed.output
    assert check_structured(tool, result, OUTPUT_WARN).structured is None       # warn (a model's turn): dropped


def test_c_a_call_through_invoke_tool(services):
    services.tools.register(ExampleUnitsTool())
    conversation = services.conversations.create_conversation()
    call = lambda arguments: asyncio.run(  # noqa: E731
        invoke_example.convert_from_an_api_route(services, conversation["id"], arguments))
    ok = call({"operation": "temperature", "args": {"value": "100", "unit_from": "c"}})
    assert ok.ok and ok.output == "100 C = 212 F"
    refused = call({"operation": "length", "args": {"value": 1}})
    assert refused.error_kind == ERROR_INVALID_INPUT and "unit_from" in refused.output
    rows = services.audit.list(None, tool="example_units")
    assert {row["agent"] for row in rows} == {ORIGIN_API} and len(rows) == 2


def test_d_mcp_serve_lists_and_calls_the_example_tools(services):
    for tool in (ExampleUnitsTool(), ExampleWordCountTool()):
        services.tools.register(tool)
        services.permissions.set_default_policy(tool.name, "auto")   # a real tool's policy: agent.permissions
    services.settings.integrations["mcp_serve"] = {"tools": ["example_units", "example_word_count"]}
    server, written = mcp_example.session(services)
    listed = mcp_example.request(server, written, 1, "tools/list")["result"]["tools"]
    assert [tool["name"] for tool in listed] == ["example_units", "example_word_count"]
    assert listed[0]["annotations"]["idempotentHint"] is True and "outputSchema" in listed[1]

    counted = mcp_example.request(server, written, 2, "tools/call", {"name": "example_word_count",
                                                                     "arguments": {"text": "a bb ccc"}})["result"]
    assert counted["structuredContent"] == {"words": 3, "characters": 8, "longest": "ccc"}
    assert not counted.get("isError")
    converted = mcp_example.request(server, written, 3, "tools/call", {
        "name": "example_units", "arguments": {"operation": "length", "args": {"value": 1, "unit_from": "mi",
                                                                               "unit_to": "km"}}})["result"]
    assert converted["content"][0]["text"] == "1 mi = 1.60934 km"
    # 2025-11-25: an input validation error is an isError result naming the field (server/tools "Error Handling")
    invalid = mcp_example.request(server, written, 4, "tools/call", {"name": "example_word_count",
                                                                     "arguments": {}})["result"]
    assert invalid["isError"] is True and "text" in invalid["content"][0]["text"]
