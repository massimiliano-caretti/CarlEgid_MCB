"""
Letter variants: other letters of the kind the example holds. The classes come from Unicode, none is a list for a task:

  accent     a letter that decomposes into an ASCII letter and marks (é, ñ), vowels and consonants apart: a function
             about vowels rightly treats ñ in another way than é
  special    a Latin letter with no decomposition (ß, ø, ł): removing accents does not touch it, so an example with only
             accented letters never asks about these
  Greek, Cyrillic   the letters of the basic alphabet

What says that a letter is not handled, without knowing the right answer: its FATE in the function's result, read by
running the same call with that letter removed, with a space and with a question mark in its place.

  lost       the result is the one without the letter, or with a space or a "?" there
  kept       the letter itself is in the result
  refused    the call raises
  handled    anything else (it became something)

An observation needs ALL of: the example's own letter is handled (or kept) now; this turn changed its fate (a new
function: the example's stated result is met); taking it away changes a little of the result, not all; and at least SHARE of the other letters of its kind have a worse fate.
SHARE is high on purpose. A function that covers most letters and misses rare ones is not "fixed for the example only".
For a result with no text (a number, a boolean) the fate cannot be read; there the relation is "same result as with the
plain letter" (é and e): met by the example since this turn, not met by the others.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Callable

SHARE = 0.75
MIN_TESTED = 4
LOCAL_RATIO = 0.6
LONGEST_SPELLING = 4                     # the characters one letter becomes (щ -> shch)
MAX_MEMBERS = 12
SPACE, MARK = " ", "?"
VOWELS = "aeiou"
LOST, KEPT, REFUSED, HANDLED = "lost", "kept", "refused", "handled"
_BLOCKS = {"GREEK": range(0x3B1, 0x3CA), "CYRILLIC": range(0x430, 0x450)}

# The request (or the docstring) speaks of one alphabet or lists the letters: the others are out of its scope
_ALPHABET = re.compile(
    r"umlaut|eszett|cedill|\b(?:german|french|italian|spanish|portuguese|polish|czech|danish|norwegian|swedish|turkish|"
    r"icelandic|vietnamese|greek|russian|tedesc\w+|frances\w+|italian\w+|spagnol\w+|portoghes\w+|polacc\w+|danes\w+|"
    r"norveges\w+|svedes\w+|turc\w+|grec\w+|russ[oaie])\b", re.IGNORECASE)
_LISTED = re.compile(r"(?<!\w)[\"'`]?([^\W\d_])[\"'`]?\s*(?:->|=>|→|=|:|,|/|\band\b|\be\b|\bto\b|\bin\b)")
_OPEN = re.compile(r"\betc\b|\.\.\.|…|\bsuch as\b|\blike\b|\be\.g\.|\bfor example\b|\b(?:ad|per) esempio\b|\bcome\b", re.IGNORECASE)


def kind_of(letter: str) -> str:
    """The class of a letter ("" for ASCII and for the scripts not covered)."""
    if len(letter) != 1 or ord(letter) < 128 or not letter.isalpha():
        return ""
    base = plain(letter)
    if base:
        return "accented vowel" if base.lower() in VOWELS else "accented consonant"
    name = unicodedata.name(letter, "")
    if name.startswith("LATIN") and unicodedata.normalize("NFKD", letter) == letter:
        return "special letter"
    return next((block for block in _BLOCKS if name.startswith(block)), "")


def plain(letter: str) -> str:
    """é -> e ("" when it does not decompose into an ASCII letter)."""
    base = unicodedata.normalize("NFD", letter)
    return base[0] if len(base) > 1 and base[0].isascii() and base[0].isalpha() else ""


def _mark(letter: str) -> str:
    return unicodedata.normalize("NFD", letter)[1:]


def members(letter: str, covered: set[str]) -> list[str]:
    """Other letters of the same kind and case, none of those the examples hold. Accents: those with the same mark
    first (ü: ä, ö...), then spread over the plain letters and the marks."""
    kind = kind_of(letter)
    pool = [chr(code).upper() if kind in _BLOCKS and letter.isupper() else chr(code)
            for code in _BLOCKS.get(kind, range(0xC0, 0x180))]
    pool = [c for c in dict.fromkeys(pool) if len(c) == 1 and kind_of(c) == kind and c.isupper() == letter.isupper()
            and c not in covered and c.lower() != c.upper()]
    if kind in _BLOCKS:
        return pool[::max(1, len(pool) // MAX_MEMBERS)][:MAX_MEMBERS]
    if not plain(letter):
        return pool[:MAX_MEMBERS]
    chosen = [c for c in pool if _mark(c) == _mark(letter)][:MAX_MEMBERS // 2]
    while len(chosen) < min(MAX_MEMBERS, len(pool)):
        bases, marks = [plain(c) for c in chosen], [_mark(c) for c in chosen]
        chosen.append(min((c for c in pool if c not in chosen),
                          key=lambda c: (bases.count(plain(c)) + marks.count(_mark(c)), ord(c))))
    return chosen


def restricted(*texts: str) -> bool:
    """The texts name one alphabet, or list the letters one by one: the rest of the class is not asked for."""
    for text in texts:
        if _ALPHABET.search(text or ""):
            return True
        listed = [match for match in _LISTED.finditer(text or "") if kind_of(match.group(1))]
        if len({match.group(1) for match in listed}) >= 2:
            around = text[max(0, listed[0].start() - 30):listed[-1].end() + 15]
            if not _OPEN.search(around):                  # "accents like é, è, à..." is a sample, not the list
                return True
    return False


def texts_in(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for pair in value.items() for part in pair for text in texts_in(part)]
    if isinstance(value, (list, tuple, set, frozenset)):
        return [text for item in value for text in texts_in(item)]
    return []


def swap(value: Any, old: str, new: str) -> Any:
    """Every `old` letter of the value's texts replaced: everywhere, so "été" stays a palindrome."""
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, dict):
        return {swap(k, old, new): swap(v, old, new) for k, v in value.items()}
    if type(value) in (list, tuple, set, frozenset):
        return type(value)(swap(item, old, new) for item in value)
    return value


