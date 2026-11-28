"""
Constrained recovery of invalid tool calls: an EXPERIMENT, off unless asked.

When a model writes a call whose arguments cannot be used (malformed JSON, a required argument missing, a wrong
type or a value outside the allowed ones: engine/tools/framework/arguments.schema_problems), the agent normally runs
the tool and the model reads an error. With the recovery on, the model is asked ONCE more for the arguments of that call only, with
the tool's JSON schema as the answer format (Ollama `format`; the llama.cpp backend turns it into a JSON-schema
grammar). Only the recovery is constrained: the model's reasoning and its choice of tool stay free ("Let Me Speak
Freely?": constraining the whole answer costs reasoning quality). Valid recovered arguments replace the invalid
ones; otherwise the call goes on as before and the tool reports the error.

On for a turn when the request asks for it (the coding bench's A/B flag `--constrained-recovery on|off`), else for
the models listed in agent.constrained_recovery_models (empty by default: nothing changes, prompts byte-identical).
A model is added to the list only when the A/B shows fewer invalid calls reaching the tools and no lower pass rate
(an A/B comparison of two coding-benchmark runs). The tool-call telemetry keeps measuring what the model wrote; each
recovery leaves a "constrained_recovery" event in the run.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from engine.agents.loop.tool_call_repair import INVALID_ARGUMENTS_KEY
from engine.tools.framework.arguments import schema_problems

logger = logging.getLogger(__name__)

RECOVERY_NOTE = ("Your call to the tool `{tool}` could not be used ({problem}). Write ONLY the arguments of `{tool}` "
                 "for that same call, as one JSON object that matches the tool's parameters. No other text.")
MAX_RECOVERY_TOKENS = 2048        # the arguments of one call (a file to write can be long; the backend cuts beyond)


def wanted(settings: Any, model_name: str, override: bool | None = None) -> bool:
    """On for this model in this turn: the request's A/B choice, else the per-model list (empty = off)."""
    if override is not None:
        return bool(override)
    models = getattr(getattr(settings, "agent", None), "constrained_recovery_models", None) or []
    return model_name in models


def problem_of(call: dict, schema: dict | None) -> str | None:
    """Why the call's arguments cannot be used ("malformed JSON", "missing:path,type:limit"), None when they can."""
    arguments = call.get("arguments")
    if isinstance(arguments, dict) and INVALID_ARGUMENTS_KEY in arguments:
        return "malformed JSON"
    problems = schema_problems(arguments if isinstance(arguments, dict) else {}, schema)
    return ",".join(problems[:4]) if problems else None


def usable_schema(schema: dict | None) -> bool:
    """A schema worth constraining an answer with: an object with declared properties."""
    return isinstance(schema, dict) and schema.get("type", "object") == "object" and bool(schema.get("properties"))


def parse_recovered(text: str, schema: dict) -> dict | None:
    """The recovered arguments when they are a JSON object that matches the schema, else None."""
    try:
        value = json.loads((text or "").strip())
    except ValueError:
        return None
    if not isinstance(value, dict) or schema_problems(value, schema):
        return None
    return value


async def recover_call(chat, model: str, messages: list[dict], content: str, call: dict, schema: dict,
                       problem: str, options: dict | None) -> dict | None:
    """
    One constrained request for the arguments of `call` (chat: the client's chat(), complete answer). The request is
    the conversation so far, the model's answer with the invalid call, and the note; the answer format is the
    tool's schema. Returns the valid arguments or None (never raises).
    """
    request = [*messages, {"role": "assistant", "content": content or ""},
               {"role": "user", "content": RECOVERY_NOTE.format(tool=call.get("name"), problem=problem)}]
    sampling = {**(options or {}), "temperature": 0, "num_predict": MAX_RECOVERY_TOKENS}
    try:
        reply = await chat(model, request, think=False, options=sampling, format=schema)
    except Exception as exc:
        logger.info("Constrained recovery of %s failed: %s", call.get("name"), exc)
        return None
    return parse_recovered((reply or {}).get("content") or "", schema)
