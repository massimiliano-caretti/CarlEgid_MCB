"""
The engine side of `carlegid mcp-serve` (engine/integrations/mcp_server.py) as the MCP export: the descriptor is
Tool.definition() (declared annotations over the derived ones; no ToolOps), arguments checked once by the agent
loop's own strict check before anything runs (whatever agent.tool_argument_validation says), structured results
that follow the advertised output schema (or an execution error) with their secrets masked, unknown tools as
protocol errors, and POST /api/mcp-serve/cancel stopping one running call.
"""

from __future__ import annotations

import asyncio
import json

from engine.agents.loop import argument_check
from engine.integrations import mcp_server
from engine.maintenance.audit_log import OUTCOME_ERROR
from engine.tools.framework.base import ERROR_INVALID_INPUT, ERROR_PROTOCOL, Tool, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.tools.framework.validation import OUTPUT_STRICT

SECRET = "ghp_" + "a1B2c3D4e5" * 4
SCHEMA = {"type": "object", "properties": {"temperature": {"type": "number"}, "note": {"type": "string"}},
          "required": ["temperature"]}


class Reader(Tool):
    name, read_only, group = "reader", True, "web"
    description = "Reads."
    input_schema = {"type": "object", "properties": {"path": {"type": "string"},
                                                     "mode": {"type": "string", "enum": ["text", "raw"]},
                                                     "lines": {"type": "integer"}}, "required": ["path"]}

    async def run(self, arguments, context):
        return ToolResult(json.dumps(arguments))


class Writer(Reader):
    name, read_only, group = "writer", False, "files"


class Declared(Writer):
    name = "declared"
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)


class Measuring(Reader):
    name, output_schema = "measuring", SCHEMA


class Outward(Reader):
    name, outward = "outward", True


def _ops(first, second):
    return {"one": OperationSpec("first", {"type": "object", "properties": {}}, output_schema=first),
            "two": OperationSpec("second", {"type": "object", "properties": {}}, output_schema=second)}


class SameOutputs(Reader):
    name, operations = "same_outputs", _ops(SCHEMA, SCHEMA)


class MixedOutputs(Reader):
    name, operations = "mixed_outputs", _ops(SCHEMA, {"type": "object", "properties": {"x": {"type": "string"}}})


class PartlyStructured(Reader):
    name, operations = "partly_structured", _ops(SCHEMA, None)


def test_annotations_are_exported_honestly_and_ops_never():
    described = {tool["name"]: tool for tool in mcp_server.describe({t.name: t for t in (Reader(), Writer(), Declared())})}
    assert described["reader"]["annotations"] == {"readOnlyHint": True}         # no openWorldHint from the group
    assert described["writer"]["annotations"] == {"readOnlyHint": False}        # not "destructive" for every writer
    assert described["declared"]["annotations"] == {"readOnlyHint": False, "destructiveHint": False,
                                                    "idempotentHint": True}
    for descriptor in described.values():
        assert set(descriptor) <= {"name", "title", "description", "inputSchema", "outputSchema", "annotations"}
        assert "group" not in json.dumps(descriptor) and "path_scope" not in json.dumps(descriptor)
    # one function for both: the MCP descriptor IS the canonical definition (derived hints included)
    for tool in (Reader(), Writer(), Declared(), Outward()):
        assert mcp_server.describe({tool.name: tool}) == [tool.definition().to_mcp()]
    assert mcp_server.describe({"o": Outward()})[0]["annotations"] == {"readOnlyHint": False, "openWorldHint": True}


def test_output_schema_advertised_only_when_one_schema_covers_every_operation():
    described = {tool["name"]: tool for tool in mcp_server.describe(
        {t.name: t for t in (SameOutputs(), MixedOutputs(), PartlyStructured(), Measuring())})}
    assert described["same_outputs"]["outputSchema"] == SCHEMA
    assert "outputSchema" not in described["mixed_outputs"]          # an anyOf root is not MCP's outputSchema shape
    assert "outputSchema" not in described["partly_structured"]      # "two" could never conform
    assert described["measuring"]["outputSchema"] == SCHEMA


def test_mcp_refusals_are_the_loop_s_own_strict_check():
    call = {"arguments": {"path": "a", "lines": "12"}}
    assert argument_check.strict_refusal(Reader(), call) is None
    assert call["arguments"] == {"path": "a", "lines": 12}                      # the shared normalisation
    refused = argument_check.strict_refusal(Reader(), {"arguments": {"mode": "fancy", "lines": "many"}})
    assert refused.error_kind == ERROR_INVALID_INPUT
    assert refused.output.startswith("ERROR: invalid arguments for reader: missing required argument `path`")
    assert "`mode` must be one of: text, raw" in refused.output and "`lines` must be integer" in refused.output


