"""
Numbers written in words, Italian and English, read as numbers (their talk of 14 November 2026, 10:20: "La febbre a
novantatré gradi", a fever's degrees in words that the digit rules never saw).

  number(words)        the value of one number in words ("novantatré" 93, "centoventi" 120, "duemilacinque" 2005,
                       "ninety-three" 93, "one hundred and five" 105, "tre" 3), None when the words are no number
  NUMBER               a regular expression of a number in words, Italian or English, as a run of words (lower case)
  numbers(text)        (start, end, value) of each number in words of a text

Italian joins a number into one word, dropping the vowel of a ten before "uno" / "otto" ("ventuno", "trentotto") and
of "cento" before "otto" / "ottanta" ("centotto"); "tre" at the end takes an accent ("ventitré"). English writes
words apart, a ten and a unit joined by a hyphen. Pure text, no model, no dependency.
"""

from __future__ import annotations

import re
import unicodedata

UNITS_IT = {"uno": 1, "un": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7,
            "otto": 8, "nove": 9}
TEENS_IT = {"dieci": 10, "undici": 11, "dodici": 12, "tredici": 13, "quattordici": 14, "quindici": 15, "sedici": 16,
            "diciassette": 17, "diciotto": 18, "diciannove": 19}
TENS_IT = {"venti": 20, "trenta": 30, "quaranta": 40, "cinquanta": 50, "sessanta": 60, "settanta": 70, "ottanta": 80,
           "novanta": 90}
UNITS_EN = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
            "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS_EN = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
           "ninety": 90}
SCALES_EN = {"hundred": 100, "thousand": 1000}


def _plain(text: str) -> str:
    """Lower case without accents ("ventitré" -> "ventitre")."""
    return "".join(char for char in unicodedata.normalize("NFD", str(text or "").lower())
                   if unicodedata.category(char) != "Mn")


def _below_100(word: str) -> int | None:
    if not word:
        return 0
    if word in UNITS_IT:
        return UNITS_IT[word]
    if word in TEENS_IT:
        return TEENS_IT[word]
    for ten, value in TENS_IT.items():
        for stem in (ten, ten[:-1]):                 # "venti" / "vent" before "uno", "otto"
            if word.startswith(stem):
                rest = word[len(stem):]
                if not rest and stem == ten:
                    return value
                if rest in UNITS_IT and rest not in ("un", "una") and (stem == ten) != (rest in ("uno", "otto")):
                    return value + UNITS_IT[rest]
    return None


def _below_1000(word: str) -> int | None:
    at = word.find("cent")
    if at < 0:
        return _below_100(word)
    head, tail = word[:at], word[at + len("cent"):]
    hundreds = 1 if not head else UNITS_IT.get(head) if head not in ("un", "una", "uno") else None
    if hundreds is None:
        return None
    if tail.startswith("ott"):                       # "centotto", "centottanta": the "o" of "cento" is dropped
        pass
    elif tail.startswith("o"):
        tail = tail[1:]
    else:
        return None
    rest = _below_100(tail)
    return None if rest is None else hundreds * 100 + rest


def _italian(word: str) -> int | None:
    """One Italian number word (below a million)."""
    if word == "mille":
        return 1000
    if word.startswith("mille"):
        rest = _below_1000(word[len("mille"):])
        return None if rest is None else 1000 + rest
    if "mila" in word:
        head, tail = word.split("mila", 1)
        thousands, rest = _below_1000(head), _below_1000(tail)
        return None if not thousands or thousands < 2 or rest is None else thousands * 1000 + rest
    return _below_1000(word)


def _english(words: list[str]) -> int | None:
    total, current, seen = 0, 0, False
    for word in words:
        if word == "and" and seen:
            continue
        if word in UNITS_EN:
            current += UNITS_EN[word]
        elif word in TENS_EN:
            current += TENS_EN[word]
        elif word in SCALES_EN and seen:
            if SCALES_EN[word] == 100:
                current = max(current, 1) * 100
            else:
                total, current = total + max(current, 1) * 1000, 0
        else:
            return None
        seen = True
    return total + current if seen else None


def number(words: str) -> int | None:
    """The value of a number in words, Italian or English; None when the words are no number."""
    plain = _plain(words).strip()
    if not plain:
        return None
    parts = [part for part in re.split(r"[\s-]+", plain) if part]
    if len(parts) == 1 and parts[0].isalpha():
        value = _italian(parts[0])
        if value is not None and not (parts[0] in UNITS_IT and parts[0] in ("un", "una")):
            return value
    return _english(parts)


_EN_WORD = "|".join(sorted([*UNITS_EN, *TENS_EN, *SCALES_EN], key=len, reverse=True))
# an Italian number word is built of these pieces only: a word of them that number() reads is a number
_IT_PIECE = r"(?:[a-zàèéìòù]*(?:uno|due|tre|tré|quattro|cinque|sei|sette|otto|nove|dieci|undici|dodici|tredici|" \
            r"quattordici|quindici|sedici|diciassette|diciotto|diciannove|venti|trenta|quaranta|cinquanta|sessanta|" \
            r"settanta|ottanta|novanta|cento|mille|mila))"
NUMBER = re.compile(rf"(?<![\w-])(?:{_IT_PIECE}|(?:{_EN_WORD})(?:(?:[\s-]+(?:and\s+)?)(?:{_EN_WORD}))*)(?![\w-])",
                    re.IGNORECASE)


def numbers(text: str) -> list[tuple[int, int, int]]:
    """(start, end, value) of each number in words of a text."""
    out = []
    for found in NUMBER.finditer(text or ""):
        value = number(found.group(0))
        if value is not None:
            out.append((found.start(), found.end(), value))
    return out


__all__ = ["NUMBER", "number", "numbers"]
