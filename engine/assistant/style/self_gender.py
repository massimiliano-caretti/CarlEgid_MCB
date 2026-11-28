"""
The speaker's own words about herself, or himself, in the speaker's gender (person.json), with the dictionary in
place of a closed list (the owner, 2026-11-24: a male person's owner-chat answers of 6 November said "sono
soddisfatta", "sono un po' agitata"; their root, before G:001.0359, was a prompt and repairs written for a woman).
One rule for the talks' second look (talk_nets.gender_again) and for every personal owner-chat answer:

  mismatches(text, gender)   (start, end) of each word right after a frame of "io" ("sono", "ero", "sarò",
                             "sarei", "resto", "rimango", "mi sento", "mi sentivo", "mi sono", "mi ero"; an adverb
                             between: "un po'", "molto", "così"...) in -o or -a, a gendered word the dictionary knows
                             in all four forms (adjective_stem), whose gender is not the speaker's: "sono soddisfatta"
                             of a man, "mi sento stanco" of a woman. A singular word in -o / -a after "sono" can only
                             agree with "io" (the third person plural takes -i / -e). Adverbs and pronouns that end
                             so ("molto", "solo", "tutto", "altro": NOT_SELF) and anything in quotes or code pass.
  agreed(text, gender)       the text with each such word in the speaker's gender, when the dictionary knows that
                             form; the rest unchanged
  examples(text, gender)     a correction note with the Italian examples in quotes said in the speaker's gender:
                             the notes are written for a woman ("sono stanca") and a man's rewrite copied them
  adjective_stem(stem)       the stem known in -o, -a, -i, -e (-hi, -he after c or g)

Measured, read-only, as if it ran on all: the woman's 180 owner-chat answers 0 hits, her talk lines (2703) and the
drafts the talk checks caught (526) 1 hit, true ("sarò più quieto"); the man's 13 owner-chat answers 2 hits, both
true (the two above). Pure text; Italian only; no dictionary = nothing.
"""

from __future__ import annotations

import re
from functools import lru_cache

_I = re.IGNORECASE
PROTECTED = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)
QUOTE = re.compile(r"\"([^\"\n]*)\"|“([^”\n]*)”|«([^»\n]*)»|\\\"([^\"\\]*)\\\"")
SELF_FRAME = re.compile(r"(?<![\w'’])(?:io\s+)?(?:sono|ero|sarò|sarei|resto|rimango|mi\s+sento|mi\s+sentivo|mi\s+sono|"
                        r"mi\s+ero)\s+(?:(?:molto|così|tanto|davvero|un\s+po['’]|sempre|anche|più|ancora|già|"
                        r"proprio|abbastanza|piuttosto)\s+)?(?P<word>[a-zà-ù]{3,})(?P<end>[oa])(?!\w)", _I)
# words in -o / -a after those frames that are no adjective of the speaker (adverbs, "tutto", "altro")
NOT_SELF = set("molto tanto poco troppo proprio piano solo certo dentro sopra sotto accanto ancora appena vero tutto tutta "
               "spesso dopo meno altro altra subito presto davvero allora ora sempre quasi forse".split())
WRONG_END = {"feminine": "o", "masculine": "a"}
NEVER = re.compile(r"(?<!\w)(?:never|not|no|nor|instead\s+of|mai)\b[^\"“«]*$", _I)


@lru_cache(maxsize=4096)
def adjective_stem(stem: str) -> bool:
    """The dictionary knows the stem in all four forms (-o, -a, -i, -e; -hi, -he after c or g: "stanco", "stanchi"): a
    gendered adjective (or such a noun)."""
    from engine.assistant.style.italian_words import known

    plural = "h" if stem[-1:] in ("c", "g") else ""
    return bool(known(stem + "o") and known(stem + "a") and all(known(stem + end) or plural and known(stem + plural + end)
                                                                for end in "ie"))


def _free(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in PROTECTED.finditer(text or "")]


def mismatches(text: str, gender: str) -> list[tuple[int, int]]:
    """(start, end) of each word of the speaker about the speaker in the other gender (see the docstring)."""
    from engine.assistant.style.italian_words import available

    wrong = WRONG_END.get(str(gender or ""))
    if wrong is None or not text or not available():
        return []
    kept = _free(text)
    return [(match.start("word"), match.end("end")) for match in SELF_FRAME.finditer(text)
            if match.group("end").lower() == wrong and not any(a <= match.start() < b for a, b in kept)
            and (match.group("word") + match.group("end")).lower() not in NOT_SELF
            and adjective_stem(match.group("word").lower())]


def agreed(text: str, gender: str) -> str:
    """The text with the speaker's words about the speaker in the speaker's gender (the dictionary's form only)."""
    from engine.assistant.style.italian_words import known

    spans = mismatches(text, gender)
    right = "a" if gender == "feminine" else "o"
    for start, end in reversed(spans):
        word = text[start:end]
        new = word[:-1] + (right.upper() if word[-1].isupper() else right)
        if known(new.lower()):
            text = text[:start] + new + text[end:]
    return text


def examples(text: str, gender: str) -> str:
    """A note's quoted Italian examples in the speaker's gender: only words after a frame of "io" (a word of someone
    else, "non sei sola", stays as it is)."""
    if gender not in WRONG_END or not text:
        return text
    from engine.assistant.style import gender_agreement, own_gender

    def own(match: re.Match) -> str:
        if NEVER.search(text[max(0, match.start() - 14):match.start()]):
            return match.group(0)                        # a wrong form shown as wrong ("never \"sono riposa\"")
        index = next(i for i in range(1, 5) if match.group(i) is not None)
        inner = match.group(index)
        said = agreed(own_gender.masculine(inner) if gender == "masculine" else gender_agreement.fix(inner), gender)
        whole = match.group(0)
        return whole[:match.start(index) - match.start()] + said + whole[match.end(index) - match.start():]

    return QUOTE.sub(own, text)


__all__ = ["NOT_SELF", "SELF_FRAME", "adjective_stem", "agreed", "examples", "mismatches"]
