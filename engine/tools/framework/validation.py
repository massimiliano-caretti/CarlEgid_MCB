"""
Strict checks of a tool call against its declared schemas: the schemas are the real contract (docs/TOOL_MODEL.md).

  strict_check(check, schema, tool)   fills ArgumentCheck.violations (arguments.py) after the normalisations: the
                                      call's arguments against the input schema, or against the schema of the
                                      operation it names when the tool has an operation catalogue (operations.py)
  violations(value, schema)           compact, model-readable problems: "missing required argument `args.length`",
                                      "`count` must be integer (got string)", "`mode` must be one of: a, b",
                                      "unknown argument `foo` (accepted: path, mode)"...
  check_structured(tool, result, mode, operation)
                                      a result's structured payload (ToolResult.structured) against its operation's
                                      output schema and the tool's advertised one (output_schemas_for): the agent
                                      loop's agent.tool_output_validation; the MCP server always "strict"

JSON Schema draft 2020-12 through `jsonschema` (requirements/engine.txt); without it the first-level checks of
arguments.schema_problems() are used. `format` is an annotation, never enforced. An optional argument given as null
counts as absent (small models write "x": null for "not given"): without_optional_nulls() leaves it out, at every
depth, of the ONE dict that is validated and then run (ArgumentCheck.arguments; a tool never receives a null its
schema refuses). Schema defaults are not injected: the tools keep their own.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Mapping

from engine.tools.framework.arguments import ArgumentCheck, coerce_arguments, schema_problems
from engine.tools.framework.operations import (
    chosen_operation, compact_shape, is_nested, operation_keys, operation_schema, operation_specs,
)

logger = logging.getLogger(__name__)

MAX_VIOLATIONS = 6
MAX_ENUM_SHOWN = 12
OUTPUT_OFF, OUTPUT_WARN, OUTPUT_STRICT = "off", "warn", "strict"
_VALIDATORS: dict[int, tuple[Mapping, Any]] = {}
_WARNED: set[str] = set()


def strict_check(check: ArgumentCheck, schema: Mapping[str, Any], tool: Any = None, original: Any = None) -> ArgumentCheck:
    """
    ArgumentCheck.violations / operation / expected filled for one call (see the module docstring). original: the
    call as the model wrote it; with an operation chosen it is normalised against that operation's schema alone, not
    first against the generic one (a text that the operation accepts was turned into a one-item list by the tool-level
    "array" and then refused as "`contacts[0]` must be object", the T14 fuzz).
    """
    specs = operation_specs(tool) if tool is not None else {}
    effective: Mapping[str, Any] = schema
    expected_schema: Mapping[str, Any] = schema
    label = "arguments"
    if specs:
        key, args_key = operation_keys(tool)
        operation = chosen_operation(check.arguments, specs, key)
        if operation:
            check.operation = operation
            effective = operation_schema(schema, specs[operation], args_key)
            if isinstance(original, dict):
                source = original if original.get(key) == operation else {**original, key: operation}
                coerced, changed = coerce_arguments(source, effective, deep=True)
                check.arguments = coerced
                check.converted = list(dict.fromkeys([*([key] if source is not original else []), *changed]))
            else:
                coerced, changed = coerce_arguments(check.arguments, effective, deep=True)
                if changed:
                    check.arguments = coerced
                    check.converted = list(dict.fromkeys([*check.converted, *changed]))
            nested = is_nested(schema, args_key)
            expected_schema = specs[operation].args if nested else effective
            label = f"{args_key} of {key}={operation!r}" if nested else f"arguments of {key}={operation!r}"
    cleaned = without_optional_nulls(check.arguments, effective)
    if cleaned is not check.arguments:              # the dict validated is the dict the tool runs with (AR-3)
        check.dropped = _dropped(check.arguments, cleaned)
        check.arguments = cleaned
    found = violations(check.arguments, effective, cache=effective is schema, arguments=False)
    check.violations = list(dict.fromkeys([*found, *non_finite(check.arguments)]))[:MAX_VIOLATIONS]
    if check.violations:
        check.expected = f"{label} {compact_shape(expected_schema)}"
    return check


def violations(value: Any, schema: Mapping[str, Any], cache: bool = False, arguments: bool = True) -> list[str]:
    """
    What violates the schema, as short model-readable lines (at most MAX_VIOLATIONS). arguments: an optional property
    given as null counts as absent (a model's call); False for a result, checked exactly as a client would check it.
    """
    instance = without_optional_nulls(value, schema) if arguments else value
    try:
        validator = _validator(schema, cache)
    except ImportError:
        return [_problem_text(problem) for problem in schema_problems(instance, dict(schema))][:MAX_VIOLATIONS]
    except Exception as exc:                          # an invalid schema is the tool's bug, never the model's
        logger.warning("Schema not usable for validation: %s", exc)
        return []
    try:
        errors = sorted(validator.iter_errors(instance), key=lambda error: (error.validator != "required",
                                                                            list(map(str, error.absolute_path))))
    except (ValueError, OverflowError, RecursionError) as exc:   # NaN / Infinity under multipleOf, a huge nest
        return non_finite(instance) or [f"`arguments` could not be checked against the schema ({type(exc).__name__})"]
    texts = list(dict.fromkeys(_error_text(error) for error in errors))
    return texts[:MAX_VIOLATIONS]


def non_finite(value: Any) -> list[str]:
    """
    The NaN / Infinity numbers of a call, as violations: JSON has none, but Python's parser reads them (NaN, Infinity
    in a model's text arguments) and a schema bound never catches them (NaN < 0 and NaN > 1 are both false; the T14
    fuzz). Walked without recursion (a deep nest is cheap); the first MAX_VIOLATIONS only.
    """
    found: list[str] = []
    stack: list[tuple[Any, tuple]] = [(value, ())]
    while stack and len(found) < MAX_VIOLATIONS:
        item, where = stack.pop()
        if isinstance(item, float) and not math.isfinite(item):
            found.append(f"`{_path(where) or 'arguments'}` must be a finite number (got {item})")
        elif isinstance(item, dict):
            stack.extend((child, (*where, key)) for key, child in reversed(list(item.items())))
        elif isinstance(item, list):
            stack.extend((child, (*where, index)) for index, child in reversed(list(enumerate(item))))
    return found


def _validator(schema: Mapping[str, Any], cache: bool):
    """A Draft 2020-12 validator; the tools' own schemas (frozen once, definition.frozen_schema) are compiled once."""
    cached = _VALIDATORS.get(id(schema)) if cache else None
    if cached is not None and cached[0] is schema:
        return cached[1]
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(schema)
    if cache:
        if len(_VALIDATORS) > 2048:
            _VALIDATORS.clear()
        _VALIDATORS[id(schema)] = (schema, validator)
    return validator


