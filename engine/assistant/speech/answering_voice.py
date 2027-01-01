"""
Whose voice reads an answer: CarlEgid's own voice when the caller asks for it, else the reading voice.

  voice_for(...)  the voice to use instead of the reading voice, or None (unchanged): only with `self_on` known to be
                  False and no voice already set (a voice already set always wins). CarlEgid's voice is speech.carlegid_voice (default "nicola", Kokoro im_nicola: Italian), else
                  speech.carlegid_voice_fallback ("riccardo", Piper it_IT-riccardo-x_low) when the first is not
                  installed here; neither installed: None (the reading voice, as before)
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any


def wanted_voices(speech: Any) -> list[str]:
    """CarlEgid's voice then its fallback; [] when speech.carlegid_voice is "" (its own voice switched off)."""
    first = str(getattr(speech, "carlegid_voice", "") or "").strip()
    fallback = str(getattr(speech, "carlegid_voice_fallback", "") or "").strip()
    return [name for name in (first, fallback) if name] if first else []


def voice_for(self_on: bool | None, set_voice: str, speech: Any,
              available: Callable[[], Iterable[str]]) -> str | None:
    """CarlEgid's voice for this reading, or None. `available` is asked only when its voice is wanted (it may
    check the voice environment)."""
    if self_on is not False or set_voice or not wanted_voices(speech):
        return None
    wanted = wanted_voices(speech)
    installed = set(available())
    return next((name for name in wanted if name in installed), None)
