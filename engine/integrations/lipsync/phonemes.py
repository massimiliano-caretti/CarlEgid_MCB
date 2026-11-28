"""
Phonemes as mouth shapes: every IPA symbol (espeak-ng's, Kokoro's) as its viseme target on the five channels of the
mouth, and the phoneme sequence of a text (espeak-ng through Piper's own bridge, when Piper is installed).

  THE CHANNELS (CHANNELS): open (the jaw drops), wide (the corners spread), round (the lips pucker and come forward),
  closed (the lips pressed together: m, b, p) and teeth (the lower lip against the upper teeth: f, v). The shape set
  follows the classic animators' mouth charts (Preston Blair's, Disney's: a few shapes cover speech; Rhubarb Lip Sync
  uses nine: closed MBP, slightly open, open, wide, round, puckered, F/V, L, rest) rewritten as continuous channels, so
  the shapes blend instead of snapping; values are OURS, after the articulatory descriptions of Italian (Canepari,
  "Manuale di pronuncia italiana", 1992: open-mid / close-mid vowels, rounded back vowels, protruded postalveolars)
  and the viseme classes of audiovisual speech research (Fisher 1968; Jeffers & Barley 1971: /p b m/, /f v/, rounded
  /w/, /ʃ ʒ tʃ dʒ/ are the visually distinct consonant groups).
  DOMINANCE (Cohen & Massaro 1993, the coarticulation model): how strongly a segment imposes its shape on its
  neighbours, per channel: a bilabial's closure and a labiodental's lip must be reached (high), a dental's jaw is
  given by its vowels (low); rounding spreads early to the consonants before a rounded vowel (Benguerel & Cowan 1974).

  targets(symbol)      (shape, dominance) of one symbol, None for stress marks and unknown symbols
  segments(phonemes, durations)   [(start_s, end_s, symbol)] from a phoneme string and its durations (Kokoro)
  phonemize(text, language)       the IPA symbols of `text` (espeak-ng via Piper), None when unavailable
"""

from __future__ import annotations

import logging
from functools import lru_cache

logger = logging.getLogger(__name__)

CHANNELS = ("open", "wide", "round", "closed", "teeth")
REST = (0.0, 0.0, 0.0, 0.0, 0.0)


def _s(open_: float = 0.0, wide: float = 0.0, round_: float = 0.0, closed: float = 0.0, teeth: float = 0.0):
    return (open_, wide, round_, closed, teeth)


# Dominance per channel (open, wide, round, closed, teeth): vowels own the jaw and the lips' spread / rounding, the
# labials own closure and the lip-to-teeth contact, the lingual consonants leave the lips to their vowels.
VOWEL = (1.0, 0.8, 0.8, 0.5, 0.4)
LABIAL = (1.0, 0.3, 0.3, 1.0, 1.0)
LINGUAL = (0.35, 0.25, 0.25, 0.2, 0.2)
ROUNDED = (0.6, 0.4, 1.0, 0.3, 0.3)
PAUSE = (0.5, 0.5, 0.5, 0.5, 0.5)

