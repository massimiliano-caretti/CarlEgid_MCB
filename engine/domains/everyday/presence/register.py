"""
The register of a message (R15.2, register accommodation): deterministic style metrics of the
person's OWN words -- length, the formal or familiar address (Lei / tu, vous / tu, Sie / du, usted / tú, вы / ты,
您 / 你, です・ます / plain), emoji, exclamation marks, a casual way of writing (no capital at the start, no final
stop) and the language. Presence owns the reading of the user's words; a caller may keep each person's baseline of these
numbers and ask for a PARTIAL convergence. Pure: no I/O beyond the catalogs, no model; nothing of the text is kept, only
these features.

SCIENCE: Communication Accommodation Theory (Giles, Coupland & Coupland 1991): people converge towards the style of
the person they talk to, and a moderate convergence is liked while over-accommodation reads as patronising;
Linguistic Style Matching (Ireland & Pennebaker 2010): the match is in function words and style, not in content.
WHAT IS OURS: the cue lists of the address (marked English lists, each catalog's own forms, presence/cue_words.py),
the script-first language guess (Cyrillic -> ru, or uk by its own letters and words, Greek -> el, kana -> ja,
Hangul -> ko, Han -> zh, else the most common-word hits among the Latin languages), the thresholds.
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words

# The polite address and the familiar one (English has no T-V distinction: its courtesy formulae and its texting
# words); each catalog lists its own forms
FORMAL_ADDRESS = mark("would you kindly|could you kindly|i would be grateful|i'd be grateful|dear sir|dear madam|"
                      "kind regards|best regards|yours sincerely|yours faithfully")
FAMILIAR_ADDRESS = mark("hey|hiya|gonna|wanna|gotta|btw|thx")
# The commonest words of each language (the language of a message by its hits)
COMMON_WORDS = mark("the|and|is|you|what|how|it|to|of|can|do|my|this|that|with|for")
# LANG-1: pl, sv, ro, cs, hu and nl once their catalogs' lists were checked against the others (a word shared with
# another language left out: pl / cs "jak", sv "kan" nl and "som" pt, ro "este" es / pt and "meu" pt, nl "de" es / fr /
# pt, "en" fr, "is" en, "je" fr, "van" hu, "met" en and "hallo" de)
LATIN = ("en", "it", "fr", "es", "de", "pt", "pl", "sv", "ro", "cs", "hu", "nl")
WORD = re.compile(r"\w+(?:['’]\w+)?")
CJK_CHAR = re.compile(r"[⺀-鿿]")
KANA = re.compile(r"[぀-ヿ]")
CYRILLIC = re.compile(r"[Ѐ-ӿ]")
# Ukrainian, told from Russian by its own letters (і ї є ґ) or its commonest words without them
UKRAINIAN_LETTERS = re.compile(r"[іїєґІЇЄҐ]")
UKRAINIAN_WORDS = frozenset("що це або дякую чи щоб".split())
# Greek: letters in words of 3+ Greek letters (a lone σ, μ, ΔT of a formula is no Greek message)
GREEK_WORD = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]{3,}")
GREEK_MIN_LETTERS = 4
HANGUL = re.compile(r"[가-힯ᄀ-ᇿ]")
EMOJI = re.compile(r"[\U0001F300-\U0001FAFF☀-➿]")
CJK_CHARS_PER_WORD = 2                  # a rough word count for scripts without spaces


@lru_cache(maxsize=4)
def _latin_cues(latin: tuple[str, ...]) -> tuple[dict[str, frozenset[str]], dict[str, tuple[re.Pattern, ...]]]:
    """Per Latin language: its common words and its compiled address forms (read once from the catalogs)."""
    lists = cue_words.by_language(COMMON_WORDS)
    address = {code: [] for code in latin}
    for key in (FORMAL_ADDRESS, FAMILIAR_ADDRESS):
        for code, phrases in cue_words.by_language(key).items():
            if code in address:
                address[code] += [re.compile(cue_words.alternative(phrase), re.IGNORECASE) for phrase in phrases]
    return ({code: frozenset(lists.get(code, ())) for code in latin},
            {code: tuple(found) for code, found in address.items()})


def language_of(text: str) -> str:
    """The language of a message ("" when unsure): the script first, then the common words of the Latin languages."""
    text = str(text or "")
    if KANA.search(text):
        return "ja"
    if HANGUL.search(text):
        return "ko"
    if CJK_CHAR.search(text):
        return "zh"
    if len(CYRILLIC.findall(text)) >= 2:
        if UKRAINIAN_LETTERS.search(text) or UKRAINIAN_WORDS.intersection(WORD.findall(text.lower())):
            return "uk"
        return "ru"
    if sum(map(len, GREEK_WORD.findall(text))) >= GREEK_MIN_LETTERS:
        return "el"
    tokens = [token.lower().replace("’", "'") for token in WORD.findall(text)]
    common, address = _latin_cues(LATIN)
    scores = {code: sum(token in common[code] for token in tokens)    # a language's own address forms count too
              + sum(bool(found.search(text)) for found in address[code]) for code in LATIN}
    best = max(LATIN, key=lambda code: scores[code])
    ties = [code for code in LATIN if scores[code] == scores[best]]
    return best if scores[best] and len(ties) == 1 else ""


def words_of(text: str) -> int:
    """The number of words (Chinese / Japanese: a character pair counts as one)."""
    text = str(text or "")
    cjk = len(CJK_CHAR.findall(text)) + len(KANA.findall(text))
    return len(WORD.findall(CJK_CHAR.sub(" ", KANA.sub(" ", text)))) + (cjk + 1) // CJK_CHARS_PER_WORD


def address_of(text: str) -> int:
    """+1 a formal address, -1 a familiar one, 0 neither (or as many of each)."""
    formal, familiar = len(cue_words.found(FORMAL_ADDRESS, text)), len(cue_words.found(FAMILIAR_ADDRESS, text))
    return (formal > familiar) - (familiar > formal)


def style_of(text: str) -> dict:
    """The register of a message: {words, address, emoji, exclaim, casual, lang} (numbers and a code, never words)."""
    text = str(text or "").strip()
    letters = [char for char in text if char.isalpha()]
    casual = bool(letters) and letters[0].islower() and not re.search(r"[.!?…。！？]\s*$", text)
    return {"words": words_of(text), "address": address_of(text), "emoji": bool(EMOJI.search(text)),
            "exclaim": "!" in text or "！" in text, "casual": casual, "lang": language_of(text)}


__all__ = ["style_of", "language_of", "words_of", "address_of", "FORMAL_ADDRESS", "FAMILIAR_ADDRESS",
           "COMMON_WORDS"]
