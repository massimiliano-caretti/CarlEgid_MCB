"""
The person compared with someone, answered as her compared with them (agent.answer_person_swap_check).

Live 2026-11-03 (lfm2.5:8b): asked whether she liked him or her friend more, she compared her friend with herself:
the "io" of his question (him) became the "me" of her answer (her). When the
person asks about himself set against someone else (ASKED: "io o X", "X o me", with a comparison in it) and the answer
sets her own "me" against them (SELF: "più ... di me", "rispetto a me", "meglio di me"), it gets one rewrite. Measured
over the 742 Italian answers of the chats: 1 hit, that one.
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


# the second form (live 2026-11-05): asked whether she had talked with her friend (her deed with someone), she
# answered that HE and her friend talked often (his)
HER_DEED = re.compile(r"\b(?:hai|avete|did\s+you|have\s+you)\s+(?:gi[àa]\s+|mai\s+|ancora\s+)?(?:parlato|chiacchierato|"
                      r"visto|sentito|giocato|scritto|litigato|talked|spoken|seen|played|written)\s+(?:con|a|with|to)\s+"
                      r"([A-ZÀ-Ý]?[\wÀ-ÿ]+)", re.IGNORECASE)
DEED_NOTE = ("[System note] The person asked what YOU did with {other}: the \"hai\" of his question is you. Your answer "
             "speaks of him (\"tu e {other}\"): answer about yourself and {other}, from what you remember. Write the "
             "answer again.")


def deed_swapped(answer: str, request: str) -> str:
    """The one she was asked about ("<friend>"), when the answer gives the deed to him ("tu e <friend>")."""
    match = HER_DEED.search(request or "")
    if not match:
        return ""
    other = match.group(1)
    his = re.compile(rf"\b(?:tu|te|you)\s+(?:e|and)\s+{re.escape(other)}\b|\b{re.escape(other)}\s+(?:e|and)\s+"
                     rf"(?:tu|te|you)\b", re.IGNORECASE)
    return other if his.search(answer or "") else ""


def other_of(request: str) -> str:
    """The one he sets himself against ("<friend>" in "io o <friend>"), "" when the question is no such comparison."""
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
    if not getattr(agent, "answer_person_swap_check", False) or not applies(loop):
        return ""
    request = request_of(loop)
    other = swapped(text, request)
    if other:
        return NOTE.format(other=other)
    other = deed_swapped(text, request)
    return DEED_NOTE.format(other=other) if other else ""


__all__ = ["DEED_NOTE", "NOTE", "deed_swapped", "note", "other_of", "swapped"]
