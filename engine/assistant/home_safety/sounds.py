"""
Incident sounds as safety signals (HS1): the measures of one hearing window (personality/hearing.py incidents():
"incident_classes" {kind: best score} and "media_score") become Signals of the source "sound".

A class at least home_safety.sound_min_score (BEFORE the weight) is a candidate. While media plays -- a TV, a radio
or music heard in the same window (media_score >= MEDIA_MIN_SCORE), or her own player playing (media.py) -- its
score is multiplied by home_safety.media_weight: a film's scream needs to be much louder to count. The event model
then decides (model.py): a weighed score under the threshold is logged as dismissed, with the reason "media".
One window, one signal per class; labels and numbers only.
"""

from __future__ import annotations

from typing import Any

from engine.assistant.home_safety import media
from engine.assistant.home_safety.signals import Signal

MEDIA_MIN_SCORE = 0.2              # a TV / radio / music label from this score means "media in the room"
SOURCE = "sound"


def media_present(measures: dict, now: float) -> bool:
    return float(measures.get("media_score") or 0.0) >= MEDIA_MIN_SCORE or media.playing(now)


def signals_of(settings: Any, measures: dict, now: float) -> list[Signal]:
    """The candidate incident signals of one window (none when the measures carry no incident classes)."""
    classes = (measures or {}).get("incident_classes")
    if not isinstance(classes, dict):
        return []
    floor = float(getattr(settings, "sound_min_score", 0.3))
    weighed = media_present(measures, now)
    weight = float(getattr(settings, "media_weight", 0.5)) if weighed else 1.0
    found = []
    for kind, raw in sorted(classes.items()):
        raw = float(raw or 0.0)
        if raw < floor:
            continue
        labels = {"media": True} if weighed else {}
        found.append(Signal(SOURCE, str(kind), raw * weight, now, raw_score=raw if weighed else None, labels=labels))
    return found


__all__ = ["MEDIA_MIN_SCORE", "SOURCE", "media_present", "signals_of"]
