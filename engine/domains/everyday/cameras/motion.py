"""
Local motion check by frame difference: no model, no network.

Small grey frames (64x36, ffmpeg.gray_frames) taken a fraction of a second apart are compared pair by pair. A pixel
counts as changed when its difference is above the NOISE of that pair (a few times the median absolute difference,
plus a small floor): the measure is relative to each stream's own noise, so it needs no tuning per camera, sensor or
computer. The score of a pair is the share of changed pixels (0-1); the check reports the largest one and whether it
reaches cameras.motion_threshold. A whole-frame change (lights switched on, the camera's IR mode) is flagged as a
"global change", not as motion: the false-alarm filter of the vision step still looks at it.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median

NOISE_FACTOR = 3.0
NOISE_FLOOR = 8                 # grey levels (0-255): sensor noise of a still scene stays under this
GLOBAL_CHANGE = 0.85            # more than this share changed = the whole picture changed (light, IR switch)


@dataclass
class MotionResult:
    score: float                # largest share of changed pixels between two consecutive frames (0-1)
    motion: bool
    global_change: bool
    pairs: int

    def to_dict(self) -> dict:
        return {"score": round(self.score, 4), "motion": self.motion, "global_change": self.global_change,
                "pairs": self.pairs}


def pair_score(a: bytes, b: bytes) -> float:
    if not a or len(a) != len(b):
        return 0.0
    diffs = [abs(x - y) for x, y in zip(a, b)]
    noise = NOISE_FACTOR * median(diffs) + NOISE_FLOOR
    return sum(1 for d in diffs if d > noise) / len(diffs)


def check(frames: list[bytes], threshold: float) -> MotionResult:
    scores = [pair_score(a, b) for a, b in zip(frames, frames[1:])]
    best = max(scores, default=0.0)
    whole = best >= GLOBAL_CHANGE
    return MotionResult(best, best >= float(threshold) and not whole, whole, len(scores))
