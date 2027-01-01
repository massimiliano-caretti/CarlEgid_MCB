"""
Operation catalogues: the convention for a tool that does several things through one `operation` argument (212 of
the 556 registered tools declare one, October 2026: compute tools, file-format tools, device controls...).

A tool declares, next to its compact input schema, the class attribute

    operations = {"beam": OperationSpec("Shear, moment and deflection of a beam", args={...JSON Schema...}), ...}

  OperationSpec    summary (one line), args (the JSON Schema of THAT operation's arguments: descriptions, defaults,
                   units, enums), output_schema (optional: the shape of its structured result)
  operation_key    the discriminator argument (default "operation"; "action", "mode"... for tools that use another)
  operation_args   the argument holding the operation's arguments (default "args"). When the input schema has no
                   such property the tool is FLAT: the operation's arguments are first-level properties next to the
                   discriminator, and its spec names the ones it requires and the types it expects. The paths inside
                   it meet the same permission checks as top-level ones (call_paths.py; OperationSpec.path_arguments).

`operations` may also be a lazy source: an object with a `specs()` method (ComputeCatalogue in
engine/domains/framework/compute_catalogue.py derives the specs from the operations' Python signatures), read once.

What the convention gives a tool for free:
  - validation (arguments.check_arguments): the arguments are checked against the schema of the operation chosen
    (operation_schema), so a missing or unknown argument of THAT operation is refused with its expected shape;
  - on demand detail: operation_help() is the text find_tools returns for "<tool> <operation>" (and the shape the
    refusal of a wrong call carries), so the model-facing schema stays compact: operation enum + args object
    (operations_input_schema builds it).

The model-facing description is untouched by all this: the tool's own description stays what the model reads.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

DEFAULT_OPERATION_KEY = "operation"
DEFAULT_ARGS_KEY = "args"
MAX_HELP_CHARS = 3000           # one operation's detail as find_tools returns it


@dataclass(frozen=True)
class OperationSpec:
    """
    One operation of a tool: its one-line summary, the JSON Schema of its arguments, its optional output schema, and
    the names of its arguments that hold paths besides the default ones (path, file, paths, files and the tool's own
    path_arguments: engine/tools/framework/call_paths.py), e.g. ("library",): the permission checks see them.
    """
    summary: str = ""
    args: Mapping[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    output_schema: Mapping[str, Any] | None = None
    path_arguments: tuple[str, ...] = ()


def operation_specs(tool: Any) -> dict[str, OperationSpec]:
    """The tool's operation catalogue ({} when it declares none). A lazy source (`specs()`) is resolved here."""
    declared = getattr(tool, "operations", None)
    if declared is None:
        return {}
    if callable(getattr(declared, "specs", None)):
        declared = declared.specs()
    return dict(declared) if isinstance(declared, Mapping) else {}


def operation_keys(tool: Any) -> tuple[str, str]:
    """(discriminator argument, arguments argument) of a tool with operations."""
    return (str(getattr(tool, "operation_key", "") or DEFAULT_OPERATION_KEY),
            str(getattr(tool, "operation_args", "") or DEFAULT_ARGS_KEY))


def is_nested(input_schema: Mapping[str, Any] | None, args_key: str) -> bool:
    """True when the operation's arguments travel in their own object argument (args), False for a flat tool."""
    properties = (input_schema or {}).get("properties") if isinstance(input_schema, Mapping) else None
    return isinstance(properties, Mapping) and args_key in properties


def chosen_operation(arguments: Any, specs: Mapping[str, OperationSpec], key: str) -> str:
    """The operation a call names, as declared ("" when none, or not one of the catalogue)."""
    value = arguments.get(key) if isinstance(arguments, Mapping) else None
    return value if isinstance(value, str) and value in specs else ""


def operation_schema(input_schema: Mapping[str, Any], spec: OperationSpec, args_key: str) -> dict[str, Any]:
    """
    The schema one call is validated against: the tool's input schema with the operation's arguments in place of the
    generic `args` object (nested), or merged into the first-level properties and `required` (flat).
    """
    schema = dict(input_schema)
    properties = dict(schema.get("properties") or {})
    args = dict(spec.args or {})
    if is_nested(input_schema, args_key):
        generic = properties.get(args_key)
        merged = {**args, "type": "object"}
        if isinstance(generic, Mapping) and generic.get("description") and "description" not in args:
            merged["description"] = generic["description"]
        properties[args_key] = merged
    else:
        properties.update(args.get("properties") or {})        # the operation's own shape is the more precise one
        required = list(schema.get("required") or [])
        schema["required"] = required + [name for name in args.get("required") or [] if name not in required]
    schema["properties"] = properties
    return schema


