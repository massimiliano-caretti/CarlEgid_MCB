"""
The one safety event model (HS4), pure: a Signal in, ONE decision out, every decision a row of labels for the
evaluation (HS16-HS18). Nothing here opens a device, writes a file or sends anything.

THE DECISIONS
  dismissed   the score is under the source's threshold (reason "media" when media weighed it down, else "low")
  repeat      the same source and kind within home_safety.cooldown_s of the last one counted (reason "cooldown"):
              a scream every second for ten seconds is one suspicion, the rest are repeats
  suspicion   one signal of a source that does not alarm alone (sounds today; a fall from the skeleton later)
  alarm       a source that alarms alone (a long lie, the distress phrase: HS3, HS6), or two corroborating
              sources (signals.CORROBORATING: a sound with a fall, HS1 + HS2) within home_safety.corroboration_s;
              an alarm inside the cooldown of the last alarm is a "repeat" (one alert per incident), unless its
              labels carry a HIGHER "level" than that alarm's (the long lie rising: reason "escalated", HS3)

An interaction of two skeletons (HS8) corroborates only an aggression sound (signals.pair_allowed): never an alarm
alone. A decision of the aggression path (the distress phrase or gesture, an interaction) carries "silent": true.

OUR MODELLING CHOICES (to be calibrated on HS16-HS18): the thresholds and windows are settings; a source with no
threshold setting of its own (<source>_min_score) uses DEFAULT_MIN_SCORE.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.assistant.home_safety.signals import ALARM, SILENT_SOURCES, SOURCES, SUSPICION, Signal, pair_allowed

DISMISSED, REPEAT = "dismissed", "repeat"
DECISIONS = (DISMISSED, REPEAT, SUSPICION, ALARM)
DEFAULT_MIN_SCORE = 0.5


@dataclass
class ModelState:
    """What the model remembers between signals (in memory: the log is the store's)."""
    counted: dict = field(default_factory=dict)       # "source:kind" -> epoch s of the last one counted
    recent: list = field(default_factory=list)        # [[source, kind, at]] suspicions inside the corroboration window
    last_alarm: float | None = None
    last_level: int = 0                               # the "level" label of the last alarm (0 = none)


def threshold(settings: Any, source: str) -> float:
    return float(getattr(settings, f"{source}_min_score", DEFAULT_MIN_SCORE))


def _corroborated(state: ModelState, signal: Signal, window: float) -> list[str]:
    """The kinds of OTHER sources that corroborate this signal within the window (oldest first)."""
    state.recent = [item for item in state.recent if signal.at - item[2] <= window]
    return [f"{source}:{kind}" for source, kind, _ in state.recent
            if pair_allowed((source, kind), (signal.source, signal.kind))]


def silent(signal: Signal, with_: list[str]) -> bool:
    """The aggression path (HS6, HS8): she never speaks aloud about this decision."""
    return signal.source in SILENT_SOURCES or any(item.split(":", 1)[0] in SILENT_SOURCES for item in with_)


def decide(state: ModelState, signal: Signal, settings: Any) -> dict:
    """The decision for one signal, as a JSON row; the state is updated."""
    row: dict = {"at": signal.at, "signal": signal.row()}
    if signal.source not in SOURCES:
        return {**row, "decision": DISMISSED, "reason": "unknown_source"}
    if signal.score < threshold(settings, signal.source):
        return {**row, "decision": DISMISSED, "reason": "media" if signal.labels.get("media") else "low"}
    cooldown = float(getattr(settings, "cooldown_s", 120.0))
    key = f"{signal.source}:{signal.kind}"
    last = state.counted.get(key)
    if last is not None and signal.at - last < cooldown:
        return {**row, "decision": REPEAT, "reason": "cooldown"}
    state.counted[key] = signal.at
    level = SOURCES[signal.source].alone
    with_ = _corroborated(state, signal, float(getattr(settings, "corroboration_s", 30.0)))
    if level == SUSPICION:
        state.recent.append([signal.source, signal.kind, signal.at])
        if not with_:
            return {**row, "decision": SUSPICION, "reason": "one_signal"}
        level = ALARM
    quiet = {"silent": True} if silent(signal, with_) else {}
    level_of = int(signal.labels.get("level") or 0)
    inside = state.last_alarm is not None and signal.at - state.last_alarm < cooldown
    if inside and level_of <= state.last_level:
        return {**row, "decision": REPEAT, "reason": "alarm_cooldown", "with": with_, **quiet}
    state.last_alarm, state.last_level = signal.at, level_of
    reason = "escalated" if inside else "corroborated" if with_ else "alone"
    return {**row, "decision": ALARM, "reason": reason, "with": with_, **quiet}


__all__ = ["DECISIONS", "DEFAULT_MIN_SCORE", "DISMISSED", "REPEAT", "ModelState", "decide", "silent", "threshold"]
