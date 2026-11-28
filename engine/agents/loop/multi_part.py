"""
One part of a multi-part question left unanswered (agent.answer_parts_check, part of the final rewrites).

Live 2026-10-30 (lfm2.5:8b): one message asked four things (how she was, what she had done, today's date, what
happens tomorrow); the answer said how she was, what she did and the date, and "tomorrow" was never touched; the owner
had to ask it again.

missed(request, answer): the person's message is cut at its question marks; a clause is checked when it has a content
word (WORD_MIN letters, no function word, no infinitive), and missed when NONE of its content words appears in the
answer, compared by a shared stem so "conosciuto" meets "conosco" and "parlate" meets "parli". Clauses about her mood or tastes
(GREETING: "ciao", "come stai", "ti senti", "ti piace") are never checked: they are answered with other words. A turn
with a tool stays unchecked too (the answer speaks from a result). One rewrite naming the missed clause, never a
replacement. Measured 2026-10-31 over the 200 final answers of that chat since 10-17: 25 multi-part messages, 5 hits,
5 true by hand (10368, 10391, 10399, 10461, 10475).
"""

from __future__ import annotations

import re
from typing import Any

MIN_CLAUSES = 2
WORD_MIN = 4
STEM = 5                                # letters of a shared stem ("conosciuto" / "conosco")
SHORT = 7                               # a word this short shares one letter less ("parlate" / "parli")
TOKEN = re.compile(r"[^\W\d_]+")
GREETING = re.compile(r"\b(?:ciao|buon\w*|come\s+(?:stai|va|ti\s+senti)|coe?m\w*stai|ti\s+senti|sei\s+felice|"
                      r"hai\s+(?:dormito|riposato)|\w*piac\w*|how\s+are\s+you)\b", re.IGNORECASE)
INFINITIVE = re.compile(r"(?:are|ere|ire)$")
NOTE = ("[System note] The person asked several things and your answer leaves one out: \"{part}\". Write the whole "
        "answer again and answer that part too; if you do not know, say so in one line.")
# Multilingual model-input data: question and function words (Italian first, the owner's language), never a "topic"
FUNCTION = frozenset("""
allora anche ancora avere bene cioè come cosa cose così dici dimmi dire dove dunque essere fare fatto hanno loro male
mentre molto niente nulla ogni però perché perche poco poi potrei proprio qualche qualcosa qualcuno quale quali quando
quanta quanti quanto quella quelle quelli quello questa queste questi questo secondo sempre siete solo sono stai stata
stato stare sulla tipo tuoi tutta tutte tutti tutto vero voglio vorrei facciamo facendo fatta dirmi farmi carlegid
alex puoi devi vuoi about does have what when where which who why will with would could should your them they this that
there from hello please tell
""".split())


def _content(clause: str) -> list[str]:
    tokens = [token.lower() for token in TOKEN.findall(clause)]
    return [token for token in tokens if len(token) >= WORD_MIN and token not in FUNCTION
            and not INFINITIVE.search(token)]


def _stem(word: str) -> str:
    return word[:STEM - 1 if len(word) <= SHORT else STEM]


def clauses(request: str) -> list[str]:
    """The question clauses of a message: what stands before each question mark."""
    return [part.strip() for part in str(request or "").split("?")[:-1] if part.strip()]


def missed(request: str, answer: str) -> str:
    """The first question clause of a multi-part message the answer leaves out ("" when none, or not multi-part)."""
    asked = clauses(request)
    if len(asked) < MIN_CLAUSES:
        return ""
    words = {token.lower() for token in TOKEN.findall(str(answer or ""))}
    stems = {word[:size] for word in words for size in (STEM - 1, STEM)}
    for clause in asked:
        content = _content(clause)
        if content and not GREETING.search(clause) and not any(_stem(word) in stems or word in words for word in content):
            return clause
    return ""


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_parts_check", False) or not applies(loop) or getattr(loop, "tool_log", None):
        return ""
    request = request_of(loop)
    part = "" if request.startswith("[Callback") else missed(request, text)
    return NOTE.format(part=part.replace('"', "'")[:160]) if part else ""


__all__ = ["NOTE", "clauses", "missed", "note"]
