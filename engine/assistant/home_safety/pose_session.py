"""
One camera's skeleton stream read as safety signals (HS2 + HS3), pure: the frames of the shared pose helper in, the
Signals for the event model out (model.py decides; the monitor logs).

  PoseSession(settings, camera, aspect)
    frame(points, at)  -> [Signal]   a fall of the rules: "pose" / "fall" (a suspicion alone, an alarm with a thud);
                                     lying raised after a fast descent (a sofa, a bed): "pose" / "lying_raised" with
                                     score 0 (logged as dismissed); the long lie's levels: "long_lie" /
                                     "long_lie.level<n>" (an alarm alone, its level rising)
    thud(at)                         a thud / crash heard (HS1): the long lie may start without a seen fall
    cancel()                         the person said she is fine (HS5): the long lie of this incident ends

Only labels and numbers leave: the camera's NAME (never who is in front of it), the rule's measures, the level.
sense_long_lie off: no long-lie timer at all.
"""

from __future__ import annotations

from typing import Any

from engine.assistant.home_safety.fall import RAISED, Falls
from engine.assistant.home_safety.long_lie import LongLie
from engine.assistant.home_safety.signals import Signal
from engine.assistant.home_safety.skeleton import Body

POSE, LONG_LIE = "pose", "long_lie"


class PoseSession:
    def __init__(self, settings: Any, camera: str, aspect: float = 4 / 3):
        self.settings = settings
        self.camera = camera
        self.aspect = float(aspect) or 4 / 3
        self.falls = Falls(settings)
        self.long_lie = LongLie(settings) if getattr(settings, "sense_long_lie", False) is True else None
        self.frames = 0
        self.with_person = 0

    def thud(self, at: float) -> None:
        if self.long_lie is not None:
            self.long_lie.thud(at)

    def cancel(self) -> None:
        if self.long_lie is not None:
            self.long_lie.cancel()

    def frame(self, points: dict | None, at: float) -> list[Signal]:
        body = Body.of(points, self.aspect)
        self.frames += 1
        self.with_person += body is not None
        found: list[Signal] = []
        event = self.falls.frame(body, at)
        if event is not None:
            kind = "lying_raised" if event.floor == RAISED else "fall"
            found.append(Signal(POSE, kind, event.score, at, labels={"camera": self.camera, **event.labels()}))
            if self.long_lie is not None and event.floor != RAISED:
                self.long_lie.start(at, "fall")
        if self.long_lie is not None:
            floor = self.falls.floor_of(body) if body is not None else "unknown"
            lie = self.long_lie.frame(body, points, at, floor, self.aspect)
            if lie is not None:
                found.append(Signal(LONG_LIE, f"long_lie.level{lie.level}", lie.score, at,
                                    labels={"camera": self.camera, **lie.labels()}))
        return found


__all__ = ["LONG_LIE", "POSE", "PoseSession"]
