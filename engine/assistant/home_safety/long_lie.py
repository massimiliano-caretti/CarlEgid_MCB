"""
The long lie (HS3), streaming and pure: fainting is usually a fall and then stillness, and lying on the floor for a
long time after a fall is dangerous by itself. One LongLie per camera.

  started    by a fall of the rules (fall.py) on the floor or with no floor learned yet, or by a thud / crash heard
             (thud()) followed within home_safety.long_lie_window_s by a person lying, not raised (a sofa or bed)
  counted    the time since it started, while the person lies; the still time (the skeleton moving less than
             STILL_PER_S body sizes a second) is counted apart: a still body is the fainting pattern
  levels     home_safety.long_lie_levels_s (default 30, 90, 180 s): each level reached is ONE event; the alarm level
             rises with the time on the floor (the event model lets a higher level through its cooldown)
  ended      the person upright for UP_S (got up: "recovered"), out of sight for LOST_S ("lost"), or cancel() (the
             person answered the voice check that she is fine, HS5)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.assistant.home_safety.fall import RAISED, UPRIGHT_DEG, lying
from engine.assistant.home_safety.skeleton import Body, motion

STILL_PER_S = 0.05
UP_S = 3.0
LOST_S = 60.0
STILL_SHARE = 0.8               # a still share from this gives the stillness bonus to the score


@dataclass(frozen=True)
class LongLieEvent:
    at: float
    level: int
    seconds: float
    still_s: float
    cause: str                  # "fall" | "thud"
    score: float

    def labels(self) -> dict:
        return {"level": self.level, "seconds": round(self.seconds, 1), "still_s": round(self.still_s, 1),
                "cause": self.cause}


def levels_of(settings: Any) -> list[float]:
    found = sorted(float(v) for v in (getattr(settings, "long_lie_levels_s", None) or [30.0, 90.0, 180.0]))
    return [v for v in found if v > 0]


class LongLie:
    def __init__(self, settings: Any):
        self.settings = settings
        self.started: float | None = None
        self.cause = ""
        self.level = 0
        self.still_s = 0.0
        self.last: tuple[float, dict] | None = None      # (t, points) of the last frame seen
        self.up_since: float | None = None
        self.thud_at: float | None = None
        self.ended = ""                                   # why the last timer ended

    @property
    def active(self) -> bool:
        return self.started is not None

    def start(self, at: float, cause: str) -> None:
        if not self.active:
            self.started, self.cause, self.level, self.still_s, self.up_since, self.ended = at, cause, 0, 0.0, None, ""

    def thud(self, at: float) -> None:
        self.thud_at = at

    def stop(self, why: str) -> None:
        self.started, self.last, self.up_since, self.thud_at, self.ended = None, None, None, None, why

    def cancel(self) -> None:
        self.stop("cancelled")

    def _maybe_start(self, body: Body | None, floor: str, at: float) -> None:
        window = float(getattr(self.settings, "long_lie_window_s", 20.0))
        if self.thud_at is None or at - self.thud_at > window:
            return
        if body is not None and lying(body, self.settings) and floor != RAISED:
            self.start(at, "thud")
            self.thud_at = None

    def frame(self, body: Body | None, points: dict | None, at: float, floor: str,
              aspect: float = 4 / 3) -> LongLieEvent | None:
        if not self.active:
            self._maybe_start(body, floor, at)
            if not self.active:
                return None
        if body is None:
            if at - (self.last[0] if self.last is not None else float(self.started)) > LOST_S:
                self.stop("lost")
            return None
        if body.trunk_deg >= UPRIGHT_DEG and not lying(body, self.settings):
            self.up_since = self.up_since if self.up_since is not None else at
            if at - self.up_since >= UP_S:
                self.stop("recovered")
            return None
        self.up_since = None
        if self.last is not None:
            dt = max(at - self.last[0], 1e-3)
            moved = motion(self.last[1], points, aspect)
            if moved is not None and moved / dt < STILL_PER_S:
                self.still_s += dt
        self.last = (at, dict(points or {}))
        seconds = at - float(self.started)
        reached = sum(1 for limit in levels_of(self.settings) if seconds >= limit)
        if reached <= self.level:
            return None
        self.level = reached
        bonus = 0.1 if seconds > 0 and self.still_s / seconds >= STILL_SHARE else 0.0
        score = round(min(1.0, 0.7 + 0.1 * (reached - 1) + bonus), 3)
        return LongLieEvent(at, reached, seconds, self.still_s, self.cause, score)


__all__ = ["LOST_S", "LongLie", "LongLieEvent", "STILL_PER_S", "UP_S", "levels_of"]
