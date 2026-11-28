"""
Synthetic skeleton sequences for the home-safety pose tests (HS2, HS3): MediaPipe-like landmarks of one person
(normalised 0-1, y down) standing, falling, sitting, lying down slowly and lying still, at a given frame rate.

A body is drawn from its hip centre, its trunk angle from the horizontal (90 = upright) and its height; the legs
follow the trunk's direction (upright: below the hip; lying: along the floor).
"""

from __future__ import annotations

import math

HEIGHT = 0.6                  # the standing body, in frame heights (head to ankle)
FLOOR_Y = 0.95                # the feet's line while standing


def body(hip_x: float, hip_y: float, trunk_deg: float, height: float = HEIGHT, jitter: float = 0.0,
         seated: bool = False) -> dict:
    """The 13 landmarks the engine uses, with visibility 1."""
    rad = math.radians(trunk_deg)
    trunk = 0.3 * height
    ux, uy = math.cos(rad), -math.sin(rad)             # from the hip towards the shoulders
    sx, sy = hip_x + ux * trunk, hip_y + uy * trunk
    head = (hip_x + ux * trunk * 1.5, hip_y + uy * trunk * 1.5)
    if seated:                                          # thighs forward, shins down
        knee, ankle = (hip_x + 0.25 * height, hip_y), (hip_x + 0.25 * height, hip_y + 0.25 * height)
    else:
        legs = 0.5 * height
        knee = (hip_x - ux * legs * 0.5, hip_y - uy * legs * 0.5)
        ankle = (hip_x - ux * legs, hip_y - uy * legs)
    j = jitter
    found = {0: head, 11: (sx - 0.02, sy), 12: (sx + 0.02, sy + j), 13: (sx - 0.04, sy + 0.05), 14: (sx + 0.04, sy + 0.05),
             15: (sx - 0.05, sy + 0.1), 16: (sx + 0.05, sy + 0.1), 23: (hip_x - 0.02, hip_y), 24: (hip_x + 0.02, hip_y + j),
             25: (knee[0] - 0.02, knee[1]), 26: (knee[0] + 0.02, knee[1]), 27: (ankle[0] - 0.02, ankle[1]),
             28: (ankle[0] + 0.02, ankle[1])}
    return {i: (round(x, 4), round(y, 4), 0.0, 1.0) for i, (x, y) in found.items()}


def standing(hip_x: float = 0.5) -> dict:
    return body(hip_x, FLOOR_Y - 0.5 * HEIGHT, 90.0)


def lying_on(y: float, hip_x: float = 0.5, jitter: float = 0.0) -> dict:
    return body(hip_x, y, 3.0, jitter=jitter)


def sequence(fps: float, *parts: tuple[float, callable]) -> list[tuple[float, dict]]:
    """[(t, points)] from parts (seconds, f(progress 0-1) -> points), one after the other."""
    frames, t = [], 0.0
    for seconds, draw in parts:
        count = max(1, int(round(seconds * fps)))
        for index in range(count):
            frames.append((round(t, 4), draw(index / max(count - 1, 1))))
            t += 1.0 / fps
    return frames


def _between(a: float, b: float, p: float) -> float:
    return a + (b - a) * p


def fall(fps: float = 8.0, fall_s: float = 0.6, lie_s: float = 4.0, floor_y: float = FLOOR_Y - 0.03) -> list:
    """Standing 3 s, falling in fall_s, lying on the floor (still) lie_s."""
    top = FLOOR_Y - 0.5 * HEIGHT
    return sequence(fps, (3.0, lambda p: standing()),
                    (fall_s, lambda p: body(0.5, _between(top, floor_y, p), _between(90.0, 5.0, p))),
                    (lie_s, lambda p: lying_on(floor_y)))


def sit_down(fps: float = 8.0) -> list:
    """Standing, then sitting on a chair in 1.5 s (the hip drops 0.25 heights, the trunk stays upright)."""
    top = FLOOR_Y - 0.5 * HEIGHT
    return sequence(fps, (3.0, lambda p: standing()),
                    (1.5, lambda p: body(0.5, _between(top, top + 0.25 * HEIGHT, p), 85.0, seated=p > 0.5)),
                    (4.0, lambda p: body(0.5, top + 0.25 * HEIGHT, 85.0, seated=True)))


def lie_down_slowly(fps: float = 8.0, bed_y: float = FLOOR_Y - 0.3) -> list:
    """Standing, lying down on a bed (hip raised) in 4 s."""
    top = FLOOR_Y - 0.5 * HEIGHT
    return sequence(fps, (3.0, lambda p: standing()),
                    (4.0, lambda p: body(0.5, _between(top, bed_y, p), _between(90.0, 5.0, p))),
                    (4.0, lambda p: lying_on(bed_y)))


def flop_on_sofa(fps: float = 8.0, sofa_y: float = FLOOR_Y - 0.11) -> list:
    """Standing, dropping fast onto a sofa (the hip stays well above the floor line)."""
    top = FLOOR_Y - 0.5 * HEIGHT
    return sequence(fps, (3.0, lambda p: standing()),
                    (0.5, lambda p: body(0.5, _between(top, sofa_y, p), _between(90.0, 5.0, p))),
                    (3.0, lambda p: lying_on(sofa_y)))


def lie_still(seconds: float, fps: float = 2.0, y: float = FLOOR_Y - 0.03, start: float = 0.0) -> list:
    return [(round(start + i / fps, 4), lying_on(y)) for i in range(int(seconds * fps))]


def get_up(seconds: float, fps: float = 2.0, start: float = 0.0) -> list:
    return [(round(start + i / fps, 4), standing()) for i in range(int(seconds * fps))]
