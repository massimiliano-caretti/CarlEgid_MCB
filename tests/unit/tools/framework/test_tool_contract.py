"""
The tool schemas as the contract (docs/TOOL_MODEL.md): strict argument validation (arguments.py + validation.py),
operation catalogues (operations.py, ComputeCatalogue), structured results, honest annotations, description listings.
"""

from __future__ import annotations

from engine.tools.framework.arguments import check_arguments, tool_argument_check
from engine.tools.framework.base import Tool, ToolResult
from engine.tools.framework.definition import ToolAnnotations, ToolOps, brief_description, derived_annotations
from engine.tools.framework.operations import (
    OperationSpec, compact_shape, operation_help, operation_schema, operations_input_schema,
)
from engine.tools.framework.validation import check_structured

SCHEMA = {"type": "object", "properties": {
    "path": {"type": "string", "description": "File"},
    "count": {"type": "integer"},
    "mode": {"type": "string", "enum": ["read", "write"]},
    "tags": {"type": "array", "items": {"type": "string"}},
    "box": {"type": "object", "properties": {"width": {"type": "number"}}, "required": ["width"]}},
    "required": ["path"], "additionalProperties": False}


def test_strict_refuses_what_violates_the_schema_with_named_fields_and_the_shape():
    check = check_arguments({"count": "x", "mode": "delete", "other": 1, "box": {}}, SCHEMA, strict=True)
    joined = " | ".join(check.violations)
    assert "missing required argument `path` (string)" in joined
    assert "`count` must be integer (got string)" in joined
    assert "`mode` must be one of: read, write" in joined
    assert "unknown argument `other` (accepted: path, count, mode, tags, box)" in joined
    assert "missing required argument `box.width` (number)" in joined
    assert check.violations[0].startswith("missing required")            # the required ones first
    text = check.refusal("my_tool")
    assert text.startswith("invalid arguments for my_tool: ") and "Expected arguments {path*: string" in text
    assert text.endswith("Fix the arguments and repeat the call.")


def test_strict_keeps_the_coercions_and_adds_enum_case_nested_and_optional_null():
    check = check_arguments({"path": "a", "count": "3", "mode": " Read ", "tags": "x", "box": {"width": "2.5"},
                             "unknown_null": None}, {**SCHEMA, "additionalProperties": True}, strict=True)
    assert check.violations == []
    assert check.arguments == {"path": "a", "count": 3, "mode": "read", "tags": ["x"], "box": {"width": 2.5},
                               "unknown_null": None}
    assert check_arguments({"path": "a", "count": None}, SCHEMA, strict=True).violations == []
    assert check_arguments({"path": None}, SCHEMA, strict=True).violations == ["`path` must be string (got null)"]


def test_report_mode_is_the_behaviour_before():
    arguments = {"path": "a", "mode": "Read", "box": {"width": "2"}}
    check = check_arguments(arguments, SCHEMA)
    assert check.arguments is arguments and check.violations == [] and check.problems == ["enum:mode"]


class OpsTool(Tool):
    name = "ops_tool"
    description = "Two operations."
    operations = {"area": OperationSpec("Area of a rectangle", {
                      "type": "object", "properties": {"w": {"type": "number", "description": "width, m"},
                                                       "h": {"type": "number", "default": 1}},
                      "required": ["w"], "additionalProperties": False},
                      output_schema={"type": "object", "properties": {"m2": {"type": "number"}}, "required": ["m2"]}),
                  "noop": OperationSpec("Nothing")}
    input_schema = operations_input_schema(operations, tool_name="ops_tool")

    async def run(self, arguments, context):
        return ToolResult("ok")


class FlatTool(OpsTool):
    name = "flat_tool"
    operation_key = "action"
    input_schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ["area", "noop"]},
                                                     "w": {"type": "number"}}, "required": ["action"]}


def test_operation_catalogue_validates_the_chosen_operation_nested_and_flat():
    tool = OpsTool()
    assert tool.input_schema["required"] == ["operation"] and "area" in tool.input_schema["properties"]["operation"]["enum"]
    good = tool_argument_check(tool, {"operation": "AREA", "args": '{"w": "2"}'}, True)
    assert good.violations == [] and good.operation == "area" and good.arguments["args"] == {"w": 2}
    bad = tool_argument_check(tool, {"operation": "area", "args": {"x": 1}}, True)
    assert bad.violations == ["missing required argument `args.w` (number)",
                              "unknown argument `x` in `args` (accepted: w, h)"]
    assert "args of operation='area' {w*: number, h?: number=1}" in bad.refusal("ops_tool")
    assert tool_argument_check(tool, {"operation": "noop"}, True).violations == []
    flat = FlatTool()
    assert tool_argument_check(flat, {"action": "area"}, True).violations == ["missing required argument `w` (number)"]
    schema = operation_schema(flat.input_schema, flat.operations["area"], "args")
    assert schema["required"] == ["action", "w"] and schema["properties"]["h"] == {"type": "number", "default": 1}


