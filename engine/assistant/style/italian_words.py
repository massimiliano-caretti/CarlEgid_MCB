"""
Is this an Italian word? The machine's Hunspell dictionary, read with a few lines of Python (no binding, no download).

known(word) -> True / False, None when no dictionary is on this machine (the caller then does nothing). The words of
.dic with their one-letter flags and the SFX / PFX rules of .aff are read once, at the first question; a word is
known when it is in .dic, or when taking off a suffix (and a prefix) gives back a word whose flags allow that rule:
Hunspell's own check without its compounding, which the Italian dictionary does not use. A word list (DICT_FILES,
one inflected word per line) adds what it holds. The files are read where the system keeps them, never copied here.
Elided articles ("dell'umidità") and clitic pronouns are the dictionary's own affair (flags of "ascoltare": "ascoltarti").

The conjugation tables (the owner's chat of 22 November 2026, 20:30: "Volei generare un video" went through the
non-word check): it_IT gives every verb in -ere its flag B, the regular passato remoto ("credei", "temette"), the
strong verbs too, so "volei", "sapé", "prendette", "scrivettero" were words. A form of that tense of a verb whose
infinitive ends like a strong one (STRONG: "volere" -> "volli", "prendere" -> "presi", "-ngere" -> "piansi") is no
word, unless the word list holds it ("bei", "corretti", "vedette": other words that look the same).
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

DICTIONARIES = ("/usr/share/hunspell/it_IT", "/usr/share/myspell/it_IT", "/var/snap/thunderbird/common/snap-hunspell/it_IT")
DICT_FILES = ("/usr/share/dict/italian",)
ENGLISH_FILES = ("/usr/share/dict/american-english",)
AFFIX = re.compile(r"^(SFX|PFX)\s+(\S)\s+(\S+)\s+(\S+?)(?:/\S+)?\s+(\S+)")
# infinitive endings of the -ere verbs with a strong passato remoto (their compounds too: "riprendere", "permettere")
STRONG = ("volere", "sapere", "avere", "tenere", "manere", "vedere", "cadere", "valere", "parere", "piacere", "tacere",
          "giacere", "nascere", "noscere", "crescere", "mettere", "rendere", "scendere", "cendere", "fendere", "pendere",
          "tendere", "chiudere", "cludere", "cidere", "ridere", "videre", "spondere", "scondere", "correre", "scrivere",
          "vivere", "muovere", "rompere", "gliere", "volgere", "porgere", "sorgere", "spargere", "mergere", "vincere",
          "torcere", "cuocere", "nuocere", "ngere", "eggere", "struggere", "friggere", "sumere", "primere", "chiedere",
          "bere")
REGULAR_REMOTE = ("ettero", "erono", "ette", "etti", "ei", "é")       # longest first


def _condition(kind: str, text: str) -> re.Pattern:
    if text == ".":
        return re.compile("")
    return re.compile(text + "$" if kind == "SFX" else "^" + text)


class Dictionary:
    """One .dic / .aff pair: words with their flags, rules by the text they add."""

    def __init__(self, base: str) -> None:
        self.words: dict[str, str] = {}
        self.rules: dict[str, dict[str, list]] = {"SFX": defaultdict(list), "PFX": defaultdict(list)}
        for line in Path(base + ".dic").read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
            word, _, flags = line.split("\t")[0].strip().partition("/")
            if word:
                key = word.lower()
                self.words[key] = self.words.get(key, "") + flags
        for line in Path(base + ".aff").read_text(encoding="utf-8", errors="replace").splitlines():
            found = AFFIX.match(line)
            if found:
                kind, flag, strip, add, condition = found.groups()
                self.rules[kind]["" if add == "0" else add.lower()].append(
                    (flag, "" if strip == "0" else strip.lower(), _condition(kind, condition.lower())))

    def _suffixed(self, word: str, needs: str = "") -> bool:
        for size in range(len(word)):                  # the whole word is never a suffix
            for flag, strip, condition in self.rules["SFX"].get(word[size:], ()) if size else ():
                base = word[:size] + strip
                flags = self.words.get(base)
                if flags is not None and flag in flags and condition.search(base) and (not needs or needs in flags):
                    return True
        for flag, strip, condition in self.rules["SFX"].get("", ()):
            base = word + strip
            flags = self.words.get(base)
            if flags is not None and flag in flags and condition.search(base) and (not needs or needs in flags):
                return True
        return False

    def strong_regular(self, word: str) -> bool:
        """A regular passato remoto of a strong verb ("volei", "prendette"): flag B made it, Italian never says it."""
        for end in REGULAR_REMOTE:
            if word.endswith(end) and len(word) > len(end) + 1:
                base = word[:-len(end)] + "ere"
                return base.endswith(STRONG) and base in self.words and word not in self.words
        return False

    def known(self, word: str) -> bool:
        if word in self.words or self._suffixed(word):
            return not self.strong_regular(word)
        for size in range(1, len(word)):
            for flag, strip, condition in self.rules["PFX"].get(word[:size], ()):
                base = strip + word[size:]
                if condition.search(base) and (flag in self.words.get(base, "") or self._suffixed(base, flag)):
                    return True
        return False


def _lines(paths: tuple[str, ...]) -> set[str]:
    found: set[str] = set()
    for path in paths:
        try:
            for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
                word = line.strip().lower()
                found.add(word.rsplit("'", 1)[-1])
        except OSError:
            continue
    return found


@lru_cache(maxsize=1)
def _load() -> tuple[Dictionary | None, frozenset[str], frozenset[str]]:
    for base in DICTIONARIES:
        if Path(base + ".dic").is_file() and Path(base + ".aff").is_file():
            try:
                return Dictionary(base), frozenset(_lines(DICT_FILES)), frozenset(_lines(ENGLISH_FILES))
            except (OSError, UnicodeError, re.error) as exc:
                logger.info("Italian dictionary %s not read: %s", base, exc)
    return None, frozenset(), frozenset()


def available() -> bool:
    return _load()[0] is not None


def known(word: str) -> bool | None:
    """Whether a lower-case word is Italian (or plain English, a right answer's term); None without a dictionary."""
    dictionary, extra, english = _load()
    if dictionary is None:
        return None
    word = str(word or "").lower()
    return word in extra or word in english or dictionary.known(word)


def english_only(word: str) -> bool:
    """A lower-case word of the English list that Italian does not have ("recently", "finally"); False without a
    dictionary."""
    dictionary, extra, english = _load()
    word = str(word or "").lower()
    return dictionary is not None and word in english and word not in extra and not dictionary.known(word)


__all__ = ["DICTIONARIES", "Dictionary", "available", "english_only", "known"]
