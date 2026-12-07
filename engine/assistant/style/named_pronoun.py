"""
The pronoun of a person named in the same sentence, in that person's gender (owner chat of 24 November 2026, 23:12:
"la passerò io il messaggio a <a woman> e gli dirò che ..."). In Italian the indirect pronoun of a woman is "le", of a
man "gli": a sentence that names exactly one of the given names before "gli" / "le" followed by a verb of telling or
giving ("dirò", "ho detto", "porterò", "augurerò"...) gets that person's form. "gli" as an article ("gli amici"), "le"
as one ("le sue parole"), "glielo" and every other word stay; quotes and code are never touched; a woman and a man
named in it leave it.

fix(text, names) -> the text; names = {first name, lower case: "feminine" | "masculine"}. Until 2026-12-07 the names
came from the framework's persons (persons.everyone()); CarlEgid has none, so without names nothing changes. Pure text.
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


def _named(sentence: str, names: dict[str, str]) -> list[tuple[int, str]]:
    return [(hit.start(), gender) for name, gender in names.items()
            for hit in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", sentence, re.IGNORECASE)]


def fix(text: str, names: dict[str, str] | None = None) -> str:
    """The text with each such pronoun in the gender of the one person its sentence names before it."""
    names = names or {}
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


__all__ = ["FORM", "PRONOUN", "fix"]
