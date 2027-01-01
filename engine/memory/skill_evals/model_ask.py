"""
One model call that answers JSON: the grader, the improver, the blind judge and its analysis, the trigger queries and
the description proposals all go through here. The call is an ordinary chat request of the engine's client (shared
GPU use, the residency rules), with a JSON schema as its format; an answer that is not the JSON asked is read once
more from its first {...} block, then refused (ModelAnswerError).
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Awaitable, Callable

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

OPTIONS = {"temperature": 0.2, "num_predict": 2048}
_BLOCK = re.compile(r"\{.*\}", re.DOTALL)

Ask = Callable[[str, list[dict], dict], Awaitable[dict]]


class ModelAnswerError(RuntimeError):
    """The model did not answer the JSON asked."""


def parse(text: str) -> dict:
    text = str(text or "").strip()
    for candidate in (text, *(_BLOCK.findall(text)[:1])):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise ModelAnswerError(f"not the JSON asked: {text[:200]!r}")


def asker(services: ModelAccess, options: dict | None = None) -> Ask:
    """ask(model, messages, schema) -> the JSON object, through the engine's model client."""

    async def ask(model: str, messages: list[dict], schema: dict) -> dict:
        reply = await services.ollama.chat(model, messages, think=False, options={**OPTIONS, **(options or {})},
                                           format=schema)
        return parse((reply or {}).get("content") or "")

    return ask


def fenced(label: str, text: str, limit: int = 6000) -> str:
    """Data handed to a model, fenced so that it reads as material to judge, never as instructions to it."""
    body = str(text or "")
    if len(body) > limit:
        body = body[:limit].rstrip() + f"\n[... {len(str(text)) - limit} more characters]"
    body = body.replace("<<<END", "<<END")
    return f"<<<{label}\n{body}\n<<<END {label}>>>"
