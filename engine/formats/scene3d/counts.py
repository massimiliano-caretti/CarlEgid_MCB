"""
How many of a thing a free object name asks for: "tre pesci rossi", "three goldfish", "deux chats", "una coppia di
cigni", "a dozen apples", "12 sedie" (pure Python, plain data; the five languages of the object library, matched on
library.normalise'd words). Only clear numbers, 1 to 30: "some", "alcuni", "quelques" are no number.

    NUMBERS                     one-word number -> value ("tre" 3, "vingt-deux" 22, "einundzwanzig" 21)
    PHRASES                     several words -> value ("a pair of" 2, "una dozzina di" 12, "vingt et un" 21)
    number_at(words, at) -> (value, length) | None      the number phrase starting at word `at`
    counted(words, start) -> (value, positions) | None  the number said before word `start` (the thing's name): only
                                articles, "of" and adjectives may stand between ("three small red fish")
    is_number_word(word)        a word of a number phrase (the library never notes it as a detail it cannot make)
"""

from __future__ import annotations

import re
from functools import lru_cache

MAX_SAID = 30

_EN = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
       "eighteen nineteen twenty").split()
_IT = ("uno due tre quattro cinque sei sette otto nove dieci undici dodici tredici quattordici quindici sedici "
       "diciassette diciotto diciannove venti").split()
_FR = ("un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit "
       "dix-neuf vingt").split()
_ES = ("uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete "
       "dieciocho diecinueve veinte").split()
_DE = ("eins zwei drei vier funf sechs sieben acht neun zehn elf zwolf dreizehn vierzehn funfzehn sechzehn siebzehn "
       "achtzehn neunzehn zwanzig").split()


def _numbers() -> dict[str, int]:
    out: dict[str, int] = {}
    for words in (_EN, _IT, _FR, _ES, _DE):
        for value, word in enumerate(words, start=1):
            out.setdefault(word, value)
    out.update({"a": 1, "an": 1, "un": 1, "una": 1, "une": 1, "ein": 1, "eine": 1, "einen": 1, "einem": 1,
                "trenta": 30, "thirty": 30, "trente": 30, "treinta": 30, "dreissig": 30, "ventitre": 23,
                "dix-sept": 17, "dix-huit": 18, "dix-neuf": 19})
    for unit, value in zip(_EN[:9], range(1, 10)):                 # twenty-one .. twenty-nine
        out[f"twenty-{unit}"] = 20 + value
    for unit, value in zip(("uno", "due", "tre", "quattro", "cinque", "sei", "sette", "otto", "nove"), range(1, 10)):
        word = "vent" + unit if unit[0] in "uo" else "venti" + unit      # ventuno, ventotto, ventidue
        out[word] = 20 + value
    for unit, value in zip(_FR[1:9], range(2, 10)):                # vingt-deux .. vingt-neuf (vingt et un: PHRASES)
        out[f"vingt-{unit}"] = 20 + value
    for unit, value in zip(("uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve"), range(1, 10)):
        out["veinti" + unit] = 20 + value
    out.update({"veintiun": 21, "veintiuna": 21})
    for unit, value in zip(("ein", "zwei", "drei", "vier", "funf", "sechs", "sieben", "acht", "neun"), range(1, 10)):
        out[f"{unit}undzwanzig"] = 20 + value
    return out


NUMBERS: dict[str, int] = _numbers()

# several words that say a number; the longest phrase at a place wins. "ein paar" (German "a few") is not here
PHRASES: dict[str, int] = {
    "a pair of": 2, "a couple of": 2, "pair of": 2, "couple of": 2, "a dozen": 12, "dozen": 12, "half a dozen": 6,
    "una coppia di": 2, "coppia di": 2, "un paio di": 2, "paio di": 2, "una dozzina di": 12, "dozzina di": 12,
    "mezza dozzina di": 6, "una decina di": 10, "una ventina di": 20, "una quindicina di": 15,
    "une paire de": 2, "une paire d": 2, "un couple de": 2, "une douzaine de": 12, "une douzaine d": 12,
    "une demi-douzaine de": 6, "une dizaine de": 10, "une vingtaine de": 20, "une quinzaine de": 15,
    "vingt et un": 21, "vingt et une": 21,
    "un par de": 2, "una pareja de": 2, "una docena de": 12, "media docena de": 6, "una decena de": 10,
    "una veintena de": 20, "ein paar": 0, "ein dutzend": 12, "dutzend": 12, "ein parchen": 2, "ein halbes dutzend": 6,
    "twenty one": 21, "twenty two": 22, "twenty three": 23, "twenty four": 24, "twenty five": 25, "twenty six": 26,
    "twenty seven": 27, "twenty eight": 28, "twenty nine": 29,
}
# between a number and its thing ("a dozen OF red apples", "tre DEI pesci", "the three")
_BETWEEN = frozenset("of the il lo la i gli le l di dei degli delle de des du d los las el der die das den dem"
                     .split())


@lru_cache(maxsize=1)
def _words_of_numbers() -> frozenset[str]:
    words = set(NUMBERS)
    for phrase in PHRASES:
        words.update(phrase.split())
    return frozenset(words - {"a", "an", "of", "de", "d", "di", "the"})


def is_number_word(word: str) -> bool:
    """A word of a number ("tre", "dozzina", "12"): it asks for a count, never for a detail."""
    return word.isdigit() or word in _words_of_numbers()


def number_at(words: list[str], at: int) -> tuple[int, int] | None:
    """(value, number of words) of the number phrase starting at words[at]; None when there is none (or 0)."""
    for length in (5, 4, 3, 2):
        phrase = " ".join(words[at:at + length])
        if len(words) - at >= length and phrase in PHRASES:
            value = PHRASES[phrase]
            return (value, length) if value else None
    word = words[at] if at < len(words) else ""
    if re.fullmatch(r"\d{1,3}", word):                 # digits: any, the spec's maximum caps them (tidy.py)
        value = int(word)
        return (value, 1) if value >= 1 else None
    if word in NUMBERS:
        return NUMBERS[word], 1
    return None


def counted(words: list[str], start: int, filler=lambda word: False) -> tuple[int, list[int]] | None:
    """
    The number a name says before its thing, which starts at words[start]: (value, the positions of the number's
    words); None when none. Only articles, "of", and the words `filler` accepts (colours, sizes, materials) may stand
    between the number and the thing: "tre piccoli pesci rossi" is 3, "un pesce con tre code" is not a count.
    """
    best = None
    at = 0
    while at < start:
        found = number_at(words, at)
        if found is None:
            at += 1
            continue
        value, length = found
        end = at + length
        if end <= start and all(w in _BETWEEN or filler(w) or is_number_word(w) for w in words[end:start]):
            best = (value, list(range(at, end)))
        at = end
    if best is None:
        return None
    value, used = best
    joined = used[-1] + 1                              # "una coppia DI pesci": the "of" after the number goes with it
    while joined < start and words[joined] in _BETWEEN:
        used.append(joined)
        joined += 1
    return value, used