SHAPES: dict[str, tuple[tuple[float, ...], tuple[float, ...]]] = {
    # vowels: the jaw from the vowel's height, spread for the front ones, rounded for the back ones
    "a": (_s(0.85, 0.25), VOWEL), "ɑ": (_s(0.85, 0.05, 0.1), VOWEL), "æ": (_s(0.75, 0.45), VOWEL),
    "ɐ": (_s(0.6, 0.15), VOWEL), "ʌ": (_s(0.55, 0.1), VOWEL), "ə": (_s(0.35, 0.1), VOWEL),
    "ɛ": (_s(0.62, 0.5), VOWEL), "e": (_s(0.45, 0.55), VOWEL), "ɜ": (_s(0.42, 0.2), VOWEL),
    "i": (_s(0.3, 0.8), VOWEL), "ɪ": (_s(0.28, 0.6), VOWEL), "ɨ": (_s(0.22, 0.3), VOWEL),
    "ɔ": (_s(0.6, 0.0, 0.55), VOWEL), "o": (_s(0.42, 0.0, 0.75), VOWEL), "ɒ": (_s(0.7, 0.0, 0.4), VOWEL),
    "u": (_s(0.2, 0.0, 1.0), VOWEL), "ʊ": (_s(0.22, 0.0, 0.85), VOWEL), "ɯ": (_s(0.2, 0.3), VOWEL),
    "y": (_s(0.2, 0.0, 0.9), VOWEL), "ø": (_s(0.4, 0.0, 0.7), VOWEL), "œ": (_s(0.55, 0.0, 0.5), VOWEL),
    "ᵻ": (_s(0.22, 0.4), VOWEL), "ɚ": (_s(0.35, 0.0, 0.3), VOWEL), "ᵊ": (_s(0.3, 0.1), VOWEL),
    # bilabials: the lips pressed, the jaw nearly shut; labiodentals: the lower lip on the upper teeth
    "m": (_s(closed=1.0), LABIAL), "b": (_s(closed=1.0), LABIAL), "p": (_s(closed=1.0), LABIAL),
    "f": (_s(0.12, teeth=1.0), LABIAL), "v": (_s(0.12, teeth=1.0), LABIAL), "ɱ": (_s(0.1, teeth=0.8), LABIAL),
    # rounded glide, protruded postalveolars (Italian /ʃ/ and /tʃ/ are spoken with rounded, forward lips)
    "w": (_s(0.15, 0.0, 0.9), ROUNDED), "ʍ": (_s(0.15, 0.0, 0.9), ROUNDED),
    "ʃ": (_s(0.18, 0.0, 0.55), ROUNDED), "ʒ": (_s(0.18, 0.0, 0.55), ROUNDED),
    "ʧ": (_s(0.18, 0.0, 0.5), ROUNDED), "ʤ": (_s(0.18, 0.0, 0.5), ROUNDED),
    # lingual consonants: a little jaw, the lips left to the vowels around them
    "j": (_s(0.2, 0.5), LINGUAL), "s": (_s(0.14, 0.35), LINGUAL), "z": (_s(0.14, 0.35), LINGUAL),
    "S": (_s(0.14, 0.35), LINGUAL), "ʦ": (_s(0.15, 0.3), LINGUAL), "ʣ": (_s(0.15, 0.3), LINGUAL),
    "t": (_s(0.25, 0.15), LINGUAL), "d": (_s(0.25, 0.15), LINGUAL), "n": (_s(0.22, 0.15), LINGUAL),
    "l": (_s(0.3, 0.15), LINGUAL), "ɾ": (_s(0.3, 0.1), LINGUAL), "r": (_s(0.3, 0.1), LINGUAL),
    "ɹ": (_s(0.25, 0.0, 0.3), LINGUAL), "ɲ": (_s(0.22, 0.25), LINGUAL), "ʎ": (_s(0.24, 0.25), LINGUAL),
    "k": (_s(0.32), LINGUAL), "g": (_s(0.32), LINGUAL), "ɡ": (_s(0.32), LINGUAL), "ŋ": (_s(0.3), LINGUAL),
    "θ": (_s(0.2, 0.15), LINGUAL), "ð": (_s(0.2, 0.15), LINGUAL), "h": (_s(0.4), (0.1, 0.1, 0.1, 0.1, 0.1)),
    "x": (_s(0.3), LINGUAL), "ç": (_s(0.25, 0.3), LINGUAL), "ʔ": (_s(0.2), LINGUAL), "ɣ": (_s(0.3), LINGUAL),
    "ʁ": (_s(0.3), LINGUAL), "ɫ": (_s(0.3, 0.1), LINGUAL), "ʝ": (_s(0.2, 0.4), LINGUAL),
}
# Kokoro's one-letter diphthongs and affricates (misaki's espeak mapping): the symbols they stand for
COMPOUNDS = {"I": "ai", "W": "au", "A": "ei", "O": "ou", "Q": "əu", "Y": "ɔi"}
PAUSES = set(" ,.;:!?…—–-()\"«»“”'\n")
SKIPPED = set("ˈˌʲ^") | {"\u0303", "\u0329", "\u032a"}   # stress, palatalisation, tie; nasal, syllabic, dental marks
LONG = "ː"
BILABIALS = frozenset("mbp")
LABIODENTALS = frozenset("fvɱ")


