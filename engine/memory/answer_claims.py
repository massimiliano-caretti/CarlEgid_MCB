"""
The assistant's own answer to a question is not a fact the user gave (memory.skip_answer_claims).

A live case (2026-11-16, a small chat model): asked who a public person was, the assistant answered from nothing
with a wrong profession; the user corrected it a minute later, but the extractor had already saved the wrong answer
as a profile memory, and the next day the assistant brought it up again as something it knew. The extraction prompt
already says "do NOT save generic knowledge"; a small model did.

THE RULE (rules only): the user's message is a QUESTION (a "?" or a question word first) and the item's content
words come from the ANSWER, not from the question (at most a third of them in the user's message, at least half of
them in the answer) -> not saved: what CarlEgid answered is its claim, never something the user told. An item that
points to a resource (a URL or a path: what "reference" is for) is kept. Measured 2026-11-17 on the memories of the
chats that could be paired with the exchange they came from (a small sample, 6): 1 hit, this one.
"""

from __future__ import annotations

import re

WORD = re.compile(r"[^\W\d_]{4,}", re.UNICODE)
QUESTION_FIRST = re.compile(r"^\W*(?:sai|conosci|chi|cosa|che|come|quando|dove|perch\w*|qual\w*|quant\w*|cos'è|"
                            r"who|what|when|where|why|how|which|do\s+you\s+know|is|are|can)\b", re.IGNORECASE)
RESOURCE = re.compile(r"https?://|www\.|(?<![\w.])(?:~|/[\w.-]+/)|[A-Za-z]:\\|\.\w{2,4}\b(?=\s|$)")
STEM = 5


def _stems(text: str) -> set[str]:
    return {word.lower()[:STEM] for word in WORD.findall(text or "")}


def asked(user_text: str) -> bool:
    text = (user_text or "").strip()
    return "?" in text or bool(QUESTION_FIRST.search(text))


def answer_claim(item: dict, user_text: str, assistant_text: str) -> str:
    """Why the item is the assistant's own answer to a question ("" when it may be a memory)."""
    content = " ".join(str(item.get(key) or "") for key in ("content", "description"))
    if not asked(user_text) or RESOURCE.search(content):
        return ""
    stems = _stems(content)
    if len(stems) < 3:
        return ""
    from_user, from_answer = stems & _stems(user_text), stems & _stems(assistant_text)
    if len(from_user) * 3 <= len(stems) and len(from_answer) * 2 >= len(stems):
        return "the assistant's own answer to a question, not a fact the user gave"
    return ""


__all__ = ["answer_claim", "asked"]
