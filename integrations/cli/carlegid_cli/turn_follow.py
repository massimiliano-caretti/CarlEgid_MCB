"""
A turn's stream that ends before the end of the turn (the connection dropped): never a silent success.

    Replay          GET /api/chat/{id}/stream repeats the turn so far ("resume", then the turn in compact form) before
                    the live events, as the web page reconnects: what the terminal showed already is skipped
    saved_answer    the turn ended while the stream was down: the answer the engine saved for it, shown

turn.run_turn follows a dropped turn again at most MAX_REATTACH times while the engine says it runs
(GET /api/chat/{id}/busy); otherwise the turn ends with an error (exit code 1). Standard library only.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from carlegid_cli.client import EngineError
from carlegid_cli.render import YELLOW

if TYPE_CHECKING:
    from carlegid_cli.turn import TurnPrinter

MAX_REATTACH = 3                     # a dropped stream is followed again at most this many times in one turn
INCOMPLETE = "the connection to the engine closed before the end of the turn"
REATTACH_MARKERS = ("resume", "resync", "replay_gap")


def _signature(event: dict) -> str:
    return json.dumps(event, sort_keys=True, ensure_ascii=False, default=str)


class Replay:
    """
    A reattached stream repeats the turn so far ("resume", then the turn in compact form: text fragments merged).
    What the terminal showed already is skipped: the text by its length, any other event by its content. The first
    event of another kind not seen before is live: from there everything passes.
    """

    TEXT = ("token", "thinking")

    def __init__(self, shown: list[dict]):
        self.text = {kind: sum(len(str(e.get("text") or "")) for e in shown if e.get("type") == kind)
                     for kind in self.TEXT}
        self.seen = {_signature(e) for e in shown if e.get("type") not in (*self.TEXT, "activity")}
        self.over = False

    def admit(self, event: dict) -> dict | None:
        """The event to handle (None = shown already; a text fragment may come back cut)."""
        kind = event.get("type")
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


def saved_answer(client: Any, printer: "TurnPrinter") -> bool:
    """
    The turn ended while the stream was down: its last answer saved after the person's message of this turn is shown
    (what was not shown of it yet) and the turn counts as ended. False when it cannot be told (the engine unreachable,
    the turn's message unknown, no answer saved after it).
    """
    result = printer.result
    if printer.turn_seq is None or not result.conversation_id:
        return False
    try:
        messages = (client.get_conversation(result.conversation_id) or {}).get("messages") or []
    except EngineError:
        return False
    answers = [m for m in messages if isinstance(m, dict) and m.get("role") == "assistant" and not m.get("hidden")
               and isinstance(m.get("seq"), int) and m["seq"] > printer.turn_seq and str(m.get("content") or "").strip()]
    if not answers:
        return False
    content = str(answers[-1]["content"])
    shown = result.text
    if content.startswith(shown):
        rest = content[len(shown):]
    else:
        rest = "" if content in shown else ("\n\n" if shown else "") + content
    printer.note("· the connection to the engine dropped: the answer it saved follows", YELLOW)
    if rest and not printer.options.json_mode:
        printer.markdown.feed(rest)
    result.text += rest
    result.final = content
    printer.ended = True
    return True