def _allows_null(schema: Any) -> bool:
    """True when a property's schema says null explicitly (type "null", or null among its types / enum values)."""
    if not isinstance(schema, Mapping):
        return False
    kind = schema.get("type")
    return kind == "null" or (isinstance(kind, list) and "null" in kind) or None in (schema.get("enum") or [])


def without_optional_nulls(value: Any, schema: Any) -> Any:
    """
    The value as validated AND as the tool receives it (strict mode): object properties given as null left out when
    they are optional and their schema does not allow null (an undeclared one only under additionalProperties
    false), at every depth (nested objects, the items of arrays).
    The same object when nothing is left out; never modified in place (the model's call stays as written). A schema
    `default` is not injected: the tools keep their own defaults.
    """
    if isinstance(value, list) and isinstance(schema, Mapping) and isinstance(schema.get("items"), Mapping):
        items = [without_optional_nulls(item, schema["items"]) for item in value]
        return items if any(new is not old for new, old in zip(items, value)) else value
    if not isinstance(value, dict) or not isinstance(schema, Mapping):
        return value
    properties = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
    extra = schema.get("additionalProperties")
    required = set(schema.get("required") or [])
    cleaned, changed = {}, False
    for name, item in value.items():
        spec = properties.get(name, extra if isinstance(extra, Mapping) else None)
        # an undeclared name accepts anything (null included) unless additionalProperties is false
        anything = spec is None and name not in properties and extra is not False
        if item is None and name not in required and not anything and not _allows_null(spec):
            changed = True
            continue
        new = without_optional_nulls(item, spec) if isinstance(spec, Mapping) else item
        changed = changed or new is not item
        cleaned[name] = new
    return cleaned if changed else value


def _dropped(before: Any, after: Any, prefix: str = "") -> list[str]:
    """The names (dotted, [i] for array items) of the nulls without_optional_nulls left out, for the trace."""
    if isinstance(before, list) and isinstance(after, list):
        return [name for index, (old, new) in enumerate(zip(before, after)) if old is not new
                for name in _dropped(old, new, f"{prefix}[{index}]")]
    if not isinstance(before, dict) or not isinstance(after, dict):
        return []
    names = []
    for name, item in before.items():
        label = f"{prefix}.{name}" if prefix else str(name)
        if name not in after:
            names.append(label)
        elif after[name] is not item:
            names.extend(_dropped(item, after[name], label))
    return names


def _path(parts) -> str:
    text = ""
    for part in parts:
        text += f"[{part}]" if isinstance(part, int) else (f".{part}" if text else str(part))
    return text


def _kind(schema: Any) -> str:
    """A property's expected type in a few words."""
    if not isinstance(schema, Mapping):
        return "any"
    if isinstance(schema.get("enum"), list):
        return "one of " + ", ".join(map(str, schema["enum"][:MAX_ENUM_SHOWN]))
    kind = schema.get("type")
    if isinstance(kind, list):
        return " or ".join(map(str, kind))
    if kind == "array" and isinstance(schema.get("items"), Mapping) and schema["items"].get("type"):
        return f"array of {schema['items']['type']}"
    if kind == "object" and isinstance(schema.get("properties"), Mapping):
        return f"object {compact_shape(schema, 160)}"
    return str(kind or "any")


