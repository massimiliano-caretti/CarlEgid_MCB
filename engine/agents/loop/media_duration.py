"""
The length the person asked for a video reaches the tool (live 2026-11-22: "I wanted it to last at least 12 seconds";
generate_video was called with no length, the clip lasted about 2 s, and the answer said so only afterwards).

fill() runs before a generate_video / extend_video call: when the call names no length (duration_seconds,
length_frames) and the person's request of the turn says one ("almeno 12 secondi", "un video di 30 s", "half a
minute"), the call gets duration_seconds by code. The tool then checks it against the model's limit BEFORE generating
(generation.py TOO_LONG). Pure text, no model. Patterns are multilingual user-input data (Italian and English).
"""

from __future__ import annotations

import re
from typing import Any

VIDEO_TOOLS = frozenset({"generate_video", "extend_video"})
LENGTH_ARGUMENTS = ("duration_seconds", "length_frames")
WORDS = {"un": 1, "uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8,
         "nove": 9, "dieci": 10, "undici": 11, "dodici": 12, "quindici": 15, "venti": 20, "trenta": 30,
         "quaranta": 40, "sessanta": 60, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
         "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20,
         "thirty": 30, "forty": 40, "sixty": 60, "mezzo": 0.5, "half a": 0.5}
NUMBER = r"\d+(?:[.,]\d+)?|" + "|".join(sorted((re.escape(word) for word in WORDS), key=len, reverse=True))
DURATION = re.compile(rf"\b({NUMBER})\s*(secondi|secondo|seconds?|secs?|sec|s|minuti|minuto|minutes?|min)\b",
                      re.IGNORECASE)


def asked_seconds(text: str) -> float | None:
    """The longest duration named in the text, in seconds (None = none named)."""
    found = []
    for number, unit in DURATION.findall(str(text or "")):
        key = number.lower()
        value = WORDS.get(key) if key in WORDS else float(number.replace(",", "."))
        found.append(value * (60 if unit.lower().startswith("min") else 1))
    found = [value for value in found if value and value > 0]
    return max(found) if found else None


def fill(loop: Any, call: dict) -> None:
    """duration_seconds from the person's request, on a video call that names no length; never raises."""
    try:
        arguments = call.get("arguments")
        if call.get("name") not in VIDEO_TOOLS or not isinstance(arguments, dict) \
                or any(arguments.get(name) not in (None, "") for name in LENGTH_ARGUMENTS):
            return
        from engine.agents.loop.harness_announced import request_of

        seconds = asked_seconds(request_of(loop))
        if seconds:
            arguments["duration_seconds"] = seconds
    except Exception:
        return


__all__ = ["asked_seconds", "fill"]