def test_operation_help_is_the_on_demand_detail():
    tool = OpsTool()
    one = operation_help(tool, "area")
    assert one.startswith("ops_tool operation='area': Area of a rectangle") and '"w":{"type":"number"' in one
    assert "Result (JSON Schema)" in one
    assert operation_help(tool).splitlines()[1:] == ["- area: Area of a rectangle", "- noop: Nothing"]
    assert "no operation 'nope'" in operation_help(tool, "nope")
    assert operation_help(object()) == ""                                    # no catalogue: nothing
    assert compact_shape({"properties": {"a": {}, "b": {"type": "array", "items": {"type": "string"}}},
                          "required": ["a"]}) == "{a*, b?: string[]}"


def test_compute_catalogue_derives_the_specs_from_the_signatures():
    from engine.domains.engineering.mechanics.tools import MechComputeTool

    tool = MechComputeTool()
    check = tool_argument_check(tool, {"operation": "Beam", "args": {"length": "3 m", "oops": 1}}, True)
    assert check.operation == "beam"
    assert check.violations == ["missing required argument `args.supports`",
                                "unknown argument `oops` in `args` (accepted: length, supports, loads, E, I, section, "
                                "elements, yield_strength)"]
    assert tool_argument_check(tool, {"operation": "catalogue", "args": {"operation": "beam"}}, True).violations == []
    assert '"E":{"default":"210 GPa"}' in operation_help(tool, "beam")


def test_structured_results_are_checked_against_the_operation_output_schema():
    tool = OpsTool()
    good = ToolResult("2 m2", structured={"m2": 2})
    assert check_structured(tool, good, "strict", "area") is good
    bad = ToolResult("2 m2", structured={"area": 2})
    failed = check_structured(tool, bad, "strict", "area")
    assert not failed.ok and "missing required argument `m2`" in failed.output
    warned = check_structured(tool, ToolResult("x", structured={"area": 2}), "warn", "area")
    assert warned.ok and warned.structured is None and warned.output == "x"
    assert check_structured(tool, ToolResult("x", structured=[1]), "strict").ok is False      # not an object
    off = ToolResult("x", structured={"area": 2})
    assert check_structured(tool, off, "off", "area").structured == {"area": 2}


def test_a_structured_result_satisfies_its_operation_schema_and_the_advertised_one():
    class Both(OpsTool):
        output_schema = {"type": "object", "properties": {"unit": {"type": "string"}}, "required": ["unit"]}

    assert Both().definition().output_schema == Both.output_schema               # the tool's own wins
    only_operation = check_structured(Both(), ToolResult("x", structured={"m2": 2}), "strict", "area")
    assert not only_operation.ok and "`unit`" in only_operation.output         # the advertised schema holds too
    assert check_structured(Both(), ToolResult("x", structured={"m2": 2, "unit": "m2"}), "strict", "area").ok


def test_annotations_are_derived_only_from_real_facts_and_declarations_win():
    assert derived_annotations(ToolOps(read_only=True, group="web")).to_mcp() == {"readOnlyHint": True}
    assert derived_annotations(ToolOps(read_only=False, group="files")).to_mcp() == {"readOnlyHint": False}
    assert derived_annotations(ToolOps(read_only=True, outward=True)).to_mcp() == {"readOnlyHint": False,
                                                                                    "openWorldHint": True}
    assert derived_annotations(ToolOps(read_only=True, offline_only=True)).to_mcp() == {"readOnlyHint": True,
                                                                                         "openWorldHint": False}
    assert derived_annotations(ToolOps(read_only=True, project_writes="files")).read_only_hint is False

    class Declared(OpsTool):
        read_only = True
        annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True)

    assert Declared().definition().to_mcp()["annotations"] == {"readOnlyHint": True, "destructiveHint": False,
                                                               "idempotentHint": True}


def test_brief_description_cuts_on_a_sentence():
    text = "Reads a file. Shows line numbers and supports ranges of lines. Large files are paged automatically."
    assert brief_description(text, 200) == text
    assert brief_description(text, 70, "details: find_tools") == (
        "Reads a file. Shows line numbers and supports ranges of lines. (details: find_tools)")
    assert brief_description("One very long first sentence without any end " * 5, 40) == (
        "One very long first sentence without...")
    assert brief_description("Short e.g. this. Then more words follow here.", 25) == "Short e.g. this."


def test_text_listing_with_and_without_sentences():
    from engine.agents.loop.common import describe_tools_as_text
    from engine.tools.framework.definition import ToolDefinition

    long = "Searches the web. " + "Many more words about the search engine and its options. " * 4
    tools = [ToolDefinition("web_search", long, {"type": "object", "properties": {"q": {"type": "string"}},
                                                 "required": ["q"]}),
             ToolDefinition("find_tools", "Finds tools.")]
    old = describe_tools_as_text(tools)
    assert old.splitlines()[0].endswith("...") and "find_tools" not in old.splitlines()[0]
    new = describe_tools_as_text(tools, sentences=True).splitlines()[0]
    assert new.startswith("- web_search(q*: string): Searches the web.") and new.endswith("(details: find_tools)")