@dataclass
class LetterPlan:
    """The calls that show the fate of one letter of one example and of its neighbours."""
    letter: str
    kind: str
    others: list[str] = field(default_factory=list)
    times: int = 1                                        # how often it occurs in the example

    def needed(self) -> list[str]:
        bases = [plain(c) for c in [self.letter, *self.others]]
        return list(dict.fromkeys(["", SPACE, MARK, *self.others, *[base for base in bases if base]]))


def plans(example_values: list[Any], covered: set[str]) -> list[LetterPlan]:
    """One plan per kind of letter in the example, on a letter inside a word when there is one."""
    text = "\n".join(text for value in example_values for text in texts_in(value))
    best: dict[str, tuple[bool, str]] = {}
    for index, c in enumerate(text):
        kind = kind_of(c)
        if kind:
            inside = 0 < index < len(text) - 1 and text[index - 1].isalpha() and text[index + 1].isalpha()
            if kind not in best or (inside and not best[kind][0]):
                best[kind] = (inside, c)
    found = [LetterPlan(c, kind, members(c, covered), text.count(c)) for kind, (_inside, c) in best.items()]
    return [plan for plan in found if len(plan.others) >= MIN_TESTED]


# --------------------------------------------------------------------------- #
# Reading the results
# --------------------------------------------------------------------------- #

Result = Callable[[str], "dict | None"]           # what stands in the letter's place -> the outcome of that call


def _same(a: dict | None, b: dict | None) -> bool:
    return bool(a and b and a.get("s") == "ret" == b.get("s") and a.get("h") == b.get("h"))


def fate(letter: str, result: Result) -> str:
    """The fate of a letter in a text result ("" when it cannot be read)."""
    out = result(letter)
    if out is None or out.get("s") == "timeout":
        return ""
    if out.get("s") == "exc":
        return REFUSED
    if any(_same(out, result(other)) for other in ("", SPACE, MARK)):
        return LOST
    text = out.get("r") or ""
    return KEPT if any(form in text for form in {letter, letter.lower(), letter.upper()} if len(form) == 1) else HANDLED


def _local(plan: LetterPlan, result: Result) -> bool:
    """Taking the letter away changes a little of the result, a few characters for each time it occurs. Otherwise the
    whole word is what the code knows (a dictionary, a keyword, a spoken command), and another letter makes another
    word."""
    with_it, without = ((result(place) or {}).get("r") or "" for place in (plan.letter, ""))
    if abs(len(with_it) - len(without)) > LONGEST_SPELLING * plan.times:
        return False
    return SequenceMatcher(None, with_it.strip("'\""), without.strip("'\""), autojunk=False).ratio() >= LOCAL_RATIO


def _is_text(out: dict | None) -> bool:
    return bool(out) and out.get("s") == "ret" and any(quote in (out.get("r") or "") for quote in "'\"")


def _plain_like(letter: str, result: Result) -> bool | None:
    """The call gives the same result with the plain letter (None: not comparable)."""
    base = plain(letter)
    out = result(letter) if base else None
    if out is None or result(base) is None or out.get("s") == "timeout":
        return None
    return _same(out, result(base))


@dataclass
class LetterFinding:
    plan: LetterPlan
    fate: str                                             # the commonest worse fate; "" = differs from the plain letter
    letters: list[str] = field(default_factory=list)


def judge(plan: LetterPlan, new: Result, old: Result | None) -> LetterFinding | None:
    """old None: a new function (the caller checked the example's stated result)."""
    now = new(plan.letter)
    if now is None or now.get("s") != "ret":
        return None
    if _is_text(now):
        mine = fate(plan.letter, new)
        if mine not in (HANDLED, KEPT) or (old is not None and fate(plan.letter, old) in ("", mine)):
            return None
        if mine == HANDLED and not _local(plan, new):
            return None
        others = plan.others
        if mine == HANDLED and plain(plan.letter) and not _plain_like(plan.letter, new):
            # ü -> "ue" is the spelling of one alphabet, not "accents removed": only the same mark is its class
            others = [c for c in others if _mark(c) == _mark(plan.letter)]
        read = [(c, fate(c, new)) for c in others]
        worse = {LOST, REFUSED} | ({KEPT} if mine == HANDLED else set())
        bad = [(c, f) for c, f in read if f in worse]
        tested = [c for c, f in read if f]
    elif now.get("t") in ("bool", "int", "float") and plan.kind.startswith("accented"):
        if _plain_like(plan.letter, new) is not True or (old is not None and _plain_like(plan.letter, old) is not False):
            return None
        read_plain = [(c, _plain_like(c, new)) for c in plan.others]
        bad = [(c, "") for c, like in read_plain if like is False]
        tested = [c for c, like in read_plain if like is not None]
    else:
        return None
    if len(tested) < MIN_TESTED or len(bad) < SHARE * len(tested):
        return None
    fates = [f for _c, f in bad]
    common = max(dict.fromkeys(fates), key=fates.count)
    return LetterFinding(plan, common, [c for c, f in bad if f == common])


__all__ = ["HANDLED", "KEPT", "LOST", "LetterFinding", "LetterPlan", "REFUSED", "judge", "kind_of", "members", "plans",
           "restricted", "swap", "texts_in"]
