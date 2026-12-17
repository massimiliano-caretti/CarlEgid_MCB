"""
Arguments of a tool call checked against the tool's input schema: the ONE place CarlEgid does it (the agent loop calls
check_arguments() for every call before anything reads the arguments; the telemetry and the constrained recovery
read the same schema_problems()).

Policy (unchanged from before the canonical tool model, deliberate for small local models):
  - normalisation: a value in the wrong JSON type but with the right content is converted to the schema's type
    (coerce_value: "12" -> 12 for an integer, "notes.txt" -> ["notes.txt"] for an array, "true" -> True...). The
    model's own call stays as written in the history (prompt cache): the call gets a NEW dictionary.
  - arguments that are not a JSON object (malformed JSON, INVALID_ARGUMENTS_KEY) are refused before the tool runs:
    a protocol error (ToolResult.error_kind "protocol").
  - schema problems that remain after the normalisation (a required argument missing, a wrong type, a value outside
    the enum) are REPORTED (ArgumentCheck.problems: trace, telemetry, constrained recovery);
  - a tool's own words (Tool.choice_words, optional) are mapped onto its declared choices first ("bosco" -> "forest"
    for create_3d_scene's setting): what the tool can do is never refused for its wording;
  - strict mode (agent.tool_argument_validation "strict", the default; "report" = the behaviour before it): the
    whole input schema is the contract. Two more normalisations apply first, at every depth: an enum value written
    in another case ("Beam" -> "beam", only when exactly one value matches) and the conversions above inside nested
    objects; an optional argument given as null counts as absent and is left out (at every depth) of the arguments
    the tool runs with: the dict validated is the dict executed. What still violates the schema (missing required,
    wrong type, enum, additionalProperties false, nested shapes, the arguments of the operation chosen: operations.py)
    is listed in ArgumentCheck.violations, compact and model-readable (validation.py), and the caller refuses the
    call with ToolResult error_kind "invalid_input" so the model can retry (engine/agents/loop/argument_check.py).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

INVALID_ARGUMENTS_KEY = "__invalid_arguments__"     # a call whose JSON arguments could not be read even after repair


@dataclass
class ArgumentCheck:
    """check_arguments(): the arguments to run with, the names converted, the problems left (reported only)."""
    arguments: Any                       # normalised arguments (a malformed value is passed on untouched)
    converted: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    malformed: bool = False              # not a JSON object: refused before the tool runs
    violations: list[str] = field(default_factory=list)   # strict check: what violates the schema, model-readable
    operation: str = ""                  # the catalogue operation the call names (operations.py), "" = none
    expected: str = ""                   # the expected shape, for the refusal text (compact)
    dropped: list[str] = field(default_factory=list)      # strict: optional nulls left out (validation.py)

    def refusal(self, tool_name: str) -> str:
        """The text of a strict refusal (ToolResult.failure adds "ERROR: "); "" when nothing is violated."""
        if not self.violations:
            return ""
        text = f"invalid arguments for {tool_name}: " + "; ".join(self.violations) + "."
        if self.expected:
            text += f" Expected {self.expected}."
        return text + " Fix the arguments and repeat the call."


def check_arguments(arguments, schema, *, strict: bool = False, tool: Any = None) -> ArgumentCheck:
    """
    The arguments of one call normalised to the input schema, with what still does not match (module docstring).
    strict: the strict normalisations, and ArgumentCheck.violations filled (the caller refuses the call). tool: the
    Tool whose operation catalogue (operations.py) gives the per-operation shape of the arguments.
    """
    if not isinstance(arguments, dict) or INVALID_ARGUMENTS_KEY in arguments:
        return ArgumentCheck(arguments, malformed=True)          # passed on as it is: the loop refuses it
    worded = _tool_words(tool, arguments)
    coerced, converted = coerce_arguments(worded, schema, deep=strict)
    if worded is not arguments:
        converted = ["choice words", *converted]
    check = ArgumentCheck(coerced, converted, schema_problems(coerced, schema))
    if strict and isinstance(schema, dict):
        from engine.tools.framework.validation import strict_check

        strict_check(check, schema, tool, original=arguments)
    return check


def _tool_words(tool: Any, arguments: dict) -> dict:
    """
    The tool's own words mapped onto its declared choices before the check (Tool.choice_words, optional): a
    synonym or a value in the person's language that the tool knows ("forest" or "bosco e lago" for a setting) is
    the declared choice it means, so a call the tool can make is never refused for its wording. A NEW dict when
    something changed; the same one otherwise (and when the hook fails: the check then speaks).
    """
    words = getattr(tool, "choice_words", None)
    if not callable(words):
        return arguments
    try:
        mapped = words(arguments)
    except Exception:                                     # the strict check reports the arguments as written
        return arguments
    return mapped if isinstance(mapped, dict) and mapped != arguments else arguments


def tool_argument_check(tool: Any, arguments, strict: bool) -> ArgumentCheck:
    """check_arguments() for a Tool: its current input schema and operation catalogue (the loop, the MCP server)."""
    return check_arguments(arguments, tool.definition().input_schema, strict=strict, tool=tool)


def schema_types(schema) -> set[str]:
    """JSON types a parameter schema allows ({} when unknown)."""
    if not isinstance(schema, dict):
        return set()
    kind = schema.get("type")
    types = {kind} if isinstance(kind, str) else {k for k in kind if isinstance(k, str)} if isinstance(kind, list) else set()
    for key in ("anyOf", "oneOf"):
        for option in schema.get(key) or []:
            types |= schema_types(option)
    if not types and "enum" in schema:
        types = {type_name for value in schema["enum"] for type_name in (json_type(value),) if type_name}
    return types


def json_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "string" if isinstance(value, str) else ""


_INTEGER_TEXT = re.compile(r"[+-]?\d+")
_NUMBER_TEXT = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_BOOLEAN_TEXT = {"true": True, "false": False}


def _value_type(value) -> str:
    """JSON type of any value ("" for types JSON does not have)."""
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "null" if value is None else json_type(value)


def _fits(value, types: set[str]) -> bool:
    """True when the value already has one of the allowed JSON types (an integer fits "number")."""
    kind = _value_type(value)
    return kind in types or (kind == "integer" and "number" in types)


def _strict_json(text: str):
    """
    The text parsed as JSON (the whole text, nothing after it); None when it is not JSON. strict=False: a real newline
    inside a JSON string is what a model sends for a multi-line edit (both multi_edit calls of the v2 bench failed on it).
    """
    try:
        return json.loads(text, strict=False)
    except (json.JSONDecodeError, RecursionError):
        closed = closed_json(text)
        if closed is None:
            return None
        try:
            return json.loads(closed, strict=False)
        except (json.JSONDecodeError, RecursionError):
            return None


def closed_json(text: str) -> str | None:
    """
    A JSON object or list whose only fault is missing closing brackets at its very end, closed (live: create_midi's
    score of 422 characters ended "...}]}]" one "}" short, twice, 2026-10-18; the scan of 2026-10-25). Only closers
    are appended, in the order the openers ask for, and only when the text ends outside a string after a complete
    value; anything else (a missing comma, a cut string, a stray closer) -> None, the text stays invalid.
    """
    text = (text or "").rstrip()
    if not text or text[0] not in "{[" or text[-1] in ",:":
        return None
    stack, in_string, escaped = [], False, False
    for char in text:
        if in_string:
            escaped, in_string = (not escaped and char == "\\"), in_string and (escaped or char != '"')
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append("}" if char == "{" else "]")
        elif char in "}]":
            if not stack or stack.pop() != char:
                return None
    if in_string or not stack:
        return None
    return text + "".join(reversed(stack))


def _coerced_scalar(value, types: set[str]):
    """The value converted to an allowed non-array type, or the value itself when no conversion applies."""
    if isinstance(value, float) and "integer" in types and value.is_integer():
        return int(value)                                     # 3.0 for an integer parameter
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "string" in types:
        return str(value)                                     # 42 for a text parameter
    if not isinstance(value, str):
        return value
    text = value.strip()
    if "integer" in types and _INTEGER_TEXT.fullmatch(text):
        return int(text)
    if ("number" in types or "integer" in types) and _NUMBER_TEXT.fullmatch(text):
        number = float(text)
        if "integer" in types and number.is_integer():
            return int(number)
        if "number" in types:
            return number
    if "boolean" in types and text.lower() in _BOOLEAN_TEXT:
        return _BOOLEAN_TEXT[text.lower()]
    if "object" in types and text.startswith("{"):
        parsed = _strict_json(text)
        if isinstance(parsed, dict):
            return parsed
    return value


def _enum_case(value, schema):
    """
    A string enum value written in another case (or with spaces around), or in the singular / plural of a declared
    one (live 2026-10-24: show_to_user kind "image" for "images", twice in one turn): the one declared value it matches.
    """
    choices = schema.get("enum") if isinstance(schema, dict) else None
    if not isinstance(value, str) or not isinstance(choices, list) or value in choices:
        return value
    wanted = value.strip().lower()
    for same in (lambda c: c == wanted, lambda c: c in (wanted + "s", wanted + "es") or wanted in (c + "s", c + "es")):
        matches = [choice for choice in choices if isinstance(choice, str) and same(choice.lower())]
        if matches:
            return matches[0] if len(matches) == 1 else value
    return value


def _coerce_properties(value: dict, schema) -> dict:
    """An object's properties coerced against the object's schema (strict mode): the same dict when nothing changes."""
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict) or not value:
        return value
    coerced, changed = coerce_arguments(value, schema, deep=True)
    return coerced if changed else value


def coerce_value(value, schema, deep: bool = False):
    """
    One argument value made to fit its parameter schema when the model gave the right content in the wrong JSON type
    (small models do this constantly): a string for an array becomes the JSON list it spells or a one-item list
    (never its characters), another scalar for an array a one-item list, numeric strings numbers, "true"/"false"
    booleans, a JSON object string an object; array items are coerced against `items`. Values that already fit, or
    that cannot be converted, are returned as they are (the same object: the tool still decides and explains).
    deep (strict validation): an enum value in another case becomes the declared one, and the properties of nested
    objects are coerced too.
    """
    types = schema_types(schema)
    if not types or value is None:
        return value
    if deep:
        cased = _enum_case(value, schema)
        if cased is not value:
            return cased
    items_schema = schema.get("items") if isinstance(schema, dict) else None
    if _fits(value, types):
        if isinstance(value, list) and isinstance(items_schema, dict):
            items = [coerce_value(item, items_schema, deep) for item in value]
            return items if any(new is not old for new, old in zip(items, value)) else value
        if deep and isinstance(value, dict):
            return _coerce_properties(value, schema)
        return value
    converted = _coerced_scalar(value, types)
    if deep and isinstance(converted, dict) and converted is not value:
        return _coerce_properties(converted, schema)
    if converted is not value or "array" not in types:
        return converted
    if isinstance(value, str):
        text = value.strip()
        parsed = _strict_json(text) if text.startswith("[") else None
        items = parsed if isinstance(parsed, list) else ([value] if text else [])
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        items = [value]                                       # a boolean or an object for a list: a real mistake
    else:
        return value
    return [coerce_value(item, items_schema, deep) for item in items] if isinstance(items_schema, dict) else items


def coerce_arguments(arguments: dict, schema, deep: bool = False) -> tuple[dict, list[str]]:
    """
    (arguments fitted to the tool's JSON schema, names of the parameters that were converted). First-level
    properties only, the way the tools declare them. The input dictionary is never modified: it is the model's own
    call, kept as written in the conversation history (the prompt cache). Unknown parameters and calls with invalid
    JSON pass unchanged; with nothing to convert the same dictionary is returned. deep: see coerce_value.
    """
    if not isinstance(arguments, dict) or INVALID_ARGUMENTS_KEY in arguments or not isinstance(schema, dict):
        return arguments, []
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return arguments, []
    coerced: dict = {}
    changed: list[str] = []
    for name, value in arguments.items():
        spec = properties.get(name)
        try:
            new = coerce_value(value, spec, deep) if isinstance(spec, dict) else value
        except (ValueError, TypeError, OverflowError, RecursionError):
            new = value
        if new is not value:
            changed.append(name)
        coerced[name] = new
    return (coerced, changed) if changed else (arguments, [])


_JSON_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def schema_problems(arguments: dict, schema: dict | None) -> list[str]:
    """
    What does not match the tool's JSON schema: "missing:<name>", "type:<name>", "enum:<name>" (first-level
    properties only, the way the tools declare them). Unknown extra arguments are not a problem (tools ignore them).
    """
    if not isinstance(schema, dict) or not isinstance(arguments, dict):
        return []
    problems = [f"missing:{name}" for name in schema.get("required") or [] if name not in arguments]
    properties = schema.get("properties") or {}
    for name, value in arguments.items():
        spec = properties.get(name)
        if not isinstance(spec, dict):
            continue
        declared = spec.get("type")
        types = declared if isinstance(declared, list) else [declared] if declared else []
        checks = [_JSON_TYPES[kind] for kind in types if kind in _JSON_TYPES]
        if checks and value is not None and not any(check(value) for check in checks):
            problems.append(f"type:{name}")
        elif isinstance(spec.get("enum"), list) and value not in spec["enum"]:
            problems.append(f"enum:{name}")
    return problems
