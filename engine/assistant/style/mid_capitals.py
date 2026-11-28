"""
A capital letter in the middle of an Italian sentence on a word that is never a name (their talk of 22 November 2026,
08:06: "spero che oggi Possiamo goderci questo momento"): the word is written lower case again, no model needed.

Only words that cannot be a name or begin a title: Italian function words and auxiliaries (CLOSED) and verbs of
"noi" ("-iamo", six letters or more). Never after a sentence end, a colon or an opening quote,
never inside quotes, never before another capitalised word ("La Spezia", "Il Bacio": a name or a title).
"""

from __future__ import annotations

import re

QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»")
CLOSED = frozenset("""che non il lo la le gli un una uno di da in con su per tra fra ma e o se mi ti ci vi si ne sono
sei siamo siete ho hai ha abbiamo avete hanno anche ancora molto poi così come quando perché oggi domani ieri
possiamo dobbiamo vogliamo potete dovete volete del della dei delle nel nella al alla sul sulla questo questa
quello quella io tu noi voi lui lei loro""".split())
# a capitalised word right after a lower-case word and a space, before a lower-case word or the end
MID = re.compile(r"(?<=[a-zà-ù,]\s)([A-ZÀ-Ý][a-zà-ù]+)(?=[\s,.;:!?]|$)(?!\s+[A-ZÀ-Ý])")


def _never_a_name(word: str) -> bool:
    lower = word.lower()
    return lower in CLOSED or len(lower) >= 6 and lower.endswith("iamo")


def fix(text: str) -> str:
    """The line with such words lower case again (quoted parts left as they are)."""
    if not text or not MID.search(text):
        return text
    out, last = [], 0
    for quoted in list(QUOTED.finditer(text)) + [None]:
        end = quoted.start() if quoted is not None else len(text)
        out.append(MID.sub(lambda match: match.group(1).lower() if _never_a_name(match.group(1)) else match.group(1),
                           text[last:end]))
        if quoted is not None:
            out.append(quoted.group(0))
            last = quoted.end()
    return "".join(out)


__all__ = ["CLOSED", "fix"]
