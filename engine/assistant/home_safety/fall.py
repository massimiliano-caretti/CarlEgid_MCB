"""
A fall from the skeleton, by FIXED RULES (HS2), streaming and pure: one Falls per camera, fed frame after frame.

THE RULES (thresholds are home_safety.* settings, to be calibrated on UR Fall / Le2i, HS16)
  descent   the hip centre drops at least fall_drop standing body heights below where it was while upright, at an
            average of at least fall_speed body heights a second, within fall_window_s
  lying     at the end the trunk is at most lying_angle_deg from the horizontal, or the box is wider than tall
  confirm   lying for CONFIRM_FRAMES frames in a row after the descent (one noisy frame is not a fall)
  floor     the feet's line seen while standing is learned per camera (the floor zone of HS4): lying with the hip
            within floor_margin body heights of it is ON the floor; higher up (a sofa, a bed) is "raised" and the
            event says so (the session logs it as a dismissed signal, never a suspicion); no floor learned yet =
            "unknown", still a fall
Sitting down is slow and ends upright; lying down on a bed is slow and raised; neither is a fall.

A small temporal model replaces these rules only if it beats them on HS16 (TODO_LIST HS2).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from engine.assistant.home_safety.skeleton import Body

UPRIGHT_DEG = 60.0              # the trunk at least this far from the horizontal is upright
CONFIRM_FRAMES = 2
REFRACTORY_S = 5.0              # after a fall event, the next candidate waits this long
TOP_TOLERANCE = 0.05            # body heights: upright frames this close to the highest hip are the descent's start
LEARN = 0.1                     # the share of a new standing frame in the learned height / floor line
FLOOR, RAISED, UNKNOWN = "floor", "raised", "unknown"


@dataclass(frozen=True)
class FallEvent:
    at: float
    score: float                # 0 when raised (the session logs it as dismissed)
    drop: float                 # in standing body heights
    speed: float                # body heights a second
    trunk_deg: float
    floor: str                  # FLOOR | RAISED | UNKNOWN

    def labels(self) -> dict:
        return {"drop": round(self.drop, 3), "speed": round(self.speed, 3), "trunk_deg": round(self.trunk_deg, 1),
                "floor": self.floor}


def lying(body: Body, settings: Any) -> bool:
    return body.trunk_deg <= float(getattr(settings, "lying_angle_deg", 45.0)) or body.box_w > body.box_h


class Falls:
    """The fall rules of one camera's stream."""

    def __init__(self, settings: Any):
        self.settings = settings
        self.history: deque = deque()            # (t, hip_y) of the upright frames inside the window
        self.height: float | None = None         # the standing body height (box height while upright)
        self.floor_y: float | None = None        # the feet's line while standing
        self.pending = 0
        self.last_event: float | None = None

    def floor_of(self, body: Body) -> str:
        if self.floor_y is None or self.height is None:
            return UNKNOWN
        margin = float(getattr(self.settings, "floor_margin", 0.15)) * self.height
        return FLOOR if body.hip[1] >= self.floor_y - margin else RAISED

    def _learn(self, body: Body, at: float) -> None:
        self.height = body.box_h if self.height is None else (1 - LEARN) * self.height + LEARN * body.box_h
        if body.ankle_y is not None:
            self.floor_y = body.ankle_y if self.floor_y is None else (1 - LEARN) * self.floor_y + LEARN * body.ankle_y
        self.history.append((at, body.hip[1]))

    def _descent(self, body: Body, at: float) -> tuple[float, float]:
        """(drop, speed) from the highest upright hip inside the window, in standing body heights."""
        window = float(getattr(self.settings, "fall_window_s", 1.5))
        while self.history and at - self.history[0][0] > window:
            self.history.popleft()
        if not self.history or not self.height:
            return 0.0, 0.0
        top = min(y for _, y in self.history)
        then = max(t for t, y in self.history if y <= top + TOP_TOLERANCE * self.height)    # the descent's start
        drop = (body.hip[1] - top) / self.height
        return drop, drop / max(at - then, 1e-3)

    def frame(self, body: Body | None, at: float) -> FallEvent | None:
        """One frame (None = no person seen); a FallEvent when the rules confirm a fall."""
        if body is None:
            self.pending = 0
            return None
        if body.trunk_deg >= UPRIGHT_DEG and not lying(body, self.settings):
            self.pending = 0
            self._learn(body, at)
            return None
        if self.last_event is not None and at - self.last_event < REFRACTORY_S:
            return None
        drop, speed = self._descent(body, at)
        fast = drop >= float(getattr(self.settings, "fall_drop", 0.3)) and \
            speed >= float(getattr(self.settings, "fall_speed", 0.6))
        if not (lying(body, self.settings) and (fast or self.pending)):
            self.pending = 0
            return None
        self.pending += 1
        if self.pending < CONFIRM_FRAMES:
            return None
        self.pending, self.last_event = 0, at
        self.history.clear()
        floor = self.floor_of(body)
        return FallEvent(at, 0.0 if floor == RAISED else self._score(drop, speed), drop, speed, body.trunk_deg, floor)

    def _score(self, drop: float, speed: float) -> float:
        over_drop = drop / max(float(getattr(self.settings, "fall_drop", 0.3)), 1e-6) - 1
        over_speed = speed / max(float(getattr(self.settings, "fall_speed", 0.6)), 1e-6) - 1
        return round(min(1.0, 0.6 + 0.2 * min(1.0, max(over_drop, 0.0)) + 0.2 * min(1.0, max(over_speed, 0.0))), 3)


__all__ = ["CONFIRM_FRAMES", "FLOOR", "FallEvent", "Falls", "RAISED", "UNKNOWN", "lying"]
