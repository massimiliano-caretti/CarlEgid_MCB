"""
Two example tools of the canonical model (docs/TOOL_MODEL.md). Not registered anywhere: the tests register them
on the suite's isolated services.

(a) ExampleUnitsTool: input_schema built from an operation catalogue (operations.py), declared annotations.
(b) ExampleWordCountTool: an output_schema, and run() fills ToolResult.structured with a conforming payload.
"""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, operations_input_schema

METRES = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048, "mi": 1609.344}
LENGTH_UNIT = {"type": "string", "enum": list(METRES), "description": "Length unit"}


class ExampleUnitsTool(Tool):
    """(a) A static tool: every field of its definition is a class attribute."""

    name = "example_units"
    title = "Unit conversion (example)"
    description = ("Converts a length or a temperature between units, computed by CarlEgid's code (deterministic; "
                   "exact factors). Pick an operation; its arguments: find_tools 'example_units <operation>'.")
    group = "general"
    read_only = True
    # Hints only (MCP annotations): no permission decision reads them. read_only already gives readOnlyHint true
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    operations = {
        "length": OperationSpec(
            "Length from one unit to another",
            {"type": "object", "properties": {
                "value": {"type": "number", "description": "The length to convert"},
                "unit_from": LENGTH_UNIT, "unit_to": LENGTH_UNIT},
             "required": ["value", "unit_from", "unit_to"], "additionalProperties": False}),
        "temperature": OperationSpec(
            "Temperature between Celsius and Fahrenheit",
            {"type": "object", "properties": {
                "value": {"type": "number", "description": "The temperature to convert"},
                "unit_from": {"type": "string", "enum": ["C", "F"], "description": "Scale of value"}},
             "required": ["value", "unit_from"], "additionalProperties": False}),
    }
    # The model sees the operation enum and ONE args object; validation checks the args of the operation named
    input_schema = operations_input_schema(operations, tool_name="example_units")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        args = arguments.get("args") or {}
        value = float(args["value"])
        if arguments["operation"] == "length":
            result = value * METRES[args["unit_from"]] / METRES[args["unit_to"]]
            return ToolResult(f"{value:g} {args['unit_from']} = {result:.6g} {args['unit_to']}")
        if args["unit_from"] == "C":
            return ToolResult(f"{value:g} C = {value * 9 / 5 + 32:.6g} F")
        return ToolResult(f"{value:g} F = {(value - 32) * 5 / 9:.6g} C")


WORD_COUNT_OUTPUT = {
    "type": "object",
    "properties": {
        "words": {"type": "integer", "description": "Number of words"},
        "characters": {"type": "integer", "description": "Number of characters"},
        "longest": {"type": "string", "description": "The longest word (the first one on a tie)"},
    },
    "required": ["words", "characters", "longest"],
}


class ExampleWordCountTool(Tool):
    """(b) A tool with a structured result: the text output is what the model reads, `structured` what clients get."""

    name = "example_word_count"
    description = "Counts the words and characters of a text and names its longest word."
    group = "general"
    read_only = True
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object",
                    "properties": {"text": {"type": "string", "description": "The text to count"}},
                    "required": ["text"]}
    output_schema = WORD_COUNT_OUTPUT

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        text = str(arguments["text"])
        words = text.split()
        longest = max(words, key=len) if words else ""
        return ToolResult(f"{len(words)} words, {len(text)} characters; longest word: {longest or '-'}",
                          structured={"words": len(words), "characters": len(text), "longest": longest})
