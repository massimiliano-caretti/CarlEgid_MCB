"""
English words left inside an Italian answer (agent.answer_stray_english_check).

Live 2026-11-03 (lfm2.5:8b): an Italian sentence about her friend's company ended with "io resto steady". The
words technical Italian borrows (chat, script, web, feedback, pipeline...) are Italian too, so no dictionary can
tell them: WORDS holds only English words Italian never borrows - function words, feelings, states, everyday
adverbs. A hit is a lone one: a word of WORDS, lower case, not joined by a hyphen ("production-ready"), outside
quotes, code, links, formulas and brackets, in a line of an answer that is clearly Italian, gets one rewrite naming
the words. Measured over the 742 Italian answers of the chats: 2 hits, that one and an "is" inside a broken sentence. "night" and "last" since
the owner's chat of 12 November ("solo 5 ore last night"): over her 1093 answers they add that one hit, no other.
"""

from __future__ import annotations

import re
from typing import Any

WORDS = frozenset("""
the and with but is are was were been being my your our their its i'm you're it's don't can't won't isn't
because really very pretty quite actually honestly basically anyway though although maybe perhaps still also just
already always never steady calm happy sad tired busy curious ready sure glad excited lonely upset eager grateful
thankful sorry proud nice lovely sweet warm cozy chill relaxed peaceful quiet bright alive awake asleep hungry thirsty
bored worried scared afraid good great bad better worse best worst little big small huge kind gentle funny weird
strange cute beautiful amazing awesome wonderful feel feeling feels loving think thinking know knowing want wanting
stay staying keep keeping today tonight tomorrow yesterday morning evening night last something nothing everything someone
anyone everyone here there where when what which while who whom whose why how
""".split())
# English days and months, read in brackets too (live 2026-11-05 18:53: "Domani (friday 6 novembre 2026)"), any case
DATE_WORDS = frozenset("monday tuesday wednesday thursday friday saturday sunday january february march april june "
                       "july august september october november december".split())
CODE = re.compile(r"`[^`]*`|https?://\S+|\[[^\]\n]*\]\([^)\n]*\)")
DATE_WORD = re.compile(r"(?<![\w'’/.-])([a-z]+|[A-Z][a-z]+(?=,?\s+\d))(?![\w'’/-])")   # a title ("March of...") never
HIDDEN = re.compile(r"`[^`]*`|\$[^$\n]*\$|https?://\S+|\[[^\]\n]*\]\([^)\n]*\)|\*[^*\n]+\*|\([^)\n]*\)")
WORD = re.compile(r"(?<![\w'’/.-])([a-z][a-z'’]*)(?![\w'’/-]|\.\w)")
NOTE = ("[System note] Your answer is in Italian but holds English words: {words}. Write the same answer again all "
        "in Italian, with the Italian word for each.")


def strays(answer: str) -> list[str]:
    """The lone English words of an Italian answer, in order, each once."""
    from engine.agents.loop import language_check

    text = language_check.QUOTED.sub(" ", answer or "")
    scores = language_check._scores(text)
    found: list[str] = []
    if scores.get("it", 0) >= 2 and scores.get("it", 0) >= 3 * scores.get("en", 0):   # an Italian answer's dates
        for line in CODE.sub(" ", text).split("\n"):
            found += [w for w in DATE_WORD.findall(line) if w.lower() in DATE_WORDS and w not in found]
    if scores.get("it", 0) < language_check.CLEAR or scores.get("it", 0) < 3 * scores.get("en", 0):
        return found
    for line in HIDDEN.sub(" ", text).split("\n"):
        words = [w for w in WORD.findall(line) if w.replace("’", "'") in WORDS]
        line_scores = language_check._scores(line)
        if words and line_scores.get("it", 0) >= 2 and line_scores.get("en", 0) <= len(words):
            found += [w for w in words if w not in found]
    return found


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_stray_english_check", False) or not applies(loop):
        return ""
    words = strays(text)
    return NOTE.format(words=", ".join(f"\"{w}\"" for w in words)) if words else ""


__all__ = ["DATE_WORDS", "NOTE", "WORDS", "note", "strays"]
