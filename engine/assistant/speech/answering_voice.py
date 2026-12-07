"""
Whose voice reads an answer (owner 2026-11-16): CarlEgid's own voice when the caller says the old self switch is
off and no persona voice is set, else the reading voice; the companion window shows its face
(engine/integrations/avatar_faces.py).

  voice_for(...)  the voice to use instead of the reading voice, or None (unchanged): only with `self_on` known to be
                  False and a persona without a voice of its own (a persona's own voice always wins). CarlEgid's voice
                  is speech.carlegid_voice (default "nicola", Kokoro im_nicola: Italian, male, and it tells its
                  phonemes' timings, so the avatar's lips take their shapes without a patched Piper copy), else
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


def voice_for(self_on: bool | None, persona_voice: str, speech: Any,
              available: Callable[[], Iterable[str]]) -> str | None:
    """CarlEgid's voice for this reading, or None. `available` is asked only when its voice is wanted (it may
    check the voice environment)."""
    if self_on is not False or persona_voice or not wanted_voices(speech):
        return None
    wanted = wanted_voices(speech)
    installed = set(available())
    return next((name for name in wanted if name in installed), None)
