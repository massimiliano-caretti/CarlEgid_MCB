"""
The pronoun of a person named in the same sentence, in that person's gender (owner chat of 24 November 2026, 23:12:
"la passerò io il messaggio a <the friend> e gli dirò che ..." of a woman). In Italian the indirect pronoun of a woman
is "le", of a man "gli": a sentence that names exactly one person of the framework (persons.everyone(), her gender
from person.json) before "gli" / "le" followed by a verb of telling or giving ("dirò", "ho detto", "porterò",
"augurerò"...) gets the person's own form. "gli" as an article ("gli amici"), "le" as one ("le sue parole"), "glielo"
and every other word stay; quotes and code are never touched; a person of no known gender, or a woman and a man
named in it, leave it.

fix(text, genders) -> the text; genders() -> {first name, lower case: "feminine" | "masculine"} of the framework's
persons. Pure text; a male person or a male friend gets "gli" the same way.
"""

from __future__ import annotations

import re

_VERBS = (r"(?:dir[òo]|dico|direi|dirò|racconter[òo]|racconto|scriver[òo]|scrivo|chieder[òo]|chiedo|augurer[òo]|"
          r"auguro|riferir[òo]|riferisco|porter[òo]|porto|passer[òo]|passo|dar[òo]|do|mander[òo]|mando|far[òo]\s+sapere|"
          r"spiegher[òo]|spiego|lascer[òo]|lascio|ho\s+(?:già\s+)?(?:detto|scritto|raccontato|chiesto|augurato|riferito|"
          r"passato|mandato|portato|dato|spiegato|lasciato|fatto\s+sapere))")
PRONOUN = re.compile(rf"(?<![\w'’])(?P<pronoun>[Gg]li|[Ll]e)\s+(?={_VERBS}(?!\w))")
SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")
PROTECTED = re.compile(r"`[^`]*`|«[^»]*»|\"[^\"]*\"|“[^”]*”")
FORM = {"feminine": "le", "masculine": "gli"}


def genders() -> dict[str, str]:
    """The framework's persons by first name (lower case) with their grammatical gender, when known."""
    from engine.core import persons

    found = {}
    for who in persons.everyone():
        name, gender = str(getattr(who, "name", "") or "").split(" ")[0].lower(), getattr(who, "gender", "")
        if name and gender in FORM:
            found[name] = gender
    return found


def _named(sentence: str, names: dict[str, str]) -> list[tuple[int, str]]:
    return [(hit.start(), gender) for name, gender in names.items()
            for hit in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", sentence, re.IGNORECASE)]


def fix(text: str, names: dict[str, str] | None = None) -> str:
    """The text with each such pronoun in the gender of the one person its sentence names before it."""
    names = genders() if names is None else names
    if not text or not names or not PRONOUN.search(text):
        return text
    spans = [(hit.start(), hit.end()) for hit in PROTECTED.finditer(text)]
    out, cursor = [], 0
    for piece in SENTENCE.finditer(text):
        sentence, start = piece.group(0), piece.start()
        named = _named(sentence, names)
        if len({gender for _, gender in named}) != 1:          # nobody named, or a woman and a man: left as it is
            continue
        for hit in PRONOUN.finditer(sentence):
            at = start + hit.start("pronoun")
            before = [gender for position, gender in named if position < hit.start()]
            if not before or any(a <= at < b for a, b in spans):
                continue
            right = FORM[before[-1]]
            word = hit.group("pronoun")
            if word.lower() != right:
                out.append(text[cursor:at])
                out.append(right.capitalize() if word[0].isupper() else right)
                cursor = at + len(word)
    out.append(text[cursor:])
    return "".join(out)


__all__ = ["FORM", "PRONOUN", "fix", "genders"]
