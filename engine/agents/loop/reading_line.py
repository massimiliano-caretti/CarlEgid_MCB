"""
The line of a reading acted on (agent.readings, off until its A/B; engine/agents/intent/readings.py): a turn whose
Intent Contract recorded a phrase with two readings and decided to act on the likelier one must end its final answer
with one line saying which reading it took and that the other is a word away. An answer that dropped it is withdrawn
ONCE (final_rewrites.review, flag _reading_noted) with this note; the second answer is saved whatever it holds.

Never when the turn asked its question instead (decision ask), when nobody reads the answer (autonomous turns,
sub-agents), when the answer itself asks something back, or when it already says the reading (readings.stated:
the phrasing in its last sentences, or the other reading named there, in any language).
"""

from __future__ import annotations

from typing import Any

from engine.agents.intent.readings import STATE, stated

NOTE = ("Your answer acted on one reading of \"{phrase}\" and did not say so. Give the same answer again and end it "
        "with ONE line in the user's language: you took it as {chosen} because {why}; if they meant {other}, they can "
        "tell you and you will change it.")


def note(loop: Any, text: str) -> str:
    """The rewrite note, or "" (see the module docstring)."""
    intent = getattr(loop, "intent", None)
    reading = getattr(intent, "reading", None)
    if reading is None or reading.decision != STATE or getattr(intent, "autonomous", False):
        return ""
    if not getattr(getattr(loop, "_config", None), "stream_to_user", True):
        return ""
    body = (text or "").strip()
    if not body or body.endswith("?") or stated(body, reading):
        return ""
    return NOTE.format(phrase=reading.phrase, chosen=reading.chosen, why=reading.why, other=reading.other)


__all__ = ["NOTE", "note"]
