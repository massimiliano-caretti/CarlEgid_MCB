"""
A greeting of the wrong part of the day (live 2026-11-03 23:00 and 23:07, lfm2.5:8b: "Buongiorno <his name>" twice
at night). The local hour decides, no model: "buongiorno" / "good morning" from 18:00 to 04:59 becomes "buonasera" /
"good evening"; "buonasera" / "good evening" from 05:00 to 12:59 becomes "buongiorno" / "good morning", from 13:00
to 15:59 "buon pomeriggio" / "good afternoon" (their talk of 23 November opened with "Buonasera" at 15:42).
"Buonanotte" is a goodbye at any hour, never changed. Code spans and quotes are left alone.

Two greetings of different parts of the day joined in one ("Buongiorno e buon pomeriggio a te", their talk of 15
November at 13:07) become ONE, the one of the hour: morning until 12:59, afternoon 13-15, evening from 16 (ending.
greeting_of); a greeting and its own wish ("Buongiorno e buona giornata") stay.
"""

from __future__ import annotations

import re
from datetime import datetime

EVENING_FROM, MORNING_FROM, AFTERNOON_FROM = 18, 5, 13
GREETING = re.compile(r"(?<![\w\"“«])(buongiorno|buon giorno|good morning|buonasera|buona sera|good evening)\b",
                      re.IGNORECASE)
SHOWN = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)
NIGHT = {"buongiorno": "buonasera", "buon giorno": "buonasera", "good morning": "good evening"}
MORNING = {"buonasera": "buongiorno", "buona sera": "buongiorno", "good evening": "good morning"}


PARTS = {"buongiorno": "morning", "buon giorno": "morning", "good morning": "morning", "buon pomeriggio": "afternoon",
         "good afternoon": "afternoon", "buonasera": "evening", "buona sera": "evening", "good evening": "evening"}
_PART = r"(buongiorno|buon\s+giorno|good\s+morning|buon\s+pomeriggio|good\s+afternoon|buonasera|buona\s+sera|good\s+evening)"
DOUBLE = re.compile(rf"(?<![\w\"“«]){_PART}(\s*,\s*|\s+(?:e|ed|and)\s+){_PART}\b", re.IGNORECASE)


def _evening_from() -> int:
    """The hour "buonasera" begins (day_words.EVENING_GREETING_FROM, read at the call: day_words is large)."""
    from engine.assistant.style.day_words import EVENING_GREETING_FROM

    return EVENING_GREETING_FROM


def _part_of(hour: int) -> str:
    return "morning" if MORNING_FROM <= hour < AFTERNOON_FROM else "afternoon" \
        if AFTERNOON_FROM <= hour < _evening_from() else "evening"


def _one(match: re.Match, hour: int) -> str:
    """Two greetings of different parts of the day: the one of the hour, cased as the first."""
    first, second = match.group(1), match.group(3)
    parts = [PARTS.get(" ".join(word.lower().split()), "") for word in (first, second)]
    if parts[0] == parts[1]:
        return match.group(0)
    now = _part_of(hour)
    english = first.lower().startswith("good")
    kept = first if parts[0] == now else second if parts[1] == now else next(
        word for word, part in PARTS.items() if part == now and word.startswith("good") == english)
    return kept[:1].upper() + kept[1:] if first[:1].isupper() else kept[:1].lower() + kept[1:]


def _right(word: str, hour: int) -> str:
    key = word.lower()
    if (hour >= EVENING_FROM or hour < MORNING_FROM) and key in NIGHT:
        right = NIGHT[key]
    elif MORNING_FROM <= hour < AFTERNOON_FROM and key in MORNING:
        right = MORNING[key]
    elif AFTERNOON_FROM <= hour < _evening_from() and key in MORNING:
        right = "good afternoon" if key.startswith("good") else "buon pomeriggio"     # "Buonasera" at 15:42
    else:
        return word
    return right[0].upper() + right[1:] if word[0].isupper() else right


def _fixed(piece: str, hour: int) -> str:
    piece = DOUBLE.sub(lambda m: _one(m, hour), piece)
    return GREETING.sub(lambda m: _right(m.group(1), hour), piece)


def fix(text: str, now: datetime | None = None) -> str:
    """The text with one greeting where two of different parts of the day were joined, and each greeting of the wrong
    part of the day put right (quotes and code left alone)."""
    if not text or not (GREETING.search(text) or DOUBLE.search(text)):
        return text
    hour = (now or datetime.now()).hour
    parts, last = [], 0
    for shown in SHOWN.finditer(text):
        parts.append(_fixed(text[last:shown.start()], hour))
        parts.append(shown.group(0))
        last = shown.end()
    parts.append(_fixed(text[last:], hour))
    return "".join(parts)


__all__ = ["fix"]
