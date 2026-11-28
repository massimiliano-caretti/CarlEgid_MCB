"""
How much pose work this computer gets (HS0: hardware-agnostic, degrades gracefully): the frame rate, the frame size
and the MediaPipe model complexity of the safety stream, chosen from the CPU cores unless home_safety.pose_fps /
pose_complexity say otherwise. The pose model runs on the CPU (MediaPipe's Python wheels), never on a GPU here.

  cores <= 2   3 fps, 256x192, lite      (a fall still spans 2-3 frames)
  cores <= 4   5 fps, 320x240, lite
  cores <= 8   8 fps, 320x240, lite
  more         10 fps, 384x288, full
The frame is letterboxed into the size (the camera's own aspect kept), so the rules measure true angles.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

COMPLEXITIES = {"lite": 0, "full": 1, "heavy": 2}
TIERS = ((2, 3.0, 256, 192, 0), (4, 5.0, 320, 240, 0), (8, 8.0, 320, 240, 0), (10 ** 6, 10.0, 384, 288, 1))
MAX_FPS = 15.0


@dataclass(frozen=True)
class PoseProfile:
    fps: float
    width: int
    height: int
    complexity: int                     # 0 lite, 1 full, 2 heavy

    @property
    def aspect(self) -> float:
        return self.width / self.height

    def public(self) -> dict:
        return {"fps": self.fps, "size": [self.width, self.height],
                "model": next(k for k, v in COMPLEXITIES.items() if v == self.complexity)}


def choose(settings: Any, cores: int | None = None) -> PoseProfile:
    cores = int(cores or os.cpu_count() or 2)
    _, fps, width, height, complexity = next(tier for tier in TIERS if cores <= tier[0])
    wanted = float(getattr(settings, "pose_fps", 0) or 0)
    if wanted > 0:
        fps = min(wanted, MAX_FPS)
    named = str(getattr(settings, "pose_complexity", "auto") or "auto").lower()
    complexity = COMPLEXITIES.get(named, complexity)
    return PoseProfile(fps, width, height, complexity)


__all__ = ["COMPLEXITIES", "PoseProfile", "choose"]