def _json_kind(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return {str: "string", list: "array", dict: "object", type(None): "null"}.get(type(value), type(value).__name__)


def _short(value: Any, limit: int = 60) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def _error_text(error) -> str:
    """One jsonschema error as a short line naming the argument and the expected shape."""
    where = _path(error.absolute_path)
    kind = error.validator
    schema = error.schema if isinstance(error.schema, Mapping) else {}
    if kind == "required":
        instance = error.instance if isinstance(error.instance, dict) else {}
        missing = [name for name in error.validator_value if name not in instance] or list(error.validator_value)
        properties = schema.get("properties") or {}
        kinds = {name: _kind(properties.get(name)) for name in missing}
        return "; ".join(f"missing required argument `{_path([*error.absolute_path, name])}`"
                         + (f" ({kinds[name]})" if kinds[name] != "any" else "") for name in missing)
    if kind == "type":
        return f"`{where or 'arguments'}` must be {_kind(schema)} (got {_json_kind(error.instance)})"
    if kind == "enum":
        values = list(error.validator_value)
        shown = ", ".join(map(str, values[:MAX_ENUM_SHOWN])) + (", ..." if len(values) > MAX_ENUM_SHOWN else "")
        return f"`{where or 'arguments'}` must be one of: {shown} (got {_short(error.instance)})"
    if kind == "additionalProperties" and isinstance(error.instance, dict):
        known = list((schema.get("properties") or {}).keys())
        extra = [name for name in error.instance if name not in known]
        target = f" in `{where}`" if where else ""
        return (f"unknown argument{'s' if len(extra) > 1 else ''} {', '.join(f'`{name}`' for name in extra)}{target}"
                f" (accepted: {', '.join(known) or 'none'})")
    message = str(error.message)
    message = message if len(message) <= 160 else message[:160] + "..."
    return f"`{where or 'arguments'}`: {message}"


def _problem_text(problem: str) -> str:
    """A schema_problems() code as a line (validation without jsonschema)."""
    code, _, name = problem.partition(":")
    return {"missing": f"missing required argument `{name}`", "type": f"`{name}` has the wrong type",
            "enum": f"`{name}` is not one of the allowed values"}.get(code, problem)


# --------------------------------------------------------------------------- #
# Structured results (ToolResult.structured, MCP structuredContent)
# --------------------------------------------------------------------------- #

def output_schemas_for(tool: Any, operation: str = "") -> list[Mapping[str, Any]]:
    """
    The schemas a structured result must satisfy: the operation's own output schema (when the call names an operation
    that declares one) and the schema the tool advertises (Tool.definition().output_schema, the MCP outputSchema that
    every structured result must conform to); [] when neither is declared.
    """
    schemas: list[Mapping[str, Any]] = []
    if operation:
        spec = operation_specs(tool).get(operation)
        if spec is not None and spec.output_schema:
            schemas.append(spec.output_schema)
    definition = tool.definition() if callable(getattr(tool, "definition", None)) else None
    advertised = getattr(definition, "output_schema", None)
    if isinstance(advertised, Mapping) and all(advertised != schema for schema in schemas):
        schemas.append(advertised)
    return schemas


def check_structured(tool: Any, result: Any, mode: str = OUTPUT_WARN, operation: str = "") -> Any:
    """
    The result with its structured payload checked: the ONE output check (the agent loop with
    agent.tool_output_validation, the MCP server always "strict"). "off" nothing; "warn" (the loop's default) an
    invalid payload is dropped from the result (nothing downstream receives structured content that contradicts the
    advertised schema) with one warning per tool in the log, the text output unchanged; "strict" an invalid payload
    turns the result into an execution error. A payload must be a JSON object (MCP structuredContent); with no output
    schema only that is checked.
    """
    structured = getattr(result, "structured", None)
    if structured is None or mode == OUTPUT_OFF or not getattr(result, "ok", False):
        return result
    problems = ["the structured result must be a JSON object"] if not isinstance(structured, dict) else list(
        dict.fromkeys(problem for schema in output_schemas_for(tool, operation)
                      for problem in violations(structured, schema, cache=True, arguments=False)))[:MAX_VIOLATIONS]
    if not problems:
        return result
    name = getattr(tool, "name", "") or type(tool).__name__
    text = f"structured result of {name} does not match its output schema: " + "; ".join(problems)
    if mode == OUTPUT_STRICT:
        from engine.tools.framework.base import ToolResult

        return ToolResult.failure(text)
    if name not in _WARNED:
        _WARNED.add(name)
        logger.warning("%s (structured payload dropped)", text)
    result.structured = None
    return result
