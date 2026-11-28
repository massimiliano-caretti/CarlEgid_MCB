"""
A tool call written as its bare arguments (agent.recover_args_only_calls, off by default). The real case of
2026-10-16 (qwen3.5:4b): asked whether she had seen today's news, the final answer said it had started a search and
went on with a fenced block holding ONLY the arguments (a news query, "kind": "news", "max_results": 20) -- no tool
name, no native call, so nothing ran and the person saw raw JSON. The text-call recovery of model_call.py
(tool_call_repair.py) reads only NAMED calls.

THE RULE (deterministic, conservative)
  - a final answer with no real tool call, in a CONVERSATION turn (the main loop streamed to the person: never a
    coding turn, plan mode or a delegated run -- engine/memory/answer_names.personal_turn), with the model offered
    tools;
  - the answer holds exactly ONE JSON object (a fenced ```json / ``` block whose whole content is the object, or a
    bare object in the text) and no other code block;
  - its keys are a valid argument set for EXACTLY ONE tool offered in this turn: every required key present, every
    key declared in the tool's input schema, and the values pass the strict check of
    engine/tools/framework/arguments.py (no violation, no problem). 0 or 2+ tools = unchanged;
  - the person's message does not ask for such content: no "{" or code fence in it and none of CONTENT_REQUEST's
    phrases (json, code, schema, example... in every catalog language) -- then the JSON is what they wanted.
Then the object becomes that tool's call: the block leaves the visible text (the streamed copy is replaced through
answer_rewrite.py, the saved message holds the cleaned text and the call), and the loop runs the call on its normal
path (argument check, permissions, hooks, audit) and continues, so the model answers with the result. At most
MAX_PER_TURN recoveries a turn. Recorded: a log line, a trace event "args_only_call" and the tool telemetry outcome
"text_format" with the format "args_only". Off = nothing is read: requests, answers and events byte-identical.

  json_objects(text)            -> [(start, end, object)] and whether another code block is there
  matching_tools(args, tools)   -> the names of the offered tools the arguments are a valid call of
  content_request(text)         -> the person asked for JSON / code
  recover(loop, turn, message_id) -> message id   the loop's hook (never raises)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from engine.core.i18n import mark
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

SETTING = "recover_args_only_calls"
FORMAT = "args_only"                                # the telemetry's text format of a recovered call
MAX_PER_TURN = 3
STATE = "_args_only_recovered"                      # per loop: the recoveries of the turn
FENCE = re.compile(r"```[ \t]*([\w+-]*)[ \t]*\n?(.*?)```", re.DOTALL)
# The person asked for this kind of content: the JSON of the answer is what they wanted (each catalog translates it)
CONTENT_REQUEST = mark("json|yaml|xml|toml|csv|code|snippet|script|schema|payload|dictionary|example|template|"
                       "format|syntax|parameters|arguments|function call|tool call|programming|regex|api")


def enabled(services: SettingsView) -> bool:
    return getattr(getattr(getattr(services, "settings", None), "agent", None), SETTING, False) is True


def _fenced_object(body: str) -> dict | None:
    try:
        value = json.loads(body.strip())
    except (json.JSONDecodeError, RecursionError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def json_objects(text: str) -> tuple[list[tuple[int, int, dict]], bool]:
    """
    The JSON objects of an answer as (start, end, object): fenced blocks whose whole content is one object (with
    their fences) and bare top-level objects outside the fences. The second value: another code block is there.
    """
    found: list[tuple[int, int, dict]] = []
    other_code = False
    fenced: list[tuple[int, int]] = []
    for match in FENCE.finditer(text or ""):
        fenced.append((match.start(), match.end()))
        language, body = match.group(1).lower(), match.group(2)
        value = _fenced_object(body) if language in ("", "json", "jsonc", "json5") else None
        if value is None:
            other_code = True
        else:
            found.append((match.start(), match.end(), value))
    decoder = json.JSONDecoder()
    position = 0
    while (start := (text or "").find("{", position)) >= 0:
        inside = next((end for begin, end in fenced if begin <= start < end), None)
        if inside is not None:
            position = inside
            continue
        try:
            value, end = decoder.raw_decode(text, start)
        except (json.JSONDecodeError, RecursionError, ValueError):
            position = start + 1
            continue
        if isinstance(value, dict):
            found.append((start, end, value))
        position = end
    return sorted(found, key=lambda item: item[0]), other_code


def matching_tools(arguments: dict, tools: dict) -> list[str]:
    """The offered tools (name -> Tool) whose input schema these arguments are a complete, valid call of."""
    from engine.tools.framework.arguments import tool_argument_check

    names: list[str] = []
    if not isinstance(arguments, dict) or not arguments:
        return names
    for name, tool in tools.items():
        try:
            schema = tool.definition().input_schema
            properties = schema.get("properties") if isinstance(schema, dict) else None
            if not isinstance(properties, dict) or set(arguments) - set(properties):
                continue
            if {str(key) for key in schema.get("required") or []} - set(arguments):
                continue
            check = tool_argument_check(tool, arguments, strict=True)
        except Exception as exc:                     # a schema the check cannot read: never this tool
            logger.debug("Arguments-only match skipped for %s: %s", name, exc)
            continue
        if not (check.malformed or check.violations or check.problems):
            names.append(name)
    return names


def content_request(text: str) -> bool:
    """The person's message asks for JSON, code or a format (every catalog language): their JSON, not a call."""
    from engine.assistant.language.self_claim_words import find, normalized

    if "{" in (text or "") or "```" in (text or ""):
        return True
    return bool(find(CONTENT_REQUEST, normalized(text)))


