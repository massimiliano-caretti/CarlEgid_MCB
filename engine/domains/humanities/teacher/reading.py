"""
Reading: text measures, reading-speed tests and what the evidence says about speed reading.

Reference rates (Brysbaert 2019, meta-analysis of 190 studies, silent reading by adults in English): about 238 words
per minute for non-fiction and 260 for fiction; other languages differ (longer words read at fewer words per minute).
Comprehension falls when the rate goes well beyond ~400-500 wpm (Rayner et al. 2016): above that it is skimming. The
effective reading rate = words per minute x share of comprehension questions answered right.
"""

from __future__ import annotations

import re

ADULT_NONFICTION_WPM = 238
ADULT_FICTION_WPM = 260
SKIMMING_ABOVE_WPM = 500
WORD = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*")


def count_words(text: str) -> int:
    return len(WORD.findall(text or ""))


def measure(text: str, language: str = "") -> dict:
    words = count_words(text)
    if not words:
        raise ValueError("the text has no words")
    result = {"words": words, "characters": len(text),
              "minutes_at": {str(rate): round(words / rate, 1) for rate in (150, ADULT_NONFICTION_WPM, 300, 400)}}
    try:
        from engine.domains.arts.writing.readability import analyse

        readability = analyse(text, language)
        result["readability"] = {"language": readability.language, "indexes": readability.indexes,
                                 "bands": readability.bands, "notes": readability.notes}
    except (ImportError, ValueError) as exc:
        result["readability"] = {"error": str(exc)}
    return result


def speed_result(words: int, seconds: float, right: int | None = None, questions: int | None = None,
                 fiction: bool = False) -> dict:
    words, seconds = int(words), float(seconds)
    if words <= 0 or seconds <= 0:
        raise ValueError("words and seconds must be positive")
    wpm = words / (seconds / 60)
    reference = ADULT_FICTION_WPM if fiction else ADULT_NONFICTION_WPM
    result = {"wpm": round(wpm), "reference_wpm": reference, "vs_reference_percent": round(100 * wpm / reference),
              "reference": "Brysbaert 2019, adults, silent reading, English"}
    if questions:
        share = max(0, min(int(right or 0), int(questions))) / int(questions)
        result["comprehension_percent"] = round(100 * share)
        result["effective_wpm"] = round(wpm * share)
        if share < 0.7:
            result["advice"] = "comprehension under 70 %: slow down; speed without understanding is not reading"
    if wpm > SKIMMING_ABOVE_WPM:
        result["note"] = (f"above ~{SKIMMING_ABOVE_WPM} wpm reading becomes skimming (Rayner et al. 2016): check "
                          "comprehension before celebrating")
    return result


def split_for_rsvp(text: str, chunk: int = 1) -> list[str]:
    tokens = (text or "").split()
    chunk = max(1, min(4, int(chunk)))
    return [" ".join(tokens[i:i + chunk]) for i in range(0, len(tokens), chunk)]


def orp_index(word: str) -> int:
    """Optimal recognition point: the letter the eye fixates (about a third into the word)."""
    length = len(word)
    if length <= 1:
        return 0
    if length <= 5:
        return 1
    if length <= 9:
        return 2
    if length <= 13:
        return 3
    return 4