def common_output_schema(specs: Mapping[str, OperationSpec]) -> Mapping[str, Any] | None:
    """
    The output schema that covers EVERY operation of a catalogue: the operations' schema when all of them declare the
    same one, else None. Tool.definition() advertises it (MCP outputSchema) for a tool that declares no tool-level
    output_schema. MCP restricts outputSchema to `type: "object"` at the root (2025-11-25 schema.ts) and requires every
    structured result to conform to it ("Servers MUST provide structured results that conform to this schema"), so
    operations with different schemas, or one without a schema, advertise none: an anyOf of the operations' schemas is
    not the root shape the spec defines, and an operation without a schema could not conform.
    """
    schemas = [spec.output_schema for spec in specs.values()]
    if not schemas or any(not schema for schema in schemas) or any(schema != schemas[0] for schema in schemas[1:]):
        return None
    return schemas[0]                    # the declared object itself (validators are cached by identity)


def compact_shape(schema: Mapping[str, Any] | None, limit: int = 400) -> str:
    """
    A one-line shape of an object schema for the model: {name*: type, other?: type=default, mode?: a|b} (* = required,
    ? = optional). Used by refusals and listings; the full schema is operation_help()'s job.
    """
    if not isinstance(schema, Mapping):
        return "{}"
    required = set(schema.get("required") or [])
    parts = []
    for name, spec in (schema.get("properties") or {}).items():
        spec = spec if isinstance(spec, Mapping) else {}
        if isinstance(spec.get("enum"), list) and len(spec["enum"]) <= 8:
            kind = "|".join(str(value) for value in spec["enum"])
        else:
            kind = spec.get("type") if isinstance(spec.get("type"), str) else "|".join(spec.get("type") or []) or "any"
            if kind == "array" and isinstance(spec.get("items"), Mapping) and isinstance(spec["items"].get("type"), str):
                kind = f"{spec['items']['type']}[]"
        default = f"={json.dumps(spec['default'], ensure_ascii=False)}" if "default" in spec else ""
        kind = "" if kind == "any" else f": {kind}"
        parts.append(f"{name}{'*' if name in required else '?'}{kind}{default}")
    text = "{" + ", ".join(parts) + "}"
    return text if len(text) <= limit else text[:limit].rsplit(",", 1)[0] + ", ...}"


def operation_help(tool: Any, operation: str = "", part: int = 1) -> str:
    """
    The catalogue as the model reads it on demand: one operation's summary and full argument schema, or (no
    operation) every operation with its summary. "" for a tool without a catalogue.
    An operation whose detail exceeds MAX_HELP_CHARS comes in parts (`part`, from 1: find_tools
    "<tool> <operation> <part>"), its schema split into blocks by property path (_schema_blocks), so that every part
    fits and together they carry the whole schema; an operation that fits is unchanged.
    """
    specs = operation_specs(tool)
    if not specs:
        return ""
    key, _ = operation_keys(tool)
    name = getattr(tool, "name", "") or type(tool).__name__
    if operation:
        spec = specs.get(operation)
        if spec is None:
            return f"{name}: no operation {operation!r}. Operations: {', '.join(specs)}"
        text = f"{name} {key}={operation!r}: {spec.summary or '(no summary)'}\nArguments (JSON Schema): " + json.dumps(
            spec.args, ensure_ascii=False, separators=(",", ":"))
        if spec.output_schema:
            text += "\nResult (JSON Schema): " + json.dumps(spec.output_schema, ensure_ascii=False, separators=(",", ":"))
        return text if len(text) <= MAX_HELP_CHARS else _help_part(name, key, operation, spec, part)
    lines =[f"- {op}: {spec.summary or compact_shape(spec.args, 160)}" for op, spec in specs.items()]
    return (f"{name} operations ({key}); ask find_tools for '{name} <operation>' to see one operation's "
            "arguments:\n" + "\n".join(lines))


def _schema_blocks(schema: Mapping[str, Any], path: str, budget: int) -> list[tuple[str, Any]]:
    """
    An object schema as (path, schema) blocks of at most `budget` characters each: a schema that fits is one block; a
    larger one with properties is its own block without them (type, required, description...) followed by the blocks
    of its properties at "path.name". A block that still does not fit (nothing left to split) is kept whole.
    """
    dump = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    properties = schema.get("properties")
    if len(path) + len(dump) + 2 <= budget or not isinstance(properties, Mapping) or not properties:
        return [(path, schema)]
    blocks: list[tuple[str, Any]] = [(path, {k: v for k, v in schema.items() if k != "properties"})]
    for name, value in properties.items():
        blocks.extend(_schema_blocks(value, f"{path}.{name}", budget) if isinstance(value, Mapping)
                      else [(f"{path}.{name}", value)])
    return blocks


