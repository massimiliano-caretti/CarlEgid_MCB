"""
Structured answers of side questions: JSON constrained by a schema (Ollama `format`).

Side questions of the agent (requirements extraction, judgements, classifications...) parse free text today, and a
small model drifts from the requested format often enough to matter. Ollama (and llama-server, mapped in
engine/llm/backends/llamacpp/) can constrain decoding to a JSON schema: the answer is valid JSON by construction.

    data = await ask_json(client, model, messages, schema, options, retries=1)   # dict | None

The answer is parsed (code fences and text around the object tolerated: a backend that ignores `format` still
works most of the time), then validated minimally against the schema: required keys, the JSON type of each
declared property, enums, the type of array items. On a failure the question is asked again once (`retries`) with
the problem appended AFTER the previous messages (prefix extension: the backend reuses its prompt cache). None when
no valid answer is obtained or the client fails: callers keep their free-text fallback. Never raises.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,), "array": (list,),
    "object": (dict,), "null": (type(None),),
}
FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
RETRY_NOTE = ("Your previous answer was not valid ({problem}). Answer again with ONLY a JSON object that matches "
              "this schema, no other text:\n{schema}")


def parse_json_object(text: str) -> dict | None:
    """The JSON object in a model answer (whole text, a code fence, or the outermost {...}); None if absent."""
    text = (text or "").strip()
    candidates = [text]
    candidates += [match.group(1).strip() for match in FENCE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict):
            return value
    return None


def _type_ok(value: Any, expected: Any) -> bool:
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        types = JSON_TYPES.get(str(name))
        if types is None:
            return True                                    # unknown type keyword: not checked
        if isinstance(value, bool) and name in ("integer", "number"):
            continue                                       # bool is an int in Python, not in JSON
        if isinstance(value, types):
            return True
    return False


def validate(data: Any, schema: dict | None) -> str:
    """"" when `data` satisfies the minimal checks of `schema`, else the first problem (English)."""
    if not isinstance(schema, dict) or not schema:
        return ""
    if schema.get("type") and not _type_ok(data, schema["type"]):
        return f"expected a JSON {schema['type']}"
    if not isinstance(data, dict):
        return ""
    for key in schema.get("required") or []:
        if key not in data:
            return f"missing key \"{key}\""
    for key, spec in (schema.get("properties") or {}).items():
        if key not in data or not isinstance(spec, dict):
            continue
        value = data[key]
        if spec.get("type") and not _type_ok(value, spec["type"]):
            return f"\"{key}\" must be of type {spec['type']}"
        if isinstance(spec.get("enum"), list) and value not in spec["enum"]:
            return f"\"{key}\" must be one of {spec['enum']}"
        items = spec.get("items")
        if isinstance(value, list) and isinstance(items, dict):
            for item in value:
                if items.get("type") and not _type_ok(item, items["type"]):
                    return f"items of \"{key}\" must be of type {items['type']}"
                problem = validate(item, items) if isinstance(item, dict) else ""
                if problem:
                    return f"in \"{key}\": {problem}"
        elif isinstance(value, dict) and spec.get("properties"):
            problem = validate(value, spec)
            if problem:
                return f"in \"{key}\": {problem}"
    return ""


async def ask_json(client, model: str, messages: list[dict], schema: dict, options: dict | None = None,
                   retries: int = 1, *, think: bool | None = False) -> dict | None:
    """
    Asks with `format=schema` and returns the validated object, or None (client error, unparsable or invalid
    answer after the retries). `messages` is not modified.
    """
    history = list(messages or [])
    attempts = max(0, int(retries or 0)) + 1
    for attempt in range(attempts):
        try:
            reply = await client.chat(model, history, think=think, options=options, format=schema)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Structured side question failed: %s", exc)
            return None
        content = str((reply or {}).get("content") or "")
        data = parse_json_object(content)
        problem = "not a JSON object" if data is None else validate(data, schema)
        if not problem:
            return data
        logger.info("Structured answer rejected (attempt %d/%d): %s", attempt + 1, attempts, problem)
        history += [{"role": "assistant", "content": content[:4000]},
                    {"role": "user", "content": RETRY_NOTE.format(problem=problem,
                                                                  schema=json.dumps(schema, ensure_ascii=False)[:3000])}]
    return None
