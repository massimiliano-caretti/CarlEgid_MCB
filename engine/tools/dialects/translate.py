"""Small argument helpers shared by the dialects' translators (pure functions, never raise on odd values)."""

from __future__ import annotations

import json
import math
import re

REGEX_SPECIALS = re.compile(r"([\\.^$|?*+()\[\]{}])")


def whole(value, low: int | None = None, high: int | None = None) -> int | None:
    """An integer from a model's number ("12", 12.0, 12.7 -> 12); None when it is not a number."""
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    number = int(number)
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return number


def seconds_up(value, low: int, high: int) -> int | None:
    """Seconds rounded up into [low, high] (a timeout); None when it is not a positive number."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not number > 0 or math.isinf(number):
        return None
    return min(high, max(low, math.ceil(number)))


def literal_pattern(text: str) -> str:
    """A literal string as a regular expression (only the characters every regex engine treats as special)."""
    return REGEX_SPECIALS.sub(r"\\\1", str(text))


def flag(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def json_list(value):
    """A list sent as a JSON string (some models do) read back; anything else unchanged."""
    if isinstance(value, str) and value.strip().startswith(("[", "{")):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def pruned(arguments: dict) -> dict:
    """The arguments without the keys left None (optional arguments the model did not give)."""
    return {key: value for key, value in arguments.items() if value is not None}


def option_value(options, key: str) -> str | None:
    """The value of `key=` in a search_code options string."""
    for word in str(options or "").replace(",", " ").split():
        name, _, value = word.partition("=")
        if name.strip().lower() == key and value:
            return value
    return None


# JSON Schema pieces of the standard tools' input schemas (the shape TypeBox / zod give: no additionalProperties)

def obj(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}


def string(text: str) -> dict:
    return {"type": "string", "description": text}


def number(text: str) -> dict:
    return {"type": "number", "description": text}


def boolean(text: str) -> dict:
    return {"type": "boolean", "description": text}
