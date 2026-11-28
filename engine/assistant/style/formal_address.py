"""
The formal "Lei" of courtesy said to the one she always calls "tu" (the owner's chat of 23 November 2026, 19:42,
qwen3.5:9b, a medical image: "Mi scusi, non posso fornire analisi mediche...", a generic assistant's voice in her own
chat space). The subjunctive check (engine/agents/loop/formal_you.py) saw none of it: the courtesy forms are
imperatives and pronouns of "Lei". Pure text, Italian only, no model:

  COURTESY   the imperatives of "Lei" that are never anything else ("mi scusi", "mi dica", "mi creda", "si figuri",
             "non si preoccupi", "mi permetta", "abbia pazienza", "si accomodi"), and a capitalised "La" / "Le" before a
             verb of speaking to someone opening a sentence ("La ringrazio", "Le consiglio", "Le chiedo scusa");
             "spero che mi scusi", "che tu non mi creda" (a subjunctive of someone else: SOMEONE_ELSE) and a lower-case
             "la ringrazio" (maybe a third woman) are left alone.
  found(text)   the first such words, "" when none (the chat gate's and the talks' formal_you).
  fix(text)     each one put in its single "tu" form ("Mi scusi" -> "Scusami", "non si preoccupi" -> "non
                preoccuparti", "La ringrazio" -> "Ti ringrazio"): her answer once its one rewrite is spent, and every
                talk line (misforms.fix runs it). Quotes and code are the caller's to keep (misforms).
"""

from __future__ import annotations

import re

TU_FORMS = {"mi scusi": "scusami", "mi dica": "dimmi", "mi creda": "credimi", "si figuri": "figurati",
            "non si preoccupi": "non preoccuparti", "mi permetta": "permettimi", "abbia pazienza": "abbi pazienza",
            "si accomodi": "accomodati", "si rivolga": "rivolgiti"}
_VERBS = r"(?:ringrazio|prego|consiglio|auguro|chiedo|assicuro|ricordo|confermo|suggerisco)"
COURTESY = re.compile(r"(?<![\w'’])(?P<form>" + "|".join(sorted(TU_FORMS, key=len, reverse=True)).replace(
    " ", r"\s+") + r")(?![\w'’])|(?<![\w'’])(?P<pronoun>L[ae])\s+(?P<verb>" + _VERBS + r")(?![\w'’])", re.IGNORECASE)


SOMEONE_ELSE = re.compile(r"(?<![\w'’])(?:che|tu|lui|lei|loro|se)(?:\s+non)?\s+$", re.IGNORECASE)


def _cased(word: str, like: str) -> str:
    return word[:1].upper() + word[1:] if like[:1].isupper() else word


def _tu(match: re.Match) -> str:
    if match.group("pronoun"):                          # only ever a sentence's opening "La" / "Le" (_hits)
        return "Ti " + match.group("verb")
    form = match.group("form")
    return _cased(TU_FORMS[" ".join(form.lower().split())], form)


def _starts_sentence(match: re.Match) -> bool:
    before = match.string[:match.start()].rstrip()
    return not before or before[-1] in ".!?\n:"


def _hits(text: str) -> list[re.Match]:
    """The courtesy forms of "Lei": an imperative anywhere, a capitalised "La" / "Le" opening a sentence."""
    out = []
    for match in COURTESY.finditer(text or ""):
        pronoun = match.group("pronoun")
        if pronoun and (pronoun not in ("La", "Le") or not _starts_sentence(match)):
            continue
        if SOMEONE_ELSE.search(text[max(0, match.start() - 20):match.start()]):
            continue                                     # "che tu non mi creda": a subjunctive of another subject
        out.append(match)
    return out


def found(text: str) -> str:
    """The first courtesy form of "Lei" in the text ("" when none)."""
    hits = _hits(text)
    return " ".join(hits[0].group(0).split()) if hits else ""


def tu_of(words: str) -> str:
    """The "tu" form of courtesy words found() gave ("Mi scusi" -> "Scusami")."""
    return fix(words)


def fix(text: str) -> str:
    """The text with each courtesy form of "Lei" in its "tu" form."""
    if not text or not COURTESY.search(text):
        return text
    hits = _hits(text)
    for match in reversed(hits):
        text = text[:match.start()] + _tu(match) + text[match.end():]
    return text


__all__ = ["COURTESY", "TU_FORMS", "fix", "found", "tu_of"]
