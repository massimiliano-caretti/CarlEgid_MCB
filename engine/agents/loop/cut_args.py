"""
The arguments of a tool call that was cut in the middle, read as far as they go (agent.cut_write_resume,
engine/agents/loop/cut_write.py). Pure functions on text; nothing is guessed or repaired:

  from_json(text)   the arguments as streamed by llama-server or an OpenAI-compatible / Anthropic endpoint:
                    '{"path": "a.py", "content": "import os\\nde'
  from_text(text)   the raw text of a call as the model wrote it: Qwen's XML (<tool_call><function=x><parameter=y>...)
                    or the JSON form (<tool_call>{"name": ..., "arguments": {...}})

Both answer a CutCall: the tool's name, the arguments that are whole, and the ONE string argument that was still open
with the text it had (an escape cut in half, "\\" or "\\u00", is left out), or the last one written when the cut came
right after it. None when the call is whole or was cut before a value began. A path cut in half is the open argument,
so it is never taken for a path.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

CALL_OPEN, CALL_CLOSE = "<tool_call>", "</tool_call>"
FUNCTION = re.compile(r"\s*<function=([\w.-]+)>")
PARAMETER = re.compile(r"\s*<parameter=([\w.-]+)>")
PARAMETER_CLOSE = "</parameter>"
HALF_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*(\\(?:u[0-9a-fA-F]{0,3})?)\Z")      # after an even run of backslashes
_DECODER = json.JSONDecoder(strict=False)                 # raw newlines inside strings, as small models write code
_SPACE = re.compile(r"\s*")


@dataclass(frozen=True)
class CutCall:
    name: str
    arguments: dict[str, Any]          # the whole ones
    key: str                           # the argument that was being written
    text: str                          # what it had


def _open_string(raw: str) -> str | None:
    """The text of a JSON string whose closing quote never came."""
    half = HALF_ESCAPE.search(raw)
    if half:
        raw = raw[:half.start(1)]
    try:
        text = _DECODER.decode(f'"{raw}"')
    except (json.JSONDecodeError, RecursionError):
        return None
    if text and 0xD800 <= ord(text[-1]) <= 0xDBFF:         # the first half of a surrogate pair
        text = text[:-1]
    return text


def _open_object(text: str, at: int) -> tuple[dict[str, Any], str, Any] | None:
    """(whole values, the open key, its open value) of the object that starts at `at` and never ends. The open value
    is a string's text, or the same triple for an object. None = whole, malformed, or cut outside a value."""
    whole: dict[str, Any] = {}
    at = _SPACE.match(text, at + 1).end()
    while at < len(text) and text[at] == '"':
        try:
            key, at = _DECODER.raw_decode(text, at)
        except json.JSONDecodeError:
            return None                                    # cut inside a key
        at = _SPACE.match(text, at).end()
        if text[at:at + 1] != ":":
            return None
        at = _SPACE.match(text, at + 1).end()
        try:
            whole[key], end = _DECODER.raw_decode(text, at)
        except (json.JSONDecodeError, RecursionError):
            if text[at:at + 1] == '"':
                value = _open_string(text[at + 1:])
            else:
                value = _open_object(text, at) if text[at:at + 1] == "{" else None
            return None if value is None else (whole, key, value)
        at = _SPACE.match(text, end).end()
        if at >= len(text):                                # cut right after a whole value: it was the last one written
            value = whole.pop(key)
            return whole, key, value
        if text[at:at + 1] != ",":
            return None
        at = _SPACE.match(text, at + 1).end()
    return None


def from_json(name: str, text: str) -> CutCall | None:
    start = _SPACE.match(text or "").end()
    found = _open_object(text, start) if (text or "")[start:start + 1] == "{" else None
    return CutCall(name, *found) if found is not None and isinstance(found[2], str) else None


def _from_xml(text: str) -> CutCall | None:
    function = FUNCTION.match(text)
    if function is None:
        return None
    whole: dict[str, Any] = {}
    at, last = function.end(), ""
    while (parameter := PARAMETER.match(text, at)) is not None:
        end = text.find(PARAMETER_CLOSE, parameter.end())
        value = text[parameter.end():end if end >= 0 else len(text)].removeprefix("\n")
        if end < 0:
            return CutCall(function.group(1), whole, parameter.group(1), value)
        last = parameter.group(1)
        whole[last] = value.removesuffix("\n")
        at = end + len(PARAMETER_CLOSE)
    return CutCall(function.group(1), whole, last, whole.pop(last)) if last else None


def open_call(text: str) -> int:
    """Where the call that never closed begins in a raw answer (-1 = none)."""
    return (text or "").find(CALL_OPEN, (text or "").rfind(CALL_CLOSE) + 1)


def from_text(text: str) -> CutCall | None:
    start = open_call(text)
    if start < 0:
        return None
    body = text[start + len(CALL_OPEN):].lstrip()
    if not body.startswith("{"):
        return _from_xml(body)
    found = _open_object(body, 0)
    if found is None or not isinstance(found[2], tuple) or found[1] not in ("arguments", "parameters"):
        return None
    name, (whole, key, value) = found[0].get("name"), found[2]
    return CutCall(name, whole, key, value) if isinstance(name, str) and isinstance(value, str) else None


__all__ = ["CALL_OPEN", "CutCall", "from_json", "from_text", "open_call"]
