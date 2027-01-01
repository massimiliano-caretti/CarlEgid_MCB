"""
The turns of a chat and the record of one of them, from what is kept anyway (read-only, never raises on a missing part):

  - the transcript: the request, each tool call with its full arguments, its result text, ok / failed, the files it
    attached, the answer (always there, whatever agent.trace says);
  - the run record of the task store (engine/agents/runs/task_store): the turn's status, model, model calls (tokens,
    seconds, done_reason, errors), each tool's duration and denial, the loop's decisions and errors. Observers fill it
    whatever the trace mode, so it is the first source;
  - the trace files of the turn's time window (engine/agents/runs/turn_trace.py) when the store has no run (an older
    turn, or the store unavailable);
  - the step notes CarlEgid gave the model during the turn (engine/agents/runs/transcripts.py load_step_notes), where
    the visual check's description and other checks' notes are.

A turn starts at a user message that is not an interjection ("[Message sent while you were working]") and runs to
the next such message. Sub-agents' own calls are in their runs, not here (their delegate_task call and result are).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.agents.loop.language_check import INTERJECTION

logger = logging.getLogger(__name__)

FINISHED = "finished"


@dataclass
class Call:
    number: int                     # 1-based, in the order the model made them
    name: str
    arguments: dict
    call_id: str = ""
    ok: bool | None = None          # None: no result recorded (interrupted)
    denied: bool = False
    output: str = ""
    duration_s: float | None = None
    files: list[dict] = field(default_factory=list)


@dataclass
class Turn:
    chat_id: str
    index: int                      # 1-based among the chat's turns
    total: int
    request: str
    started: float | None
    ended: float | None
    next_started: float | None = None   # the next turn's start: the end of this one's window
    message_ids: list[str] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    answer: str = ""
    status: str = ""
    stop_detail: str = ""
    model: str = ""
    model_calls: list[dict] = field(default_factory=list)   # model, prompt, output, seconds, num_ctx, done, error
    events: list[dict] = field(default_factory=list)        # {"kind", "text", "problem", "data"}
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)        # what the record was built from

    @property
    def files(self) -> list[dict]:
        """The files the turn's tools attached (each once, in order)."""
        seen, found = set(), []
        for call in self.calls:
            for item in call.files:
                key = item.get("path") or item.get("name")
                if key and key not in seen:
                    seen.add(key)
                    found.append(item)
        return found


def epoch(value: Any) -> float | None:
    """An ISO time of the stores as epoch seconds (None when absent or unreadable)."""
    if isinstance(value, (int, float)):
        return float(value)
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def turn_starts(messages: list[dict]) -> list[dict]:
    return [m for m in messages if m.get("role") == "user" and not str(m.get("content") or "").startswith(INTERJECTION)]


def split_turns(messages: list[dict]) -> list[tuple[dict, list[dict]]]:
    """(the user message that starts it, all its messages) for every turn of the chat, oldest first."""
    starts = [m["seq"] for m in turn_starts(messages)]
    turns = []
    for position, seq in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else None
        part = [m for m in messages if m["seq"] >= seq and (end is None or m["seq"] < end)]
        turns.append((part[0], part))
    return turns


def from_transcript(chat_id: str, index: int, total: int, start: dict, part: list[dict],
                    next_start: dict | None) -> Turn:
    """The turn as the transcript has it: calls matched to their results by call id."""
    results = {m.get("tool_call_id"): m for m in part if m.get("role") == "tool"}
    calls: list[Call] = []
    answer = ""
    for message in part:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            result = results.get(call.get("id"))
            arguments = call.get("arguments")
            calls.append(Call(
                number=len(calls) + 1, name=str(call.get("name") or ""), call_id=str(call.get("id") or ""),
                arguments=arguments if isinstance(arguments, dict) else {"raw": arguments},
                ok=None if result is None else result.get("tool_ok") is not False,
                output=str((result or {}).get("content") or ""),
                files=[a for a in (result or {}).get("attachments") or [] if isinstance(a, dict) and a.get("path")]))
        if str(message.get("content") or "").strip():
            answer = str(message["content"])
    times = [t for t in (epoch(m.get("created_at")) for m in part) if t is not None]
    ended = max(times) if times else None
    following = epoch((next_start or {}).get("created_at"))
    last = next((m for m in reversed(part) if m.get("role") == "assistant"), None)
    if following is not None:
        ended = min(ended or following, following)
    return Turn(chat_id=chat_id, index=index, total=total, request=str(start.get("content") or ""),
                started=epoch(start.get("created_at")), ended=ended, next_started=following,
                message_ids=[m["id"] for m in part], calls=calls, answer=answer,
                model=str((last or {}).get("model") or ""), sources=["transcript"])


