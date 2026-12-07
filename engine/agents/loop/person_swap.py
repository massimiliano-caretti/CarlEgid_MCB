"""
The asker compared with someone, answered as the assistant compared with them (agent.answer_comparison_swap_check).

Live 2026-11-03 (lfm2.5:8b): asked "ti sto più simpatico io o <X>?", the answer compared <X> with the assistant: the
"io" of the question (the asker) became the "me" of the answer. When the person asks about themselves set against
someone else (PAIR: "io o X", "X o me", with a comparison in it) and the answer sets its own "me" against them (SELF:
"più ... di me", "rispetto a me", "meglio di me"), it gets one rewrite. Measured over the 742 Italian answers of the
chats: 1 hit, that one. (Its persons-only second form, a deed of the assistant's with a friend given to the asker,
went on 2026-12-07 with the persons; agent.answer_person_swap_check is retired.)
"""

from __future__ import annotations

import re
from typing import Any

PAIR = re.compile(r"\b(?:io|me)\s+o\s+(?!no\b|sì\b|si\b)([\wÀ-ÿ]+)|\b([\wÀ-ÿ]+)\s+o\s+(?:io|me)\b", re.IGNORECASE)
COMPARE = re.compile(r"\bpiù\b|\bmeno\b|\bmeglio\b|\bpeggio\b|\bprefer\w*|\bsimpatic\w*", re.IGNORECASE)
SELF = re.compile(r"\b(?:più|meno|meglio|peggio)\b[^.!?\n]{0,40}?\b(?:di|che)\s+me\b|\brispetto\s+a\s+me\b|"
                  r"\b(?:di|che)\s+me\s+(?:stessa|stesso)\b", re.IGNORECASE)
NOTE = ("[System note] The person asked about HIMSELF set against {other}: the \"io\"/\"me\" of his question is him. "
        "In your answer he is \"tu\"/\"te\" and only you are \"io\"/\"me\": \"... più ... di me\" compares you, not him, "
        "with {other}. Answer the question he asked, about him and {other}. Write the answer again.")


def other_of(request: str) -> str:
    """The one the asker is set against ("<X>" in "io o <X>"), "" when the question is no such comparison."""
    if not COMPARE.search(request or ""):
        return ""
    match = PAIR.search(request or "")
    return (match.group(1) or match.group(2)) if match else ""


def swapped(answer: str, request: str) -> str:
    other = other_of(request)
    return other if other and SELF.search(answer or "") else ""


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_comparison_swap_check", False) or not applies(loop):
        return ""
    other = swapped(text, request_of(loop))
    return NOTE.format(other=other) if other else ""


__all__ = ["NOTE", "note", "other_of", "swapped"]
