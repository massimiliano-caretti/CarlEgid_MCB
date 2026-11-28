"""
The JSON Schema subset each model server accepts in a tool definition, applied to the function-calling tools
(definition.function_tool) right before a request leaves for that server.

A keyword the server cannot carry is never lost silently: it is either KEPT (the server shows the raw schema to the
model) or MOVED into the description text of the property it belongs to ("minimum 1", "default: 10", "format:
date-time", "one of: ..."), so the model still reads it; the call is still validated against the full schema by
CarlEgid itself (arguments.check_arguments). Each tool whose schema was rewritten (or carries keywords a server only
partly honours) is logged once per server.

Per server (sources checked 2026-10-14):

  ollama     api/types.go of github.com/ollama/ollama (main; installed 0.34.0): the request is decoded into Go structs,
             so every other key disappears before the model template sees the tools.
               parameters (ToolFunctionParameters): type, $defs, items, required, properties
               each property (ToolProperty):        anyOf, type, items, description, enum, properties, required
               `items` is decoded as `any`: an array's item schema travels whole.
             MOVED: every other keyword of a property (default, minimum/maximum, exclusive*, multipleOf, minLength,
             maxLength, pattern, format, minItems/maxItems, uniqueItems, const, oneOf, allOf, not, examples, $ref...)
             into its description; the parameter-level ones (oneOf / anyOf / allOf / not / minProperties /
             dependentRequired...) into the tool's description. Annotation-only keywords are dropped without text and
             only logged: title, $comment, $schema, $id, deprecated, readOnly, writeOnly, and additionalProperties /
             unevaluatedProperties (CarlEgid enforces them; the model sees the declared properties).
  llamacpp   llama-server with --jinja (engine/llm/backends/llamacpp/server_args.py): the tools JSON is given as is to
             the model's chat template, so the model reads every keyword: KEPT. The tool-call grammar
             (common/json-schema-to-grammar, grammars/README.md "JSON Schema to GBNF") skips some silently: uniqueItems,
             contains/minContains/maxContains, not, if/then/else, dependentSchemas, patternProperties, nested $ref,
             minimum/maximum on "number" (integers only), format uri/email; properties mixed with anyOf/oneOf. These
             are logged (not enforced by the grammar; CarlEgid's validation still enforces them).
  steering   the directional-steering backend (engine/llm/activation_steering) renders the tools with the model's
             Hugging Face chat template: the JSON as is, KEPT.

A schema with nothing to move is returned as the SAME object, so the request is byte-identical to the one sent before
this step existed (prompt cache contract); agent.tool_schema_subset off sends every schema as declared.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Mapping

logger = logging.getLogger(__name__)

OLLAMA, LLAMACPP, STEERING = "ollama", "llamacpp", "steering"

OLLAMA_PARAMETERS = frozenset({"type", "$defs", "items", "required", "properties"})
OLLAMA_PROPERTY = frozenset({"anyOf", "type", "items", "description", "enum", "properties", "required"})
# Annotations with no meaning for the model (or enforced by CarlEgid's validation): dropped, logged, no text
SILENT = frozenset({"title", "$comment", "$schema", "$id", "deprecated", "readOnly", "writeOnly",
                    "additionalProperties", "unevaluatedProperties"})
LLAMACPP_GRAMMAR_SKIPS = frozenset({"uniqueItems", "contains", "minContains", "maxContains", "not", "if", "then", "else",
                                    "dependentSchemas", "patternProperties"})
MAX_NOTE_CHARS = 300

_LOGGED: set[tuple[str, str, frozenset]] = set()
_CACHE: dict[tuple[str, int], tuple[Any, dict | None]] = {}


def provider_tools(tools: list[dict] | None, provider: str, enabled: bool = True) -> list[dict] | None:
    """
    The function-calling tools as `provider` can carry them (module docstring). The same list object when nothing
    changes (nothing to move, a server that keeps everything, or the step turned off).
    """
    if not tools or not enabled:
        return tools
    changed = False
    adapted = []
    for tool in tools:
        new = _adapt_tool(tool, provider)
        changed = changed or new is not tool
        adapted.append(new)
    return adapted if changed else tools


def _adapt_tool(tool: Any, provider: str) -> Any:
    function = tool.get("function") if isinstance(tool, Mapping) else None
    schema = function.get("parameters") if isinstance(function, Mapping) else None
    if not isinstance(schema, Mapping):
        return tool
    name = str(function.get("name") or "")
    key = (provider, id(schema))
    cached = _CACHE.get(key)
    if cached is None or cached[0] is not schema:
        cached = (schema, _rewrite(schema, provider, name))
        if len(_CACHE) > 4096:
            _CACHE.clear()
        _CACHE[key] = cached
    rewrite = cached[1]
    if rewrite is None:
        return tool
    description = str(function.get("description") or "")
    if rewrite["note"]:
        description = f"{description} ({rewrite['note']})" if description else rewrite["note"]
    return {**tool, "function": {**function, "description": description, "parameters": rewrite["schema"]}}


def _rewrite(schema: Mapping[str, Any], provider: str, name: str) -> dict | None:
    """{"schema", "note"} for a schema the provider cannot carry whole; None = send it as it is."""
    if provider == LLAMACPP:
        skipped = sorted(_grammar_skips(schema))
        _log_once(provider, name, skipped, "kept (the template shows them) but not enforced by llama.cpp's grammar")
        return None
    if provider != OLLAMA:
        return None
    moved: list[str] = []
    silent: list[str] = []
    new_schema = {key: value for key, value in schema.items() if key in OLLAMA_PARAMETERS}
    notes = _notes({key: value for key, value in schema.items() if key not in OLLAMA_PARAMETERS}, moved, silent)
    properties = schema.get("properties")
    if isinstance(properties, Mapping):
        new_properties = _properties(properties, moved, silent)
        if new_properties is not properties:
            new_schema["properties"] = new_properties
    if not moved:
        _log_once(provider, name, silent, "dropped by the server (annotations only)")
        return None
    _log_once(provider, name, sorted(set(moved)), "moved into the descriptions")
    # Keep the declared key order and the untouched values (only rewritten parts are new objects)
    rebuilt = {key: new_schema[key] for key in schema if key in new_schema}
    return {"schema": rebuilt, "note": "; ".join(notes)}


def _properties(properties: Mapping[str, Any], moved: list[str], silent: list[str]) -> Mapping[str, Any]:
    """Each property in the ToolProperty subset; the same mapping when none changes."""
    result = {}
    changed = False
    for name, spec in properties.items():
        new = _property(spec, moved, silent) if isinstance(spec, Mapping) else spec
        changed = changed or new is not spec
        result[name] = new
    return result if changed else properties


def _property(spec: Mapping[str, Any], moved: list[str], silent: list[str]) -> Mapping[str, Any]:
    extra = {key: value for key, value in spec.items() if key not in OLLAMA_PROPERTY}
    before = len(moved)
    notes = _notes(extra, moved, silent)
    new = {key: value for key, value in spec.items() if key in OLLAMA_PROPERTY}
    nested = spec.get("properties")
    if isinstance(nested, Mapping):
        rewritten = _properties(nested, moved, silent)
        if rewritten is not nested:
            new["properties"] = rewritten
    options = spec.get("anyOf")
    if isinstance(options, list):
        rewritten_options = [_property(option, moved, silent) if isinstance(option, Mapping) else option
                             for option in options]
        if any(a is not b for a, b in zip(rewritten_options, options)):
            new["anyOf"] = rewritten_options
    if len(moved) == before and all(new.get(key) is spec.get(key) for key in ("properties", "anyOf")):
        return spec                                   # nothing for the model was lost here: unchanged
    if notes:
        text = "; ".join(notes)
        description = str(spec.get("description") or "")
        new["description"] = f"{description} ({text})" if description else text
    return {key: new[key] for key in [*spec, "description"] if key in new}


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    return text if len(text) <= MAX_NOTE_CHARS else text[:MAX_NOTE_CHARS] + "..."


def _notes(extra: Mapping[str, Any], moved: list[str], silent: list[str]) -> list[str]:
    """Text for the keywords a server drops (the moved ones recorded in `moved`, the silent ones in `silent`)."""
    notes = []
    words = {"minimum": "minimum {}", "maximum": "maximum {}", "exclusiveMinimum": "greater than {}",
             "exclusiveMaximum": "less than {}", "multipleOf": "multiple of {}", "minLength": "at least {} characters",
             "maxLength": "at most {} characters", "minItems": "at least {} items", "maxItems": "at most {} items",
             "minProperties": "at least {} keys", "maxProperties": "at most {} keys", "format": "format: {}",
             "pattern": "pattern: {}"}
    for key, value in extra.items():
        if key in SILENT:
            silent.append(key)
            continue
        moved.append(key)
        if key == "default":
            notes.append(f"default: {_short(value)}")
        elif key in words:
            notes.append(words[key].format(value if isinstance(value, (int, float, str)) else _short(value)))
        elif key == "uniqueItems":
            if value:
                notes.append("items must be unique")
        elif key == "const":
            notes.append(f"must be {_short(value)}")
        elif key == "examples" and isinstance(value, list):
            notes.append("e.g. " + ", ".join(_short(item) for item in value[:3]))
        elif key in ("oneOf", "anyOf", "allOf") and isinstance(value, list):
            label = {"oneOf": "exactly one of", "anyOf": "any of", "allOf": "all of"}[key]
            notes.append(f"{label}: " + " | ".join(_short(item) for item in value))
        elif key == "$ref":
            notes.append(f"shape: {value}")
        else:
            notes.append(f"{key}: {_short(value)}")
    return notes


def _grammar_skips(schema: Any, depth: int = 0) -> set[str]:
    """Keywords anywhere in a schema that llama.cpp's grammar conversion skips (logged only)."""
    found: set[str] = set()
    if not isinstance(schema, Mapping) or depth > 20:
        return found
    found |= {key for key in schema if key in LLAMACPP_GRAMMAR_SKIPS}
    if schema.get("type") == "number" and any(key in schema for key in ("minimum", "maximum", "exclusiveMinimum",
                                                                        "exclusiveMaximum")):
        found.add("number bounds")
    if schema.get("format") in ("uri", "email"):
        found.add(f"format {schema['format']}")
    if "$ref" in schema and depth > 1:
        found.add("nested $ref")
    for value in schema.values():
        children = value.values() if isinstance(value, Mapping) else value if isinstance(value, list) else ()
        for child in children:
            found |= _grammar_skips(child, depth + 1)
    return found


def _log_once(provider: str, name: str, keywords: list[str], what: str) -> None:
    if not keywords:
        return
    key = (provider, name, frozenset(keywords))
    if key in _LOGGED:
        return
    _LOGGED.add(key)
    logger.info("Tool %s for %s: %s %s", name, provider, ", ".join(keywords), what)