def _cleaned(text: str, start: int, end: int) -> str:
    """The answer without the block: white space tidied, a colon that introduced it made a full stop."""
    kept = (text[:start].rstrip() + "\n\n" + text[end:].lstrip()).strip()
    kept = re.sub(r"\n{3,}", "\n\n", kept)
    return kept[:-1].rstrip() + "." if kept.endswith(":") else kept


def _candidate(loop: Any, turn: Any) -> tuple[str, dict, str] | None:
    """(tool, arguments, cleaned text) when the answer is one bare argument object of one offered tool."""
    from engine.memory.answer_names import personal_turn

    if turn.tool_calls or getattr(turn, "call_failed", False) or getattr(turn, "done_reason", "") == "length":
        return None
    model = getattr(getattr(loop, "_config", None), "model", None)
    if not getattr(model, "has_tools", False) or not getattr(loop, "_tools", None) or not personal_turn(loop):
        return None
    if loop.__dict__.get(STATE, 0) >= MAX_PER_TURN:
        return None
    text = turn.content or ""
    if "{" not in text:
        return None
    objects, other_code = json_objects(text)
    if other_code or len(objects) != 1:
        return None
    if content_request(str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")):
        return None
    start, end, arguments = objects[0]
    names = matching_tools(arguments, loop._tools)
    if len(names) != 1:
        return None
    return names[0], arguments, _cleaned(text, start, end)


async def _record(loop: Any, name: str, arguments: dict) -> None:
    from engine.agents.tool_choice import tool_telemetry

    logger.info("Recovered a call written as its bare arguments: %s %s", name, sorted(arguments))
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("args_only_call", f"{name}: arguments written without the tool name, run as its call",
                    problem=False, tool=name, keys=sorted(arguments))
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.decision("args_only_call", f"the bare arguments in the answer were run as a {name} call", tool=name)
    model = getattr(getattr(loop, "_config", None), "model", None)
    await tool_telemetry.record_outcomes(loop._services, trace, getattr(model, "name", ""),
                                         [(tool_telemetry.TEXT_FORMAT, FORMAT)])


async def recover(loop: Any, turn: Any, message_id: str) -> str:
    """
    The loop's hook right after a model call: a bare argument object of exactly one offered tool becomes that tool's
    call (turn.tool_calls; the block leaves turn.content and the streamed copy). Returns the message id to save the
    answer under. Off, or anything unclear: nothing changes. Never raises.
    """
    try:
        if not enabled(getattr(loop, "_services", None)):
            return message_id
        found = _candidate(loop, turn)
        if found is None:
            return message_id
        name, arguments, text = found
        from engine.core.ids import new_id

        loop.__dict__[STATE] = loop.__dict__.get(STATE, 0) + 1
        turn.tool_calls = [{"id": new_id(), "name": name, "arguments": arguments}]
        await _record(loop, name, arguments)
        if getattr(loop._config, "stream_to_user", False):
            from engine.agents.loop.answer_rewrite import replace_streamed

            return await replace_streamed(loop, turn, message_id, text)
        turn.content = text
        return message_id
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Arguments-only call recovery skipped: %s", exc)
        return message_id


__all__ = ["SETTING", "FORMAT", "CONTENT_REQUEST", "enabled", "json_objects", "matching_tools", "content_request",
           "recover"]
