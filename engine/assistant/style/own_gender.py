"""
The masculine mirror of the Italian feminine self-references, for the words CarlEgid writes and checks in Italian
(the owner, 2026-11-18: every repair made in the feminine is made in the masculine too).

Found 2026-11-18 (a profile of gender "masculine"): the checks and fixed sentences were
written for a woman. The chat's voice check flagged "sono stanco" as a slip and turned it into "sono stanca", every
model-written repair went through the same feminine fix, a talk line was made feminine whoever said it, and the
answer to "come stai?" read "mi sento un po' sola".

WHAT IS HERE
  masculine(text)    his own Italian feminine self-references made masculine: the mirror of gender_agreement.fix
                     (the same frames, adverbs and chains: "mi sento un po' stanca e sola" -> "stanco e solo"), with
                     the inverse of its list; a feminine participle after a frame of his ("mi sono svegliata") turns
                     masculine, a noun never ("sono una persona", "è stata una bella giornata": no frame of "io").
                     Nothing inside quotes or code changes. self_gender.py and gender_agreement.py use it for a
                     masculine choice (gender_choice.py).
"""

from __future__ import annotations

import re
from functools import lru_cache

# feminine words that are not participles of "io" after a frame (nouns ending like one: "sono di serata")
NOT_PARTICIPLES = {"giornata", "serata", "nottata", "mattinata", "passeggiata", "risata", "entrata", "uscita",
                   "partita", "salita", "vita", "data", "strada", "volta", "ita", "stata"}
# "stata" is handled by the list (stata > stato); "sola" is not in gender_agreement's list (masculine "solo" is
# ambiguous there), but the feminine is never "only": "mi sento sola" can only be alone
EXTRA = {"sola": "solo", "stessa": "stesso", "colei": "colui"}
SELF_PRONOUNS = {"me stessa": "me stesso", "io stessa": "io stesso"}
FEMININE_PARTICIPLE = re.compile(r"^[a-zà-ù]{2,}(?:at|ut|it)a$")


@lru_cache(maxsize=1)
def table() -> dict[str, str]:
    """feminine -> masculine: the inverse of gender_agreement's list (and its Italian catalog's), plus EXTRA."""
    from engine.assistant.style import gender_agreement

    found = {feminine: masculine for masculine, feminine in gender_agreement.pairs().items() if feminine != masculine}
    return {**found, **EXTRA}


def masculine(text: str) -> str:
    """His Italian feminine self-references made masculine (see the module docstring); anything else unchanged."""
    if not text:
        return text
    from engine.assistant.style import gender_agreement as agreement

    direct = tuple(word[:-1] + "a" for word in agreement.DIRECT)          # "sono stata contenta" -> "stato contento"
    return agreement._agree(text, agreement.FRAMES, SELF_PRONOUNS, table(), FEMININE_PARTICIPLE, "o",
                            NOT_PARTICIPLES, direct)