def test_structured_results_follow_the_output_schema_or_fail():
    tool = Measuring()
    given = mcp_server.structured_result(tool, ToolResult("22.5 degrees", structured={"temperature": 22.5}))
    assert given.ok and given.structured == {"temperature": 22.5} and given.output == "22.5 degrees"
    # a payload the tool returned is checked by the loop (strict for MCP: DirectCall), the same check_structured
    assert mcp_server.DirectCall.output_validation == OUTPUT_STRICT
    returned = argument_check.structured_check(tool, {}, ToolResult("x", structured={"temperature": "warm"}),
                                               OUTPUT_STRICT)
    assert not returned.ok and "does not match its output schema" in returned.output
    nulled = argument_check.structured_check(tool, {}, ToolResult("x", structured={"temperature": 1, "note": None}),
                                             OUTPUT_STRICT)
    assert not nulled.ok                                     # checked as a client checks it: null is not a string
    parsed = mcp_server.structured_result(tool, ToolResult('{"temperature": 3}'))
    assert parsed.ok and parsed.structured == {"temperature": 3}
    wrong = mcp_server.structured_result(tool, ToolResult('{"temperature": "warm"}'))
    assert not wrong.ok and "does not match its output schema" in wrong.output and wrong.structured is None
    missing = mcp_server.structured_result(tool, ToolResult("no JSON here"))
    assert not missing.ok and "returned no structured result" in missing.output
    failed = ToolResult.failure("disk full")
    assert mcp_server.structured_result(tool, failed) is failed                 # an error stays the error
    plain = ToolResult("text")
    assert mcp_server.structured_result(Reader(), plain) is plain and plain.structured is None
    event = mcp_server.result_event("measuring", given)
    assert event["structured"] == {"temperature": 22.5} and event["error_kind"] == ""
    assert "structured" not in mcp_server.result_event("reader", plain)


def test_secrets_inside_a_structured_result_are_masked():
    result = ToolResult("x", structured={"temperature": 1, "note": f"token {SECRET}"})
    assert mcp_server.mask_structured(result) == 1
    assert SECRET not in json.dumps(result.structured) and result.structured["temperature"] == 1


def _call(services, conversation, name, arguments):
    async def emit(event):
        return None
    return asyncio.run(mcp_server.run_call(services, conversation, None, name, arguments, emit))


def test_run_call_refuses_unknown_tools_and_invalid_arguments_before_running(services, tmp_path, monkeypatch):
    (tmp_path / "notes.txt").write_text("my notes\n")
    conversation = {**services.conversations.create_conversation(), "code_folder": str(tmp_path)}
    unknown = _call(services, conversation, "nope", {})
    assert unknown.error_kind == ERROR_PROTOCOL and unknown.output.startswith("ERROR: Unknown tool: nope")
    invalid = _call(services, conversation, "read_file", {})
    assert invalid.error_kind == ERROR_INVALID_INPUT
    assert invalid.output.startswith("ERROR: invalid arguments for read_file: missing required argument `path`")
    # it never ran: audited as a refusal, as the loop audits a refused call in a chat turn
    assert [entry["outcome"] for entry in services.audit.list(None, tool="read_file")] == [OUTCOME_ERROR]
    checks = []
    original = argument_check.tool_argument_check
    monkeypatch.setattr(argument_check, "tool_argument_check",
                        lambda *args: checks.append(args) or original(*args))
    ok = _call(services, conversation, "read_file", {"path": str(tmp_path / "notes.txt")})
    assert ok.ok and "my notes" in ok.output and len(checks) == 1             # validated once, strictly
    # the model's own leniency (report) never loosens the MCP boundary
    monkeypatch.setattr(services.settings.agent, "tool_argument_validation", "report")
    still = _call(services, conversation, "read_file", {})
    assert still.error_kind == ERROR_INVALID_INPUT


def test_cancel_route_stops_only_the_named_running_call(services):
    from engine.api.routes.integrations import mcp_serve as routes
    from engine.security.auth.access_policy import Access

    conversation = services.conversations.create_conversation()

    async def scenario():
        running = asyncio.create_task(asyncio.Event().wait())
        other = asyncio.create_task(asyncio.Event().wait())
        routes.RUNNING[(conversation["id"], "a")] = running
        routes.RUNNING[(conversation["id"], "b")] = other
        try:
            body = routes.CancelBody(conversation_id=conversation["id"], call_id="a")
            answer = await routes.cancel_call(body, Access(user=None, local=True), services)
            unknown = await routes.cancel_call(routes.CancelBody(conversation_id=conversation["id"], call_id="z"),
                                               Access(user=None, local=True), services)
            await asyncio.sleep(0)
            return answer, unknown, running.cancelled(), other.cancelled()
        finally:
            other.cancel()
            routes.RUNNING.clear()

    assert asyncio.run(scenario()) == ({"cancelled": True}, {"cancelled": False}, True, False)
