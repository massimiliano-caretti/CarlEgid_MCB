"""
The "Written for" line on the answer side (SG-10; the turn side is engine/agents/intent/written_for/): in a turn
that makes a piece for others (loop.written_for, set by the chat turn), the line stands once, at the top of the
message and never inside the piece.

  strip_calls(loop, calls)   before a call runs: a line the model put inside a file, an email or an AppliCE (a string
                             argument, or the content of an item of a list such as artifact_publish's files) is taken
                             out of the arguments (a NEW dictionary: the history keeps the model's call, prompt cache)
                             and kept for the answer (loop.written_for_moved)
  fixed(loop, text)          the final answer with the line first: kept as the model wrote it; moved to the top when
                             it stands lower; added when missing (the audience the model put in the piece, else the
                             turn's: named, corrected or the kind's default); a correction's audience replaces another
                             one. A short answer that only asks something back gets no line.

No written_for on the loop: one attribute read, nothing else.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.agents.intent.written_for.line import found as line_found, line, pattern

logger = logging.getLogger("engine.agents.loop.agent_loop")

HEAD, TAIL = 6, 2                     # where a line inside a piece stands: among its first or last lines
TAG = re.compile(r"<[^<>\n]{1,80}>")  # an HTML piece: "<p>Scritto per: il team.</p>"
DEPTH = 3                             # artifact_publish {"files": [{"content": ...}]}: three levels down
ASKING_WORDS = 60                     # an answer this short ending with a question asks back: no piece in it


# --------------------------------------------------------------------------- #
# Inside a piece (tool arguments)
# --------------------------------------------------------------------------- #

def without_line(text: str) -> tuple[str, str]:
    """(text without the line, the line's audience); (text, "") when the piece carries no line."""
    rows = str(text or "").splitlines(keepends=True)
    filled = [index for index, row in enumerate(rows) if row.strip()]
    for index in filled[:HEAD] + filled[-TAIL:]:
        hit = pattern().match(TAG.sub("", rows[index]).rstrip("\r\n"))
        if hit:
            kept = rows[:index] + rows[index + 1:]
            if index == filled[0] and index < len(kept) and not kept[index].strip():
                del kept[index]                       # the blank line after a line at the top goes with it
            return "".join(kept), hit.group("audience").strip(" *_.")
    return text, ""


def _cleaned(value: Any, depth: int = 0) -> tuple[Any, str]:
    """A copy of the arguments without the line, and the audience it named ("" = untouched, the same object)."""
    if isinstance(value, str):
        return without_line(value)
    if depth >= DEPTH or not isinstance(value, (dict, list)):
        return value, ""
    items = value.items() if isinstance(value, dict) else enumerate(value)
    changed, moved = {}, ""
    for key, item in items:
        new, audience = _cleaned(item, depth + 1)
        if audience:
            changed[key], moved = new, moved or audience
    if not changed:
        return value, ""
    if isinstance(value, dict):
        return {**value, **changed}, moved
    return [changed.get(index, item) for index, item in enumerate(value)], moved


def strip_calls(loop: Any, calls: list[dict]) -> None:
    """The line taken out of every call's arguments (module docstring)."""
    if getattr(loop, "written_for", None) is None:
        return
    for call in calls:
        if not isinstance(call.get("arguments"), dict):
            continue
        arguments, audience = _cleaned(call["arguments"])
        if not audience:
            continue
        call["arguments"] = arguments
        loop.written_for_moved = getattr(loop, "written_for_moved", "") or audience
        logger.info("Written-for line taken out of the arguments of %s", call.get("name"))
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("written_for", f"line moved out of {call.get('name')}", problem=True)


# --------------------------------------------------------------------------- #
# The answer
# --------------------------------------------------------------------------- #

def _asks_back(text: str) -> bool:
    rows = [row for row in text.splitlines() if row.strip()]
    return bool(rows) and rows[-1].rstrip().endswith(("?", "？")) and len(text.split()) <= ASKING_WORDS


def fixed(loop: Any, text: str) -> str:
    """The answer with the line first (module docstring); `text` itself when nothing changes."""
    found = getattr(loop, "written_for", None)
    if found is None or not str(text or "").strip() or _asks_back(text):
        return text
    rows = text.splitlines()
    first = next(index for index, row in enumerate(rows) if row.strip())
    hit = line_found(text)
    corrected = found.audience if found.mode == "correction" else ""
    if hit is not None and hit[0] == first and (not corrected or corrected.lower() in hit[1].lower()):
        return text
    audience = corrected or (hit[1] if hit else "") or getattr(loop, "written_for_moved", "") or found.shown
    if hit is not None:
        del rows[hit[0]]
    body = "\n".join(rows).strip("\n")
    return f"{line(audience, found.language)}\n\n{body}" if body.strip() else line(audience, found.language)


__all__ = ["fixed", "strip_calls", "without_line"]
