"""
Readability indexes, computed exactly from counted units (engine/domains/arts/writing/text.py): never estimated by a model.

GULPEASE (Italian; Lucisano & Piemontese, GULP, Università di Roma "La Sapienza", 1988):
    G = 89 + (300 * sentences - 10 * letters) / words
  letters = alphabetic characters only; words = Italian words with the elisions split ("l'amico" = 2 words);
  sentences = see text.sentences(). 0 (hardest) .. 100 (easiest); the published reading bands: a text is EASY for a
  reader with elementary schooling above 80, middle school above 60, high school above 40 (below these it is "hard"
  for that reader; under 40 it is hard even for a high-school reader).

FLESCH READING EASE (English; Rudolf Flesch, 1948):
    FRE = 206.835 - 1.015 * (words / sentences) - 84.6 * (syllables / words)
FLESCH-KINCAID GRADE LEVEL (Kincaid et al., 1975):
    FKGL = 0.39 * (words / sentences) + 11.8 * (syllables / words) - 15.59
  syllables: Pyphen's hyphenation dictionary for English when the module is installed in the engine (textstat's
  method), otherwise the vowel-group rule below — the result always names the counter it used, because the two can
  differ by a few points:
    a group of consecutive vowels (a e i o u y) is one syllable; a final silent "e" is not counted ("make" = 1) unless
    the word ends in "le", "ee" or "ye" ("table" = 2); a final "-ed" after a consonant other than t / d adds nothing
    ("jumped" = 1, "wanted" = 2); a final "-es" after a consonant other than s x z h adds nothing, except "-ces" and
    "-ges" ("makes" = 1, "boxes" = 2, "pieces" = 2); every word has at least one syllable.
  Bands (Flesch): 90-100 very easy, 80-90 easy, 70-80 fairly easy, 60-70 plain English, 50-60 fairly difficult,
  30-50 difficult, 0-30 very difficult.

LIX (any language written with the Latin alphabet; Björnsson, 1968):
    LIX = words / sentences + 100 * long_words / words      (long word: more than 6 letters)
  given for every language, and the only index for a language other than Italian / English.
"""

from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass, field

from engine.domains.arts.writing.text import guess_language, italian_words, letters, sentences, words

VOWEL_GROUP = re.compile(r"[aeiouy]+")
_pyphen = None


@dataclass
class Readability:
    language: str
    sentences: int
    words: int
    letters: int
    indexes: dict[str, float] = field(default_factory=dict)
    bands: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"language": self.language, "sentences": self.sentences, "words": self.words, "letters": self.letters,
                "indexes": self.indexes, "bands": self.bands, "notes": self.notes}


def gulpease(text: str) -> tuple[float, int, int, int]:
    """(index, sentences, words, letters) of an Italian text; ValueError for a text without words."""
    tokens = italian_words(text)
    if not tokens:
        raise ValueError("the text has no words")
    count = max(1, len(sentences(text)))
    total_letters = sum(letters(token) for token in tokens)
    return 89 + (300 * count - 10 * total_letters) / len(tokens), count, len(tokens), total_letters


def gulpease_band(value: float) -> str:
    if value > 80:
        return "easy even for a reader with elementary schooling"
    if value > 60:
        return "easy for a reader with middle-school education, hard with elementary schooling"
    if value > 40:
        return "easy for a high-school reader, hard with middle-school education"
    return "hard even for a high-school reader"


def heuristic_syllables(word: str) -> int:
    """English syllables by the vowel-group rule of the module docstring."""
    word = word.lower().replace("’", "'").split("'")[0]
    if not word:
        return 1
    count = len(VOWEL_GROUP.findall(word))
    if len(word) > 2 and word.endswith("e") and not word.endswith(("le", "ee", "ye")) and count > 1:
        count -= 1                                                    # silent final e
    if len(word) > 3 and word.endswith("ed") and word[-3] not in "td" and word[-3] not in "aeiouy" and count > 1:
        count -= 1                                                    # "jumped"
    if len(word) > 3 and word.endswith("es") and word[-3] not in "aeiouy" and word[-3] not in "sxzh" and count > 1 \
            and not word.endswith(("ces", "ges")):
        count -= 1                                                    # "makes" (but "boxes", "pieces")
    return max(1, count)


def _dictionary():
    global _pyphen
    if _pyphen is None:
        if importlib.util.find_spec("pyphen") is None:
            _pyphen = False
        else:
            import pyphen

            _pyphen = pyphen.Pyphen(lang="en_US")
    return _pyphen or None


def syllable_counter() -> tuple[str, object]:
    dictionary = _dictionary()
    if dictionary is not None:
        return "pyphen (en_US hyphenation dictionary)", lambda word: max(1, len(dictionary.positions(word)) + 1)
    return "vowel-group rule", heuristic_syllables


def flesch(text: str) -> tuple[float, float, int, int, int, str]:
    """(reading ease, Kincaid grade, sentences, words, syllables, syllable counter) of an English text."""
    tokens = words(text)
    if not tokens:
        raise ValueError("the text has no words")
    count = max(1, len(sentences(text)))
    name, counter = syllable_counter()
    syllables = sum(counter(token) for token in tokens)
    per_sentence, per_word = len(tokens) / count, syllables / len(tokens)
    return (206.835 - 1.015 * per_sentence - 84.6 * per_word, 0.39 * per_sentence + 11.8 * per_word - 15.59,
            count, len(tokens), syllables, name)


def flesch_band(value: float) -> str:
    for limit, label in ((90, "very easy"), (80, "easy"), (70, "fairly easy"), (60, "plain English"),
                         (50, "fairly difficult"), (30, "difficult")):
        if value >= limit:
            return label
    return "very difficult"


def lix(text: str) -> float:
    tokens = words(text)
    if not tokens:
        raise ValueError("the text has no words")
    long_words = sum(letters(token) > 6 for token in tokens)
    return len(tokens) / max(1, len(sentences(text))) + 100 * long_words / len(tokens)


def lix_band(value: float) -> str:
    for limit, label in ((60, "very difficult"), (50, "difficult"), (40, "medium"), (30, "easy")):
        if value >= limit:
            return label
    return "very easy"


def analyse(text: str, language: str = "") -> Readability:
    """Every index that applies to the language ('' = guessed: Italian / English / other)."""
    language = (language or guess_language(text) or "").lower()[:2]
    tokens = words(text)
    if not tokens:
        raise ValueError("the text has no words")
    result = Readability(language or "unknown", max(1, len(sentences(text))), len(tokens),
                         sum(letters(token) for token in tokens))
    if language == "it":
        value, count, total, total_letters = gulpease(text)
        result.sentences, result.words, result.letters = count, total, total_letters
        result.indexes["gulpease"] = round(value, 1)
        result.bands["gulpease"] = gulpease_band(value)
    elif language == "en":
        ease, grade, _count, _total, syllables, counter = flesch(text)
        result.indexes["flesch_reading_ease"] = round(ease, 1)
        result.indexes["flesch_kincaid_grade"] = round(grade, 1)
        result.bands["flesch_reading_ease"] = flesch_band(ease)
        result.notes.append(f"syllables: {syllables} (counted with the {counter})")
    else:
        result.notes.append("GULPEASE is defined for Italian and Flesch for English: only LIX applies here "
                            "(give language='it' or 'en' if the guess is wrong)")
    value = lix(text)
    result.indexes["lix"] = round(value, 1)
    result.bands["lix"] = lix_band(value)
    if result.words < 100:
        result.notes.append("fewer than 100 words: the indexes are unstable on such a short text")
    return result