def targets(symbol: str) -> tuple[tuple[float, ...], tuple[float, ...]] | None:
    if symbol in PAUSES:
        return REST, PAUSE
    return SHAPES.get(symbol)


def expand(phonemes: str) -> list[tuple[str, float]]:
    """(symbol, share) per symbol: a long mark lengthens the one before it (share 1.6), a compound splits in two
    halves, skipped marks vanish; the space between words is no pause (connected speech), a punctuation mark is one."""
    out: list[list] = []
    for char in phonemes:
        if char in SKIPPED:
            continue
        if char == LONG:
            if out:
                out[-1][1] *= 1.6
            continue
        if char in COMPOUNDS:
            out.extend([[part, 0.5] for part in COMPOUNDS[char]])
            continue
        if char in PAUSES:
            if char.isspace() or (out and out[-1][0] == " "):   # words run together; punctuation may pause
                continue
            out.append([" ", 1.0])
            continue
        if char in SHAPES:
            out.append([char, 1.0])
    return [(symbol, share) for symbol, share in out]


def segments(phonemes: str, durations: list[float], start: float = 0.0) -> list[tuple[float, float, str]]:
    """Segments from one symbol per duration (seconds, the same order; a compound shares its duration in halves).
    Marks that carry a duration of their own (stress, length) give it to the symbol before them."""
    out: list[tuple[float, float, str]] = []
    at = start
    for char, seconds in zip(phonemes, durations, strict=False):
        seconds = max(0.0, float(seconds))
        if char in COMPOUNDS:
            first, second = COMPOUNDS[char]
            out.append((at, at + seconds / 2, first))
            out.append((at + seconds / 2, at + seconds, second))
        elif char in SHAPES or char in PAUSES:
            out.append((at, at + seconds, " " if char in PAUSES else char))
        elif out and seconds:                                  # a mark's own time goes to the symbol before it
            s, _, symbol = out[-1]
            out[-1] = (s, at + seconds, symbol)
        at += seconds
    return out


ESPEAK_VOICES = {"en": "en-us", "pt": "pt-br", "zh": "cmn"}


@lru_cache(maxsize=1)
def _espeak():
    try:
        from piper.phonemize_espeak import EspeakPhonemizer
    except Exception:                                         # Piper (its espeak-ng bridge) not installed
        return None
    try:
        return EspeakPhonemizer()
    except Exception as exc:                                  # its data missing: no phonemes, the audio alone
        logger.info("espeak-ng phonemizer unavailable: %s", exc)
        return None


def phonemize(text: str, language: str | None) -> str | None:
    """The IPA of `text` in `language` ("it", "it-IT", "en"...), sentence after sentence, or None."""
    engine = _espeak()
    code = (language or "").strip().lower().replace("_", "-")
    if engine is None or not code or not text.strip():
        return None
    voice = ESPEAK_VOICES.get(code[:2], code[:2])
    try:
        sentences = engine.phonemize(voice, text)
    except Exception as exc:                                  # an unknown language: the audio alone
        logger.debug("espeak-ng cannot phonemize %r: %s", voice, exc)
        return None
    return " ".join("".join(sentence) for sentence in sentences) or None


__all__ = ["BILABIALS", "CHANNELS", "LABIODENTALS", "REST", "expand", "phonemize", "segments", "targets"]