def add_run(turn: Turn, task_store: Any, start: dict) -> bool:
    """The task store's run of the turn: status, model, model calls, tool durations / denials, decisions."""
    if task_store is None:
        return False
    try:
        run = next((r for r in reversed(task_store.runs(turn.chat_id))
                    if r.get("request_message_id") == start.get("id") or r.get("request_seq") == start.get("seq")), None)
        if run is None:
            return False
        events = task_store.events(run["id"])
    except Exception as exc:                          # a diagnosis never fails on a missing record
        logger.debug("Run record not read: %s", exc)
        return False
    turn.status, turn.stop_detail = str(run.get("status") or ""), str(run.get("stop_detail") or "")
    turn.model = str(run.get("model") or turn.model)
    finished = epoch(run.get("ended_at"))
    if finished is not None:
        turn.ended = finished if turn.next_started is None else min(finished, turn.next_started)
    by_id = {call.call_id: call for call in turn.calls if call.call_id}
    for event in events:
        kind = event.get("kind")
        if kind == "model_call":
            turn.model_calls.append({key: event.get(key) for key in (
                "model", "prompt_tokens", "eval_tokens", "duration_s", "num_ctx", "done_reason", "error")})
        elif kind == "tool":
            call = by_id.get(str(event.get("call_id") or ""))
            if call is not None:
                call.duration_s, call.denied = event.get("duration_s"), bool(event.get("denied"))
        elif kind == "decision":
            turn.events.append({"kind": str(event.get("type") or ""), "text": str(event.get("text") or ""),
                                "problem": bool(event.get("problem")), "data": event})
        elif kind == "error":
            turn.events.append({"kind": "error", "text": str(event.get("text") or ""), "problem": True, "data": {}})
    turn.sources.append("run record")
    return True


def add_traces(turn: Turn, traces_root: Path | None) -> bool:
    """The trace files written in the turn's window (only when the store had no run)."""
    from engine.agents.runs.turn_trace import read_records, trace_file, traces_in_window

    if traces_root is None or turn.started is None:
        return False
    names = traces_in_window(traces_root, turn.chat_id, turn.started, (turn.ended or turn.started) + 1)
    pending = list(turn.calls)
    for name in names:
        path = trace_file(traces_root, turn.chat_id, name)
        for record in read_records(path) if path is not None else []:
            kind = record.get("type")
            if kind == "call":
                turn.model_calls.append({
                    "model": record.get("model"), "prompt_tokens": record.get("prompt_eval_count"),
                    "eval_tokens": record.get("eval_count"), "duration_s": record.get("wall_s"),
                    "num_ctx": (record.get("options") or {}).get("num_ctx"), "done_reason": record.get("done_reason"),
                    "error": record.get("error") or ""})
            elif kind == "event":
                turn.events.append({"kind": str(record.get("kind") or ""), "text": str(record.get("text") or ""),
                                    "problem": None, "data": record})      # a trace file keeps no problem flag
            elif kind == "tool":
                call = next((c for c in pending if c.name == record.get("name")), None)
                if call is not None:
                    pending.remove(call)
                    call.duration_s, call.denied = record.get("duration_s"), bool(record.get("denied"))
    if names:
        turn.sources.append(f"trace files ({len(names)})")
    return bool(names)


def add_notes(turn: Turn, database: Any) -> None:
    """The step notes CarlEgid gave the model after the turn's messages."""
    if database is None:
        return
    try:
        from engine.agents.runs.transcripts import load_step_notes

        notes = load_step_notes(database, turn.chat_id)
    except Exception as exc:                          # an older database without the table
        logger.debug("Step notes not read: %s", exc)
        return
    for message_id in turn.message_ids:
        turn.notes += [text for _, text in notes.get(message_id, ())]


def chat_turns(conversations: Any, chat_id: str) -> list[tuple[dict, list[dict]]]:
    return split_turns(conversations.list_messages(chat_id))


def turn_record(chat_id: str, turns: list[tuple[dict, list[dict]]], position: int, *, task_store: Any = None,
                database: Any = None, traces_root: Path | None = None) -> Turn:
    """The full record of turns[position] (0-based) of the chat."""
    start, part = turns[position]
    following = turns[position + 1][0] if position + 1 < len(turns) else None
    turn = from_transcript(chat_id, position + 1, len(turns), start, part, following)
    if not add_run(turn, task_store, start):
        add_traces(turn, traces_root)
    add_notes(turn, database)
    if not turn.status and turn.answer:
        turn.status = FINISHED
    return turn
