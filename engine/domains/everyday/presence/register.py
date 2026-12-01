"""
The register of a message (TODO_PERSONALITY R15.2, register accommodation): deterministic style metrics of the
person's OWN words -- length, the formal or familiar address (Lei / tu, vous / tu, Sie / du, usted / tú, вы / ты,
您 / 你, です・ます / plain), emoji, exclamation marks, a casual way of writing (no capital at the start, no final
stop) and the language. Presence owns the reading of the user's words; the self (engine/assistant/personality/
accommodation.py) keeps each person's baseline of these numbers and asks for a PARTIAL convergence. Pure: no I/O
beyond the catalogs, no model; nothing of the text is kept, only these features.

SCIENCE: Communication Accommodation Theory (Giles, Coupland & Coupland 1991): people converge towards the style of
the person they talk to, and a moderate convergence is liked while over-accommodation reads as patronising;
Linguistic Style Matching (Ireland & Pennebaker 2010): the match is in function words and style, not in content.
WHAT IS OURS: the cue lists of the address (marked English lists, each catalog's own forms, presence/cue_words.py),
the script-first language guess (Cyrillic -> ru, or uk by its own letters and words, Greek -> el, kana -> ja,
Hangul -> ko, Han -> zh, else the most common-word hits among the Latin languages), the thresholds of the self's line.
"""

from __future__ import annotations

import re

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words

# The polite address and the familiar one (English has no T-V distinction: its courtesy formulae and its texting
# words); each catalog lists its own forms
FORMAL_ADDRESS = mark("would you kindly|could you kindly|i would be grateful|i'd be grateful|dear sir|dear madam|"
                      "kind regards|best regards|yours sincerely|yours faithfully")
FAMILIAR_ADDRESS = mark("hey|hiya|gonna|wanna|gotta|btw|thx")
# The commonest words of each language (the language of a message by its hits)
COMMON_WORDS = mark("the|and|is|you|what|how|it|to|of|can|do|my|this|that|with|for")
LATIN = ("en", "it", "fr", "es", "de", "pt")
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
    lists = cue_words.by_language(COMMON_WORDS)
    scores = {code: sum(token in set(lists.get(code, ())) for token in tokens) for code in LATIN}
    for key in (FORMAL_ADDRESS, FAMILIAR_ADDRESS):        # a language's own address forms count too
        for code, phrases in cue_words.by_language(key).items():
            if code in scores:
                scores[code] += sum(bool(re.search(cue_words.alternative(phrase), text, re.IGNORECASE))
                                    for phrase in phrases)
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
