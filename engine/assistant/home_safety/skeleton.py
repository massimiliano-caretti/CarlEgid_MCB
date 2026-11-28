"""
The geometry of one skeleton (HS2, HS3), pure: the MediaPipe Pose landmarks of one frame as the shared pose helper
prints them (engine/sandbox/helpers/pose_stream.py: {index: (x, y, z, visibility)}, x to the right and y DOWN, both
0-1 of the frame) turned into the few numbers the fall rules and the long lie read. `aspect` is the frame's width
over its height, so x and y are measured in the same unit (frame heights).

  Body.of(points, aspect)   None without a usable person (no visible hip or shoulder), else:
    hip            the hip centre (x, y)
    trunk_deg      the shoulder-hip line's angle from the HORIZONTAL (90 = upright, 0 = lying flat)
    box_w, box_h   the box of the visible landmarks
    ankle_y        the lowest visible ankle (the feet's line), None when no ankle is visible
  motion(a, b)     the mean movement of the landmarks seen in both frames, in units of the larger box side
  point / shoulders / hips / torso / distance   single points for the gesture (HS6) and the interaction (HS8)

This is the ONE skeleton representation of home safety: the falls, the long lie, the distress gesture and the
two-skeleton interaction all read these points (a person per dict; several people of one frame are a list).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

L_SHOULDER, R_SHOULDER, L_HIP, R_HIP, L_ANKLE, R_ANKLE = 11, 12, 23, 24, 27, 28
MIN_VISIBILITY = 0.5


def _visible(points: dict, index: int) -> tuple[float, float] | None:
    point = points.get(index) or points.get(str(index))
    if not point or len(point) < 2:
        return None
    if len(point) > 3 and float(point[3]) < MIN_VISIBILITY:
        return None
    return float(point[0]), float(point[1])


def _centre(points: dict, aspect: float, *indices: int) -> tuple[float, float] | None:
    seen = [p for p in (_visible(points, i) for i in indices) if p]
    if not seen:
        return None
    return sum(p[0] for p in seen) / len(seen) * aspect, sum(p[1] for p in seen) / len(seen)


@dataclass(frozen=True)
class Body:
    hip: tuple[float, float]
    trunk_deg: float
    box_w: float
    box_h: float
    ankle_y: float | None

    @property
    def size(self) -> float:
        return max(self.box_w, self.box_h, 1e-6)

    @classmethod
    def of(cls, points: dict | None, aspect: float = 4 / 3) -> "Body | None":
        if not points:
            return None
        hip = _centre(points, aspect, L_HIP, R_HIP)
        shoulder = _centre(points, aspect, L_SHOULDER, R_SHOULDER)
        if hip is None or shoulder is None:
            return None
        dx, dy = abs(shoulder[0] - hip[0]), abs(shoulder[1] - hip[1])
        trunk = math.degrees(math.atan2(dy, dx)) if dx or dy else 90.0
        seen = [(p[0] * aspect, p[1]) for p in (_visible(points, int(i)) for i in points) if p]
        xs, ys = [p[0] for p in seen], [p[1] for p in seen]
        ankles = [p[1] for p in (_visible(points, L_ANKLE), _visible(points, R_ANKLE)) if p]
        return cls(hip, trunk, max(xs) - min(xs), max(ys) - min(ys), max(ankles) if ankles else None)


def motion(a: dict | None, b: dict | None, aspect: float = 4 / 3) -> float | None:
    """The mean movement of the shared visible landmarks between two frames, in body sizes (None: nothing shared)."""
    if not a or not b:
        return None
    body = Body.of(b, aspect) or Body.of(a, aspect)
    if body is None:
        return None
    moved = []
    for index in {int(i) for i in a} & {int(i) for i in b}:
        first, second = _visible(a, index), _visible(b, index)
        if first and second:
            moved.append(math.hypot((second[0] - first[0]) * aspect, second[1] - first[1]))
    return sum(moved) / len(moved) / body.size if moved else None


# ---------------------------------------------------------------------------
# Single points for the distress gesture (HS6) and the two-skeleton interaction (HS8): the same landmarks, in frame
# heights (x times the aspect); None for a hidden point (a rule never guesses a hidden limb)
# ---------------------------------------------------------------------------

NOSE, L_WRIST, R_WRIST = 0, 15, 16


def point(points: dict, index: int, aspect: float = 4 / 3) -> tuple[float, float] | None:
    found = _visible(points, index)
    return (found[0] * aspect, found[1]) if found else None


def shoulders(points: dict, aspect: float = 4 / 3) -> tuple[float, float] | None:
    return _centre(points, aspect, L_SHOULDER, R_SHOULDER)


def hips(points: dict, aspect: float = 4 / 3) -> tuple[float, float] | None:
    return _centre(points, aspect, L_HIP, R_HIP)


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def torso(points: dict, aspect: float = 4 / 3) -> float | None:
    """The shoulder-to-hip length: the body's own scale (distances are compared to it, not to the frame)."""
    top, bottom = shoulders(points, aspect), hips(points, aspect)
    if top is None or bottom is None:
        return None
    length = distance(top, bottom)
    return length if length > 1e-3 else None


__all__ = ["Body", "L_HIP", "L_SHOULDER", "L_WRIST", "MIN_VISIBILITY", "NOSE", "R_HIP", "R_SHOULDER", "R_WRIST",
           "distance", "hips", "motion", "point", "shoulders", "torso"]
