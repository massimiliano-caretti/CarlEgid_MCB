"""
The two arms of a replayed step (coding_step_replay.py): the recorded request as it was sent (off) and as the engine
would have sent it with the setting on. Every text comes from the engine's own functions, never from a copy: a changed
note changes the replay with it.

  engine_loop(...)      the little of the agent loop those functions read (settings, model, the note keepers)
  diet_messages(...)    agent.decode_diet: its sentence at the end of the editing tip (where edit_format.choose_format
                        puts it) and, after each earlier edit of the turn worth one, its note (decode_diet.after_call,
                        which also keeps the limit of notes per turn)
  carry_note(...)       agent.think_budget_carry: the end of the stopped reasoning as a note (think_carry.before_retry)
  next_think(...)       whether the call after a repeated read thinks (adaptive_thinking.decide, "no progress")
  repeats_a_read(...)   the call asks again for something the request already shows

The earlier messages are the recorded ones in both arms, written with the setting off: the on arm therefore imitates
long edits it would not have written itself, which can only make its effect look smaller.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from coding_step_traces import WRITES, relative  # noqa: E402
from engine.agents.loop import adaptive_thinking, cut_call, think_carry  # noqa: E402
from engine.coding.assist import decode_diet  # noqa: E402
from engine.coding.assist.edit_format import NOTE_PREFIX  # noqa: E402
from engine.llm.catalogue.model_profile import profile_of  # noqa: E402

ON = {"decode_diet": "auto", "think_budget_carry": "auto", "cut_call_note": "auto"}     # the settings under test
READS = ("read_file", "file_outline", "search_code", "find_files", "list_directory")
NO_RESULT = "(the recorded result of this read is not in the request)"


def engine_loop(model: str, **settings) -> SimpleNamespace:
    """A stand-in for the coding loop with `settings` on; loop.notes collects the notes the engine adds."""
    notes: list[str] = []
    info = SimpleNamespace(name=model, parameter_size="", family="", size_bytes=0)
    return SimpleNamespace(
        notes=notes, add_note=notes.append, _persist_note=notes.append, _tools={"edit_file": None},
        _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**settings))),
        _config=SimpleNamespace(coding=True, model=info), _transcript=SimpleNamespace(add_step_note=notes.append),
        _trace=SimpleNamespace(event=lambda *args, **kwargs: None))


def calls_in(message: dict) -> list[tuple[str, dict]]:
    """(name, arguments) of an assistant message's tool calls."""
    found = []
    for item in message.get("tool_calls") or []:
        function = item.get("function") or {}
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {}
        found.append((str(function.get("name") or ""), arguments if isinstance(arguments, dict) else {}))
    return found


def turn_start(messages: list[dict]) -> int:
    """The index of the first message of the turn's own steps (its first assistant message after the editing tip)."""
    tip = tip_index(messages) or 0
    return next((i for i in range(tip, len(messages)) if messages[i].get("role") == "assistant"), len(messages))


def tip_index(messages: list[dict]) -> int | None:
    return next((i for i, item in enumerate(messages) if item.get("role") == "user"
                 and str(item.get("content") or "").startswith(NOTE_PREFIX)), None)


def diet_messages(messages: list[dict], model: str) -> list[dict] | None:
    """The request with agent.decode_diet on; None when it has no editing tip or already holds the sentence."""
    loop, tip = engine_loop(model, decode_diet=ON["decode_diet"]), tip_index(messages)
    agent = loop._services.settings.agent
    sentence = decode_diet.prompt_note(profile_of(loop._config.model, agent), agent)
    if tip is None or not sentence or sentence in messages[tip]["content"]:
        return None
    found: list[dict] = []
    waiting: list[str] = []
    start = turn_start(messages)
    for index, message in enumerate(messages):
        if message.get("role") != "tool" and waiting:          # after the step's tool results, before anything else
            found += [{"role": "user", "content": note} for note in waiting]
            waiting = []
        found.append({**message, "content": f"{message['content']} {sentence}"} if index == tip else message)
        for name, arguments in calls_in(message) if index >= start else []:
            note = decode_diet.after_call(loop, {"name": name, "arguments": arguments}, None, False)
            waiting += [note] if note else []
    return found + [{"role": "user", "content": note} for note in waiting]


def carry_note(loop: SimpleNamespace, thinking: str, messages: list[dict]) -> bool:
    """agent.think_budget_carry's note appended to `messages`, as before the engine's retry."""
    return think_carry.before_retry(loop, SimpleNamespace(thinking=thinking), messages)


def carry_loop(model: str) -> SimpleNamespace:
    return engine_loop(model, think_budget_carry=ON["think_budget_carry"])


def hidden_cut(record: dict, model: str) -> bool:
    """agent.cut_call_note would act on this recorded call (cut_call.hidden: a call cut at the limit, kept back)."""
    turn = SimpleNamespace(done_reason=record.get("done_reason"), tool_calls=record.get("tool_calls") or [],
                           unparsed_calls=0, eval_count=record.get("eval_count") or 0,
                           prompt_eval_count=record.get("prompt_eval_count") or 0,
                           content="x" * int(record.get("content_chars") or 0),
                           thinking="x" * int(record.get("thinking_chars") or 0))
    return cut_call.hidden(engine_loop(model, cut_call_note=ON["cut_call_note"]), turn, record.get("options") or {})


def next_think(tool: str) -> bool | None:
    """The think flag of the step after a repeated read: the engine's rule for a step that made no progress."""
    outcome = adaptive_thinking.StepOutcome(tools=[(tool, True)], no_progress=True)
    return adaptive_thinking.decide(adaptive_thinking.ADAPTIVE, outcome).think


def repeats_a_read(messages: list[dict], name: str, arguments: dict, task: str) -> str | None:
    """The result the request already holds for this read, None when it is a new one. A file changed since it was read
    is a new read; a whole-file read also covers a later read of some of its lines."""
    if name not in READS:
        return None
    path = relative(arguments.get("path", ""), task)
    asked = json.dumps({**arguments, "path": path}, sort_keys=True)
    found, waiting = None, []
    for message in messages[turn_start(messages):]:
        if message.get("role") == "assistant":
            waiting = calls_in(message)
        elif message.get("role") == "tool" and waiting:
            seen, seen_arguments = waiting.pop(0)
            seen_path = relative(seen_arguments.get("path", ""), task)
            if seen in WRITES and seen_path == path:
                found = None
            same = json.dumps({**seen_arguments, "path": seen_path}, sort_keys=True) == asked
            whole = name == "read_file" and seen_path == path and set(seen_arguments) <= {"path"}
            if seen == name and (same or whole):
                found = str(message.get("content") or NO_RESULT)
    return found


__all__ = ["calls_in", "carry_loop", "carry_note", "diet_messages", "engine_loop", "hidden_cut", "next_think",
           "repeats_a_read", "tip_index"]