def _help_part(name: str, key: str, operation: str, spec: OperationSpec, part: int) -> str:
    """One part of an operation's detail too long for MAX_HELP_CHARS (operation_help)."""
    head = (f"{name} {key}={operation!r}: {spec.summary or '(no summary)'}\nArguments (JSON Schema) in parts, one "
            "line per block at its property path (the lines below a block hold its properties), part ")
    budget = MAX_HELP_CHARS - len(head) - len(name) - len(operation) - 40     # room for "i of n" and the next pointer
    lines = [f"{path}: {json.dumps(block, ensure_ascii=False, separators=(',', ':'))}"
             for path, block in _schema_blocks(spec.args, "args", budget)]
    if spec.output_schema:
        lines.append("result: " + json.dumps(spec.output_schema, ensure_ascii=False, separators=(",", ":")))
    pages: list[list[str]] = [[]]
    for line in lines:
        if pages[-1] and sum(len(item) + 1 for item in pages[-1]) + len(line) > budget:
            pages.append([])
        pages[-1].append(line)
    index = min(max(part, 1), len(pages))
    more = f" (next: find_tools '{name} {operation} {index + 1}')" if index < len(pages) else " (last)"
    text = f"{head}{index} of {len(pages)}{more}:\n" + "\n".join(pages[index - 1])
    return text if len(text) <= MAX_HELP_CHARS else text[:MAX_HELP_CHARS] + " ..."


def brief_properties(properties: Mapping[str, Any], descriptions: Mapping[str, str]) -> dict[str, Any]:
    """
    The first-level properties of a FLAT operation tool with shorter descriptions, for its model-facing input schema
    (the prompt carries it every turn): the catalogue keeps the detailed ones, which find_tools shows on demand and
    operation_schema merges back for validation. A name missing from `descriptions` keeps its own description.
    """
    return {name: {**spec, "description": descriptions[name]} if name in descriptions else dict(spec)
            for name, spec in properties.items()}


def typed_brief_properties(properties: Mapping[str, Any],
                           descriptions: Mapping[str, str | tuple[str, Mapping[str, str]]]) -> dict[str, Any]:
    """
    The argument names of a FLAT operation tool for its model-facing input schema, each with its type only and a short
    description (an array keeps the type of its items): a small model sees which arguments exist without the bounds,
    enums and nested shapes, which stay in the catalogue (find_tools shows them; operation_schema merges them back for
    validation, so a call is still checked against its operation's full schema). Only the names in `descriptions`.
    An array of objects keeps its items' property names and types: its entry in `descriptions` is then a pair
    (description, {item property: short description}); an item property missing there keeps its own description.
    """
    return {name: _typed_brief(properties[name], description) for name, description in descriptions.items()}


def _typed_brief(spec: Mapping[str, Any], description: str | tuple[str, Mapping[str, str]]) -> dict[str, Any]:
    text, inner = description if isinstance(description, tuple) else (description, {})
    entry: dict[str, Any] = {"type": spec["type"], "description": text}
    items = spec.get("items")
    if isinstance(items, Mapping) and items.get("type"):
        entry["items"] = {"type": items["type"]}
        nested = items.get("properties")
        if isinstance(nested, Mapping) and nested:
            entry["items"]["properties"] = {
                key: _typed_brief(value, inner.get(key) or str(value.get("description") or key))
                for key, value in nested.items()}
    return entry


def operations_input_schema(specs: Mapping[str, OperationSpec], *, key: str = DEFAULT_OPERATION_KEY,
                            args_key: str = DEFAULT_ARGS_KEY, extra: Mapping[str, Any] | None = None,
                            tool_name: str = "") -> dict[str, Any]:
    """
    The compact model-facing input schema of a tool with a catalogue: the operation enum and ONE args object (its
    per-operation shape is in the catalogue), plus `extra` first-level properties shared by every operation.
    """
    where = f"find_tools '{tool_name} <operation>'" if tool_name else "find_tools '<tool> <operation>'"
    properties: dict[str, Any] = {
        key: {"type": "string", "enum": list(specs), "description": "What to do (see the description)"},
        args_key: {"type": "object", "description": f"The operation's arguments (each operation's list: {where})"},
    }
    properties.update(extra or {})
    return {"type": "object", "properties": properties, "required": [key]}
