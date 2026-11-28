"""
"Lei" for the person she always calls "tu" (agent.answer_formal_you_check).

Live 2026-11-17 13:40 (the main person, qwen3.5:9b): to "oggi devo lavorare molto purtroppo !" she answered
"capisco che stia lavorando molto oggi" -- the formal "Lei" form, to the owner she has always called "tu".

THE RULE (rules only, Italian answers): a feeling or knowing verb + "che" + a bare third-person subjunctive of a verb
that is almost always about a person (stia, debba, possa, voglia, vada, faccia, ti / si senta), with NO subject
between them ("capisco che tu stia" is right; "capisco che lui stia", "che <name> debba" are a third person) and no
name or "lui" / "lei" earlier in the sentence (a vocative "Alex," and a plain first word "Va" are not a name).
"sia" / "abbia" are left out: "spero che sia passato" is about a thing.
Measured on her 1686 saved answers: 2 hits, both the formal slip ("capisco che stia lavorando", "Mi dispiace che debba
partire"); the 15 "che tu stia / sia / abbia" untouched. One rewrite naming the words, never a replacement by code.
"""

from __future__ import annotations

import re
from typing import Any

# an adverb may stand before "che" (live 2026-11-22 20:12: "Capisco perfettamente che stia lavorando" went out)
FORMAL = re.compile(r"\b(?:capisco|immagino|spero|vedo|so|mi\s+dispiace|mi\s+fa\s+piacere|sono\s+(?:content|felic)[aeio]|"
                    r"sono\s+(?:sicur|lieta|lieto)[aeio]?)(?:\s+(?:[a-zà-ù]+mente|bene|davvero|proprio|molto|tanto|"
                    r"così|già))?\s+che\s+(stia|debba|possa|voglia|vada|faccia|si\s+senta)\b", re.IGNORECASE)
THIRD = re.compile(r"\b(?:lui|lei|loro|egli|ella)\b|\b[A-ZÀ-Ý][a-zà-ÿ]{2,}\b")
SENTENCE_START = re.compile(r"[.!?\n]\s*")
TU_FORMS = {"stia": "stai", "debba": "devi", "possa": "puoi", "voglia": "vuoi", "vada": "vai", "faccia": "fai",
            "si senta": "ti senti"}
NOTE = ("[System note] You call the person \"tu\", never \"Lei\": \"{said}\" speaks to them formally. Write the same "
        "answer again with \"tu\" (\"{right}\").")


def _word(token: str) -> bool:
    """A capitalised first word of a sentence that is a plain Italian word ("Va", "Capisco"), not a name."""
    from engine.assistant.style.italian_words import available, known
    from engine.core import persons

    if token in persons.known_names():                 # a name may also be a word (a myth's heroine)
        return False
    return token.lower() in ("va", "mi", "ti", "ok", "si", "sì") or (available() and known(token.lower()))


def formal(text: str) -> tuple[str, str] | None:
    """(the formal words, the tu form) of an Italian answer, else None; the courtesy forms of "Lei" too ("Mi scusi",
    live 2026-11-23 19:42: style/formal_address.py)."""
    from engine.assistant.style import formal_address

    courtesy = formal_address.found(text)
    if courtesy:
        return courtesy, formal_address.tu_of(courtesy)
    for match in FORMAL.finditer(text or ""):
        starts = [found.end() for found in SENTENCE_START.finditer(text, 0, match.start())]
        sentence = text[starts[-1] if starts else 0:match.start()]
        # a name or a third-person pronoun before it in its sentence (the vocative "Alex," is him: left out)
        named = [found.group(0) for found in THIRD.finditer(sentence)
                 if not re.match(r"\s*,", sentence[found.end():found.end() + 2])
                 and not (found.start() == len(sentence) - len(sentence.lstrip()) and _word(found.group(0)))]
        if named:
            continue
        verb = " ".join(match.group(1).lower().split())
        return " ".join(match.group(0).split()), TU_FORMS[verb]
    return None


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.language_check import CLEAR, _scores

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_formal_you_check", False) or not applies(loop):
        return ""
    if _scores(text or "").get("it", 0) < CLEAR:
        return ""
    found = formal(text)
    return NOTE.format(said=found[0], right=found[1]) if found else ""


__all__ = ["NOTE", "formal", "note"]
