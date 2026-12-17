"""
How far a grazing animal bends its neck (pure Python, no bpy; asset_acts.py uses it, the engine's tests check it):
the neck chain (a shoulders bone, the neck, the head) turned about the body's side axis, each joint taking its share
of one angle, until the muzzle reaches the grass. Found on the pose the animal really has while it eats (its idle
clip at that moment) and on its mesh's muzzle, not on the bones' rest pose, so it holds for any quadruped's rig and
proportions: a horse's long neck, a sheep's short one.

    rotate(point, pivot, axis, angle) -> point                        Rodrigues' rotation about an axis through pivot
    muzzle_at(mouth, chain, axis, angle) -> point                     the muzzle after the chain's joints turned
    solve(mouth, chain, axis, up, target, limit) -> (angle, height)   the smallest bend that brings the muzzle to
                                                                      `target` height (bisection), at most `limit`
    reach_down(mouths, pivots, axis, up, target, forward, ahead_of) -> (shares, angle, height)   the most natural way the neck shares
                                                                      the bend that reaches the grass (PROFILES)

chain: [(pivot, share), ...] from the base of the neck to the head; points are (x, y, z) in one frame (the rig's).
"""

from __future__ import annotations

import math


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def unit(v):
    n = math.sqrt(_dot(v, v)) or 1e-12
    return (v[0] / n, v[1] / n, v[2] / n)


def rotate(point, pivot, axis, angle: float):
    k = unit(axis)
    v = (point[0] - pivot[0], point[1] - pivot[1], point[2] - pivot[2])
    c, s = math.cos(angle), math.sin(angle)
    cross, dot = _cross(k, v), _dot(k, v)
    return tuple(pivot[i] + v[i] * c + cross[i] * s + k[i] * dot * (1 - c) for i in range(3))


def muzzle_at(mouth, chain, axis, angle: float):
    """The muzzle after each joint of the chain turned by its share of `angle` (a joint carries what is beyond it:
    the joints further along the chain turn with it)."""
    point = tuple(mouth)
    pivots = [tuple(p) for p, _share in chain]
    for k, (_pivot, share) in enumerate(chain):
        turn = angle * share
        here = pivots[k]
        point = rotate(point, here, axis, turn)
        pivots = pivots[:k + 1] + [rotate(p, here, axis, turn) for p in pivots[k + 1:]]
    return point


def solve(mouth, chain, axis, up, target: float, limit: float) -> tuple[float, float]:
    """(angle, muzzle height): the smallest bend (towards the ground, whatever the axis' sign) that brings the
    muzzle's height (along up) to `target`, at most `limit` radians (a short neck stops there). `mouth` is one point
    or a list of them (the head's vertices: the lowest of them counts)."""
    points = [tuple(mouth)] if len(mouth) == 3 and not hasattr(mouth[0], "__len__") else [tuple(p) for p in mouth]

    def height(angle: float) -> float:
        return min(_dot(muzzle_at(p, chain, axis, angle), up) for p in points)

    sign = 1.0 if height(0.2) < height(-0.2) else -1.0
    if height(sign * limit) > target:
        return sign * limit, height(sign * limit)
    lo, hi = 0.0, limit
    for _ in range(48):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if height(sign * mid) > target else (lo, mid)
    angle = sign * (lo + hi) / 2
    return angle, height(angle)


# how the bend is shared along the neck, most natural first: the neck leads; then the base of the neck takes more, the
# chain hanging straighter (a long-legged animal with a short neck reaches down that way); the head always tilts
PROFILES = ((0.2, 0.8, 0.35), (0.45, 0.6, 0.3), (0.7, 0.45, 0.25), (0.9, 0.3, 0.2))
JOINT_MAX = math.radians(95.0)        # no joint turns further than this


def reach_down(mouths, pivots, axis, up, target: float, forward=None,
               ahead_of: float | None = None) -> tuple[tuple, float, float]:
    """(shares, angle, height): the first profile of PROFILES (shares for the pivots: the base of the neck, the neck,
    the head; a chain without a base drops the first) whose bend brings the lowest of `mouths` to `target` with no
    joint past JOINT_MAX, else the one that comes lowest; with `forward`, only bends that keep the muzzle ahead of
    `ahead_of` along it (the front hooves: a horse grazes in front of them, not between them) unless none does."""
    best = kept = None
    points = [tuple(p) for p in mouths]
    for profile in PROFILES:
        shares = profile[-len(pivots):] if len(pivots) < 3 else profile
        chain = list(zip(pivots, shares))
        angle, height = solve(points, chain, axis, up, target, JOINT_MAX / max(shares))
        low = min((muzzle_at(p, chain, axis, angle) for p in points), key=lambda q: _dot(q, up))
        ahead = forward is None or _dot(low, forward) >= (_dot(pivots[0], forward) if ahead_of is None else ahead_of)
        if ahead and height <= target + 1e-6:
            return shares, angle, height
        if ahead and (kept is None or height < kept[2]):
            kept = (shares, angle, height)
        if best is None or height < best[2]:
            best = (shares, angle, height)
    return kept or best
