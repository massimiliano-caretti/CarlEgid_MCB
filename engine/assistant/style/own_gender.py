"""
The speaking person's own grammatical gender, from her or his person.json, for the words the self writes and checks
in Italian (the owner, 2026-11-18: every repair made to the women persons is made to a man too, taking into account
that he is male).

Found 2026-11-18 (a user's person, gender "masculine"): the self's checks and fixed sentences were
written for a woman. The chat's voice check flagged "sono stanco" as a slip and turned it into "sono stanca", every
model-written repair went through the same feminine fix, a talk line was made feminine whoever said it, and the
answer to "come stai?" read "mi sento un po' sola".

WHAT IS HERE
  of(person_id)      "feminine" | "masculine" | "neutral" of the person (the one speaking in this turn by default)
  letter(person_id)  "f" | "m" | "" (the short form the self-claim records use, as owner_gender does)
  masculine(text)    his own Italian feminine self-references made masculine: the mirror of gender_agreement.fix
                     (the same frames, adverbs and chains: "mi sento un po' stanca e sola" -> "stanco e solo"), with
                     the inverse of its list; a feminine participle after a frame of his ("mi sono svegliata") turns
                     masculine, a noun never ("sono una persona", "è stata una bella giornata": no frame of "io").
                     Nothing inside quotes or code changes.
  like(whom)         " like you" / " like me" after "a woman" only when the reference person is a woman too
  own(text)          the text in the speaker's gender: masculine(text) for a man, the text unchanged otherwise (the
                     feminine is what every template already says).
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.core import persons

GENDERS = ("feminine", "masculine", "neutral")
LETTERS = {"feminine": "f", "masculine": "m", "neutral": ""}
# feminine words that are not participles of "io" after a frame (nouns ending like one: "sono di serata")
NOT_PARTICIPLES = {"giornata", "serata", "nottata", "mattinata", "passeggiata", "risata", "entrata", "uscita",
                   "partita", "salita", "vita", "data", "strada", "volta", "ita", "stata"}
# "stata" is handled by the list (stata > stato); "sola" is not in gender_agreement's list (masculine "solo" is
# ambiguous there), but the feminine is never "only": "mi sento sola" can only be alone
EXTRA = {"sola": "solo", "stessa": "stesso", "colei": "colui"}
SELF_PRONOUNS = {"me stessa": "me stesso", "io stessa": "io stesso"}
FEMININE_PARTICIPLE = re.compile(r"^[a-zà-ù]{2,}(?:at|ut|it)a$")


def of(person_id: str | None = None) -> str:
    """The person's grammatical gender (the one speaking in this turn by default); "neutral" when unknown."""
    try:
        gender = str(persons.person(person_id or persons.speaker()).gender or "").lower()
    except Exception:                                    # noqa: BLE001 -- no person configured: her default
        return "feminine"
    return gender if gender in GENDERS else "neutral"


def letter(person_id: str | None = None) -> str:
    return LETTERS[of(person_id)]


def is_masculine(person_id: str | None = None) -> bool:
    return of(person_id) == "masculine"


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


def like(whom: str, person_id: str | None = None) -> str:
    """" like you" / " like me" after "a woman" when the person (the reference one by default) is one too."""
    return f" like {whom}" if of(person_id or persons.reference()) == "feminine" else ""


def own(text: str, person_id: str | None = None) -> str:
    """The text in the speaker's own gender (masculine(text) for a man; unchanged otherwise)."""
    return masculine(text) if is_masculine(person_id) else text


__all__ = ["GENDERS", "is_masculine", "letter", "like", "masculine", "of", "own", "table"]
