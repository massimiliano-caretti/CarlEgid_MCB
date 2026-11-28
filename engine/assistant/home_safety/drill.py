"""
A dry drill of the fall rules, the long lie and the voice check's words (HS2, HS3, HS5) for the checkup: synthetic
skeletons (no camera, no model, nothing logged) run through a PoseSession with the CURRENT settings, so a threshold
changed in home_safety.* that stops a plain fall from being seen, or makes sitting down a fall, shows at once.

  run(settings) -> {"fall", "sit_is_fall", "long_lie_levels": [n...], "levels_ok", "words": {phrase: verdict}, "ok"}
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from engine.assistant.home_safety import voice_words
from engine.assistant.home_safety.pose_session import PoseSession

FPS = 8.0
HEIGHT, FLOOR_Y = 0.6, 0.95
WORDS = {"sto bene": voice_words.OK, "aiuto": voice_words.HELP, "non sto bene": voice_words.HELP, "": voice_words.NONE}


def _body(hip_y: float, trunk_deg: float) -> dict:
    rad = math.radians(trunk_deg)
    ux, uy = math.cos(rad), -math.sin(rad)
    hip_x = 0.5
    sx, sy = hip_x + ux * 0.3 * HEIGHT, hip_y + uy * 0.3 * HEIGHT
    ax, ay = hip_x - ux * 0.5 * HEIGHT, hip_y - uy * 0.5 * HEIGHT
    found = {0: (hip_x + ux * 0.45 * HEIGHT, hip_y + uy * 0.45 * HEIGHT), 11: (sx - 0.02, sy), 12: (sx + 0.02, sy),
             23: (hip_x - 0.02, hip_y), 24: (hip_x + 0.02, hip_y), 27: (ax - 0.02, ay), 28: (ax + 0.02, ay)}
    return {i: (x, y, 0.0, 1.0) for i, (x, y) in found.items()}


def _frames(*parts: tuple[float, Any]) -> list[tuple[float, dict]]:
    frames, t = [], 0.0
    for seconds, draw in parts:
        count = max(2, int(seconds * FPS))
        for index in range(count):
            frames.append((t, draw(index / (count - 1))))
            t += 1 / FPS
    return frames


def _kinds(settings: Any, frames: list) -> list[str]:
    session = PoseSession(settings, "drill", 1.0)
    return [signal.kind for at, points in frames for signal in session.frame(points, at)]


def run(settings: Any) -> dict:
    top, floor = FLOOR_Y - 0.5 * HEIGHT, FLOOR_Y - 0.03
    stand = (3.0, lambda p: _body(top, 90.0))
    fall = _frames(stand, (0.6, lambda p: _body(top + (floor - top) * p, 90.0 - 85.0 * p)))
    sit = _frames(stand, (1.5, lambda p: _body(top + 0.15 * HEIGHT * p, 85.0)), (3.0, lambda p: _body(top + 0.09, 85)))
    levels = [float(v) for v in (getattr(settings, "long_lie_levels_s", None) or [30.0])]
    lie = _frames((max(levels) + 2.0, lambda p: _body(floor, 3.0)))
    with_lie = replace(settings, sense_long_lie=True) if hasattr(settings, "__dataclass_fields__") else settings
    lie_kinds = _kinds(with_lie, fall + [(fall[-1][0] + (i + 1) / FPS, points) for i, (_, points) in enumerate(lie)])
    found = {"fall": "fall" in _kinds(settings, fall), "sit_is_fall": "fall" in _kinds(settings, sit),
             "long_lie_levels": sorted(int(k.rsplit("level", 1)[1]) for k in lie_kinds if k.startswith("long_lie.")),
             "words": {phrase: voice_words.verdict(phrase, "it") for phrase in WORDS}}
    found["levels_ok"] = found["long_lie_levels"] == list(range(1, len(levels) + 1))
    found["ok"] = found["fall"] and not found["sit_is_fall"] and found["words"] == WORDS and found["levels_ok"]
    return found


__all__ = ["run"]
