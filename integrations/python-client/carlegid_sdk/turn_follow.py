"""
A turn's stream that ends before the turn's final event (the connection dropped): never a silent success.

    Replay          GET /api/chat/{id}/stream repeats the turn so far ("resume", then the turn in compact form) before
                    the live events, as the web page reconnects: what the session received already is skipped
    saved_answer    the turn ended while the stream was down (a bare "done", no "resume" first): the answer the engine
                    saved after the person's message of this turn

session.CarlEgidClient follows a dropped turn again at most MAX_REATTACH times; a turn whose end it never saw, and
whose saved answer it cannot read, ends incomplete (ResultMessage.incomplete, is_error). The same rules as the
terminal client's (integrations/cli/carlegid_cli/turn_follow.py); standard library only.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import Any

MAX_REATTACH = 3                     # a dropped stream is followed again at most this many times in one turn
REATTACH_MARKERS = ("resume", "resync", "replay_gap")


def follow_path(conversation_id: str) -> str:
    return f"/api/chat/{urllib.parse.quote(conversation_id, safe='')}/stream"


def _signature(event: dict) -> str:
    return json.dumps(event, sort_keys=True, ensure_ascii=False, default=str)


class Replay:
    """
    A reattached stream repeats the turn so far ("resume", then the turn in compact form: text fragments merged).
    What was received already is skipped: the text by its length, any other event by its content. The first event of
    another kind not seen before is live: from there everything passes. `resumed` tells whether the engine said it
    is repeating a running turn (a marker came); a final event before that means the turn ended meanwhile.
    """

    TEXT = ("token", "thinking")

    def __init__(self, received: list[dict]):
        self.text = {kind: sum(len(str(e.get("text") or "")) for e in received if e.get("type") == kind)
                     for kind in self.TEXT}
        self.seen = {_signature(e) for e in received if e.get("type") not in (*self.TEXT, "activity")}
        self.over = False
        self.resumed = False

    def admit(self, event: dict) -> dict | None:
        """The event to handle (None = received already, or a reattachment marker; a fragment may come back cut)."""
        kind = event.get("type")
        if kind in REATTACH_MARKERS:
            self.resumed = True
            return None
        if self.over:
            return event
        if kind in self.TEXT:
            left, text = self.text[kind], str(event.get("text") or "")
            if left <= 0:
                return event
            self.text[kind] = left - len(text)
            return None if len(text) <= left else {**event, "text": text[left:]}
        if kind == "activity":
            return event
        if _signature(event) in self.seen:
            return None
        self.over = True
        return event


def saved_answer(transport: Any, conversation_id: str, turn_seq: int | None) -> str | None:
    """The last answer saved after the person's message of the turn (None: unknown message, none saved, no reply)."""
    if turn_seq is None:
        return None
    try:
        chat = transport.request("GET", f"/api/conversations/{urllib.parse.quote(conversation_id, safe='')}") or {}
    except Exception:
        return None
    messages = chat.get("messages") if isinstance(chat, dict) else None
    answers = [m for m in messages or [] if isinstance(m, dict) and m.get("role") == "assistant" and not m.get("hidden")
               and isinstance(m.get("seq"), int) and m["seq"] > turn_seq and str(m.get("content") or "").strip()]
    return str(answers[-1]["content"]) if answers else None
