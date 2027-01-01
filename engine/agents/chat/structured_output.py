"""
Final answer of a chat as JSON that follows a schema (`carlegid ask|run --output-schema FILE`).

The turn itself runs as usual (tools, permissions, the streamed answer): nothing of the agent loop changes and no
request of the turn carries a schema, so the prompts of a turn are the same with or without it. After the turn the
client asks for the structured form of the latest answer:

  1. one call to the model of that answer (the resident one: no model swap) with the answer and the schema, and the
     schema passed to Ollama as `format` (structured outputs: the server constrains the tokens to the schema);
  2. the reply is read with the JSON repair of the review findings (fenced blocks, trailing commas, single quotes,
     Python literals: engine/agents/review/findings.py extract_json);
  3. the value is validated against the schema (jsonschema when installed; otherwise the basic checks below: type,
     required properties, enum, properties and items recursively). One more call, with the errors, when it fails.

The answer is data, the schema too: neither can turn the call into anything else than "write this JSON".
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

MAX_SCHEMA_CHARS = 20_000
MAX_ANSWER_CHARS = 30_000
MAX_ERRORS = 8
ATTEMPTS = 2
OPTIONS = {"temperature": 0.0}

SYSTEM = ("You convert an answer into JSON. Write ONLY one JSON value that follows the JSON schema you are given, "
          "with the information of the answer (do not invent facts; use null or an empty value for what the answer "
          "does not say, when the schema allows it). No text before or after the JSON.")


class StructuredOutputError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def check_schema(schema: Any) -> dict:
    """The schema if it is usable (a JSON object, not too large), else StructuredOutputError."""
    if not isinstance(schema, dict) or not schema:
        raise StructuredOutputError("The output schema must be a JSON object")
    if len(json.dumps(schema, ensure_ascii=False)) > MAX_SCHEMA_CHARS:
        raise StructuredOutputError(f"The output schema is too large (more than {MAX_SCHEMA_CHARS} characters)")
    try:
        import jsonschema
        jsonschema.validators.validator_for(schema).check_schema(schema)
    except ImportError:
        pass
    except Exception as exc:                          # jsonschema.SchemaError and friends
        raise StructuredOutputError(f"Invalid output schema: {getattr(exc, 'message', exc)}") from exc
    return schema


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _type_ok(value: Any, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = _TYPES.get(kind)
    return expected is None or isinstance(value, expected)


def _basic_errors(value: Any, schema: dict, where: str = "$") -> list[str]:
    """A small subset of JSON Schema, used only when jsonschema is not installed."""
    errors: list[str] = []
    kinds = schema.get("type")
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if not any(_type_ok(value, str(kind)) for kind in kinds):
            return [f"{where}: expected {' or '.join(map(str, kinds))}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: not one of {schema['enum']}")
    if isinstance(value, dict):
        for key in schema.get("required") or []:
            if key not in value:
                errors.append(f"{where}: missing required property '{key}'")
        for key, sub in (schema.get("properties") or {}).items():
            if key in value and isinstance(sub, dict):
                errors += _basic_errors(value[key], sub, f"{where}.{key}")
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(schema.get("properties") or {}))
            if extra:
                errors.append(f"{where}: properties not allowed: {', '.join(extra)}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            errors += _basic_errors(item, schema["items"], f"{where}[{index}]")
    return errors


def validation_errors(value: Any, schema: dict) -> list[str]:
    """What does not follow the schema ([] = valid)."""
    try:
        import jsonschema
    except ImportError:
        return _basic_errors(value, schema)[:MAX_ERRORS]
    validator = jsonschema.validators.validator_for(schema)(schema)
    errors = []
    for error in sorted(validator.iter_errors(value), key=lambda e: list(e.absolute_path)):
        where = "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in error.absolute_path)
        errors.append(f"{where}: {error.message}")
    return errors[:MAX_ERRORS]


def read_json(text: str) -> tuple[bool, Any]:
    """(found, value) from the model's reply, repaired like the review findings."""
    stripped = (text or "").strip()
    try:
        return True, json.loads(stripped)
    except ValueError:
        pass
    from engine.agents.review.findings import extract_json

    value = extract_json(stripped)
    return (value is not None), value


# --------------------------------------------------------------------------- #
# The call
# --------------------------------------------------------------------------- #

def latest_answer(messages: list[dict]) -> dict | None:
    """The last assistant message with text (the final answer of the latest turn)."""
    for message in reversed(messages or []):
        if message.get("role") == "assistant" and str(message.get("content") or "").strip():
            return message
    return None


def _prompt(answer: str, schema: dict, errors: list[str]) -> list[dict]:
    text = answer if len(answer) <= MAX_ANSWER_CHARS else answer[:MAX_ANSWER_CHARS] + "\n[... answer cut]"
    user = (f"JSON schema:\n```json\n{json.dumps(schema, ensure_ascii=False, indent=1)}\n```\n\n"
            f"Answer to convert:\n<<<ANSWER\n{text}\n<<<END OF ANSWER>>>")
    if errors:
        user += "\n\nYour previous JSON did not follow the schema:\n" + "\n".join(f"- {e}" for e in errors)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


async def structure_answer(ollama, model: str, answer: str, schema: dict) -> dict:
    """
    {"ok", "data", "errors", "model", "attempts"}: the answer as JSON following the schema. ok=False with the errors
    (and the best value read, or None) when the model could not produce valid JSON in ATTEMPTS calls.
    """
    schema = check_schema(schema)
    errors: list[str] = []
    value: Any = None
    for attempt in range(1, ATTEMPTS + 1):
        reply = await ollama.chat(model, _prompt(answer, schema, errors), think=False, options=dict(OPTIONS),
                                  format=schema)
        found, value = read_json(str((reply or {}).get("content") or ""))
        errors = validation_errors(value, schema) if found else ["the reply is not JSON"]
        if not errors:
            return {"ok": True, "data": value, "errors": [], "model": model, "attempts": attempt}
        logger.info("Structured output attempt %d does not follow the schema: %s", attempt, errors[:3])
    return {"ok": False, "data": value, "errors": errors, "model": model, "attempts": ATTEMPTS}
