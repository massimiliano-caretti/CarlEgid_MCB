"""
I213 M2 / M6: the MCP descriptor of a tool that opts in with a class attribute `mcp_note` (the fine-tuning tools).

The canonical descriptor (Tool.definition().to_mcp()) carries the compact model-facing input schema: the operation
enum and one `args` object whose per-operation shape the model reads with find_tools. An MCP client has no
find_tools, so for these tools the descriptor also carries, for every operation, its argument schema and its output
schema, as JSON Schema 2020-12 conditionals (`allOf: [{if: {operation const}, then: {...}}]`) under the same
`type: object` root (MCP requires an object root for inputSchema and outputSchema; a oneOf root is not that shape).
A client's validator then checks every operation's own shape, and the SDK client validates each structuredContent
against its operation's schema. `mcp_note` is appended to the description (e.g. the job handle's lifetime). The
model's schema (tool.schema(), the AR-23 ratchet) is unchanged.
"""

from __future__ import annotations

from typing import Any

from engine.tools.framework.base import Tool
from engine.tools.framework.operations import is_nested, operation_keys, operation_specs


def _conditions(key: str, branches: dict[str, dict]) -> list[dict]:
    return [{"if": {"properties": {key: {"const": name}}, "required": [key]}, "then": then}
            for name, then in branches.items()]


def detailed(tool: Tool, descriptor: dict[str, Any]) -> dict[str, Any]:
    """The descriptor with the per-operation input / output schemas and the MCP note (module docstring)."""
    note = str(getattr(tool, "mcp_note", "") or "").strip()
    specs = operation_specs(tool)
    if not note or not specs:
        return descriptor
    key, args_key = operation_keys(tool)
    described = dict(descriptor)
    described["description"] = f"{descriptor.get('description', '')} {note}".strip()
    schema = dict(descriptor.get("inputSchema") or {})
    if is_nested(schema, args_key):
        schema["allOf"] = _conditions(key, {name: {"properties": {args_key: {**dict(spec.args or {}),
                                                                              "type": "object"}}}
                                            for name, spec in specs.items()})
        described["inputSchema"] = schema
    output = descriptor.get("outputSchema")
    outputs = {name: dict(spec.output_schema) for name, spec in specs.items() if spec.output_schema}
    if isinstance(output, dict) and outputs:
        described["outputSchema"] = {**output, "allOf": _conditions(key, outputs)}
    return described
