"""
Structured answers (docs/SDK_PLAN.md section 5): ask_structured(prompt, schema) -> StructuredResult.

The schema travels with the turn (the model is told the format up front), then the engine converts the answer
(POST /api/chat/{id}/structured-output: validated against the schema, with its own retries). The SDK validates the
value again (a pydantic model when one is given, else the JSON schema's types / required / enum) and on failure
makes ONE repair turn with the validation errors, then raises StructuredOutputError: never a silently wrong object.
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from carlegid_sdk.options import CarlEgidOptions

JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict,
              "null": type(None)}


class StructuredOutputError(Exception):
    def __init__(self, message: str, errors: list[str], raw: Any = None):
        super().__init__(f"{message}: {'; '.join(errors)}" if errors else message)
        self.errors, self.raw = errors, raw


@dataclass
class StructuredResult:
    value: Any
    raw: str                                               # the answer's text
    attempts: int
    conversation_id: str | None
    errors: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Schemas and validation
# --------------------------------------------------------------------------- #

def schema_of(schema: Any) -> dict:
    """A JSON schema, or the one of a pydantic model class."""
    if isinstance(schema, dict):
        return schema
    if hasattr(schema, "model_json_schema"):
        return schema.model_json_schema()
    raise TypeError("schema must be a JSON schema (dict) or a pydantic model class")


def schema_errors(value: Any, schema: dict, where: str = "$") -> list[str]:
    """The problems of `value` against the common part of a JSON schema (type, required, properties, items, enum)."""
    errors: list[str] = []
    kinds = schema.get("type")
    if kinds:
        names = kinds if isinstance(kinds, list) else [kinds]
        accepted: list[type] = []
        for name in names:
            kind = JSON_TYPES.get(name, object)
            accepted.extend(kind if isinstance(kind, tuple) else (kind,))
        wrong_bool = isinstance(value, bool) and "boolean" not in names
        if not isinstance(value, tuple(accepted)) or wrong_bool:
            return [f"{where}: expected {' or '.join(names)}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: not one of {schema['enum']}")
    if isinstance(value, dict):
        errors += [f"{where}.{name}: missing" for name in schema.get("required", []) if name not in value]
        for name, sub in (schema.get("properties") or {}).items():
            if name in value and isinstance(sub, dict):
                errors += schema_errors(value[name], sub, f"{where}.{name}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            errors += schema_errors(item, schema["items"], f"{where}[{index}]")
    return errors


def validated(value: Any, schema: Any) -> tuple[Any, list[str]]:
    """(the object, []) or (None, errors): a pydantic model builds its instance."""
    if hasattr(schema, "model_validate"):
        try:
            return schema.model_validate(value), []
        except Exception as exc:                           # pydantic.ValidationError (pydantic is optional)
            return None, [str(exc)]
    errors = schema_errors(value, schema_of(schema))
    return (None, errors) if errors else (value, [])


# --------------------------------------------------------------------------- #
# The call
# --------------------------------------------------------------------------- #

def _format_note(schema: dict) -> str:
    return ("\n\nAnswer with JSON only, following this JSON schema:\n```json\n"
            + json.dumps(schema, ensure_ascii=False) + "\n```")


async def ask_structured(prompt: str, schema: Any, options: CarlEgidOptions | None = None,
                         transport: Any = None) -> StructuredResult:
    from carlegid_sdk.session import CarlEgidClient

    json_schema = schema_of(schema)
    async with CarlEgidClient(options, transport) as client:
        result = await client.ask(prompt + _format_note(json_schema))
        errors: list[str] = []
        for attempt in (1, 2):
            if result is None or result.is_error or not client.conversation_id:
                raise StructuredOutputError("The turn failed", [getattr(result, "error", "") or "no answer"])
            path = f"/api/chat/{urllib.parse.quote(client.conversation_id, safe='')}/structured-output"
            answer = await asyncio.to_thread(client.transport.request, "POST", path, {"output_schema": json_schema})
            answer = answer if isinstance(answer, dict) else {}
            errors = [str(e) for e in answer.get("errors") or []]
            value = None
            if answer.get("ok"):
                value, errors = validated(answer.get("data"), schema)
            if not errors:
                return StructuredResult(value, result.result, attempt, client.conversation_id)
            if attempt == 1:                               # ONE repair turn with the errors
                result = await client.ask("Your answer did not follow the schema: " + "; ".join(errors)[:2000]
                                          + _format_note(json_schema))
        raise StructuredOutputError("The answer does not follow the schema", errors, result.result if result else None)
