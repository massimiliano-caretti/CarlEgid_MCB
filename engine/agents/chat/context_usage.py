"""
Context use of a chat broken down by part ("/context" in the web interface and in VS Code).

The breakdown is computed from the LAST request the agent loop actually sent to the main model of the chat (not from
a reconstruction): the agent loop hands every main-model request to record() (a shallow copy of the message list,
the messages themselves shared, and the size of the tool definitions: the prompt sent is untouched), and breakdown()
splits it afterwards, only when the user asks:

  system prompt   the system message (stable prompt), minus the sections below that live in it
  tools           the tool definitions sent with the request (the agent loop's own estimate)
  memories        long-term memory index, memories recalled for the request, working memory, project memory
  documents       excerpts of the user's documents, the collection instructions
  turn context    the rest of the note of the turn (time, place, project map, environment, instruction packs...)
  conversation    every other message of the window (user, assistant, step notes), plus the summary of the earlier
                  part of the chat
  tool results    what the tools gave back (the messages of role "tool")

The same split (parts_of) goes with the agent loop's estimate before every call of the main model (the
"breakdown" of the context_usage stream event, engine/agents/loop/recall.py): the context ring's panel shows it
live, and this route serves it for a chat opened later.

The parts are recognised by the "## " headers the prompt builders write (engine/agents/prompts/prompts.py); a header that
is not known goes to the part of the zone it is in (system message or turn note). Every number is the token
estimate of engine/llm/context/context_builder/ (the one the context-budget planner and the truncation guard use), so the
parts add up to the request's estimated prompt; the learned per-model correction factor is reported beside it.

The snapshots live in memory (the most recent MAX_CHATS chats): after a restart of the engine a chat has no
breakdown until its next turn, and the route then reports only the stored conversation's estimate.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from engine.core.ids import utc_now_iso
from engine.llm.context.context_builder import TURN_NOTE_LABEL, estimate_text_tokens, estimate_tokens, token_factor

MAX_CHATS = 64
PARTS = ("system", "tools", "memories", "documents", "turn_context", "conversation", "tool_results")

# "## " headers of the prompt builders and the part they belong to (prefix match)
SECTION_PARTS: tuple[tuple[str, str], ...] = (
    ("## Long-term memory index", "memories"),
    ("## Memories relevant to this request", "memories"),
    ("## Your working memory", "memories"),
    ("## Shared working memory", "memories"),
    ("## Shared project memory", "memories"),
    ("## From the user's documents", "documents"),
    ("## Documents collection", "documents"),
    ("## Summary of the earlier part of the conversation", "conversation"),
)


@dataclass
class RequestSnapshot:
    messages: list[dict]
    tools_tokens: int
    num_ctx: int | None
    model: str
    at: str


_snapshots: OrderedDict[str, RequestSnapshot] = OrderedDict()
_lock = threading.Lock()


def record(conversation_id: str | None, messages: list[dict], tools_tokens: int, num_ctx: int | None, model: str) -> None:
    """The request just sent to the main model of a chat (a shallow copy of the list: no message is modified here)."""
    if not conversation_id:
        return
    # the images as empty places: only their number is counted, and 64 chats' base64 photos stayed resident
    kept = [{**message, "images": [""] * len(message["images"])} if message.get("images") else message
            for message in messages]
    snapshot = RequestSnapshot(kept, int(tools_tokens or 0), int(num_ctx) if num_ctx else None, model, utc_now_iso())
    with _lock:
        _snapshots[conversation_id] = snapshot
        _snapshots.move_to_end(conversation_id)
        while len(_snapshots) > MAX_CHATS:
            _snapshots.popitem(last=False)


def forget(conversation_id: str) -> None:
    with _lock:
        _snapshots.pop(conversation_id, None)


def latest(conversation_id: str) -> RequestSnapshot | None:
    with _lock:
        return _snapshots.get(conversation_id)


def _part_of(header_line: str, default: str) -> str:
    for prefix, part in SECTION_PARTS:
        if header_line.startswith(prefix):
            return part
    return default


def split_sections(text: str, default: str) -> dict[str, int]:
    """Tokens of a text per part: every "## " header starts a section, attributed by SECTION_PARTS (else default)."""
    totals: dict[str, int] = {}
    part, lines = default, []

    def close() -> None:
        if lines:
            totals[part] = totals.get(part, 0) + estimate_text_tokens("\n".join(lines))

    for line in (text or "").split("\n"):
        if line.startswith("## "):
            close()
            part, lines = _part_of(line, default), []
        lines.append(line)
    close()
    return totals


def _add(totals: dict[str, int], parts: dict[str, int]) -> None:
    for name, tokens in parts.items():
        totals[name] = totals.get(name, 0) + tokens


def _message_parts(message: dict) -> dict[str, int]:
    """Tokens of one message per part; any rounding / per-message overhead goes to the zone's default part."""
    content = message.get("content") or ""
    total = estimate_tokens(message)
    if message.get("role") == "tool":
        return {"tool_results": total}
    if message.get("role") == "system":
        parts, default = split_sections(content, "system"), "system"
    elif message.get("role") == "user" and TURN_NOTE_LABEL in content:
        before, _, note = content.partition(TURN_NOTE_LABEL)
        parts = {"conversation": estimate_text_tokens(before)}
        _add(parts, split_sections(TURN_NOTE_LABEL + note, "turn_context"))
        default = "conversation"
    else:
        return {"conversation": total}
    rest = total - sum(parts.values())
    parts[default] = max(0, parts.get(default, 0) + rest)
    return parts


def parts_of(messages: list[dict], tools_tokens: int) -> dict[str, int]:
    """
    Estimated tokens of a request per part (every name of PARTS); they add up to the request's estimate (the
    messages' estimate_tokens plus the tool definitions). Text only: no model call, nothing kept.
    """
    totals = {name: 0 for name in PARTS}
    for message in messages:
        _add(totals, _message_parts(message))
    totals["tools"] = int(tools_tokens or 0)
    return totals


def breakdown_of(snapshot: RequestSnapshot) -> dict[str, Any]:
    """The parts of a recorded request, in tokens (estimate), with the context size it was sent with."""
    totals = parts_of(snapshot.messages, snapshot.tools_tokens)
    used = sum(totals.values())
    return {
        "available": True,
        "model": snapshot.model,
        "at": snapshot.at,
        "num_ctx": snapshot.num_ctx,
        "parts": [{"id": name, "tokens": totals[name]} for name in PARTS],
        "total": used,
        "free": max(0, snapshot.num_ctx - used) if snapshot.num_ctx else None,
        "messages": len(snapshot.messages),
        "token_factor": round(token_factor(snapshot.model), 2),
    }


def breakdown(conversation_id: str, stored_messages: list[dict] | None = None) -> dict[str, Any]:
    """The breakdown of the chat's last request; without one, only the stored conversation's estimate."""
    snapshot = latest(conversation_id)
    if snapshot is not None:
        return breakdown_of(snapshot)
    stored = stored_messages or []
    return {"available": False, "conversation": sum(estimate_tokens(m) for m in stored), "messages": len(stored)}
