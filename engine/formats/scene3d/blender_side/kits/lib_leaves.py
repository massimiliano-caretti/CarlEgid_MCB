"""
Thin, curved leaves for the object library's plants (pure Python): a leaf is a ribbon along a bending spine, folded a
little along its midrib, narrowing to a point; water weed is a tuft of long ribbons that sway in a slow travelling
wave (two shape keys, anim kind "wave", as a fish's body: lib_fish.py).

    ribbon(base, heading, length, width, lean, curl, twist, rows) -> (vertices, faces)
    sway_keys(points, base_z, height, amount, waves) -> (sin key, cos key)
    weed(rng, floor_radius, z0, height, count, back) -> Part  a tuft of swaying ribbons behind the fish
"""

from __future__ import annotations

import math

from .lib_parts import Part
from .meshes import merge

WEED = (0.10, 0.36, 0.08)


def ribbon(base, heading: float, length: float, width: float, lean: float = 0.3, curl: float = 0.4,
           twist: float = 0.6, rows: int = 12, pointed: bool = True) -> tuple[list, list]:
    """
    A leaf rising from `base`: it leans towards `heading` (radians, about Z) by `lean` and curls over by `curl`
    (both as fractions of its length), turns `twist` radians about its spine, and is `width` wide at its widest.
    Three vertices across (the edges and the raised midrib), faces wound the same way along the leaf.
    """
    hx, hy = math.cos(heading), math.sin(heading)
    verts, faces = [], []
    for r in range(rows + 1):
        t = r / rows
        # the spine: up, leaning out, then curling over under its own weight
        out = length * (lean * t + curl * t * t * t)
        up = length * (t - 0.45 * curl * t * t * t * t)
        cx, cy, cz = base[0] + hx * out, base[1] + hy * out, base[2] + up
        half = width / 2 * ((1.0 - t ** 3) ** 0.5 if pointed else 1.0) * (0.35 + 0.65 * min(1.0, t * 6))
        angle = heading + math.pi / 2 + twist * t
        ax, ay = math.cos(angle) * half, math.sin(angle) * half
        fold = half * 0.25
        midrib = (cx + hx * fold * 0.3, cy + hy * fold * 0.3, cz + fold)
        verts += [(cx - ax, cy - ay, cz), midrib, (cx + ax, cy + ay, cz)]
    for r in range(rows):
        i = 3 * r
        faces += [(i, i + 1, i + 4, i + 3), (i + 1, i + 2, i + 5, i + 4)]
    return verts, faces


def sway_keys(points, base_z: float, height: float, amount: float, waves: float = 0.5) -> tuple[list, list]:
    """A sway growing with the height above base_z (the roots stay put): the two keys of a travelling wave."""
    k = 2 * math.pi * waves
    sin_key, cos_key = [], []
    for x, y, z in points:
        s = min(1.0, max(0.0, (z - base_z) / max(1e-6, height)))
        a = amount * height * s * s
        sin_key.append((x + a * math.sin(k * s), y + 0.4 * a * math.cos(k * s), z))
        cos_key.append((x + a * math.cos(k * s), y - 0.4 * a * math.sin(k * s), z))
    return sin_key, cos_key


def weed(rng, floor_radius: float, z0: float, height: float, count: int = 7, color=WEED, back=None) -> Part:
    """
    A tuft of water weed (long, thin, curved ribbons) on the far side of a bowl's floor, swaying slowly: `back` is
    the unit (x, y) away from the camera (the container's inner["back"], engine subject.py; +Y when unknown), so the
    weed stands behind the fish and its leaves arch away from the view, never across it.
    """
    bx, by = back or (0.0, 1.0)
    norm = math.hypot(bx, by) or 1.0
    bx, by = bx / norm, by / norm
    along, across = rng.uniform(0.45, 0.6) * floor_radius, rng.uniform(-0.25, 0.25) * floor_radius
    cx, cy = bx * along - by * across, by * along + bx * across
    away = math.atan2(by, bx)
    leaves = []
    for k in range(count):
        a = 2 * math.pi * k / count + rng.uniform(-0.4, 0.4)
        r = rng.uniform(0.0, 0.25) * floor_radius
        base = (cx + math.cos(a) * r, cy + math.sin(a) * r, z0)
        leaves.append(ribbon(base, away + rng.uniform(-1.1, 1.1), height * rng.uniform(0.5, 0.95),
                             max(0.002, floor_radius * 0.08), lean=0.08, curl=rng.uniform(0.08, 0.3),
                             twist=rng.uniform(-1.4, 1.4), rows=14))
    mesh = merge(*leaves)
    sin_key, cos_key = sway_keys(mesh[0], z0, height, 0.12)
    return Part("weed", mesh, "leaf", color, shade={"thin": True}, keys={"wave_sin": sin_key, "wave_cos": cos_key},
                anim={"kind": "wave", "hz": 0.3, "when": "always", "busy": 1.0})
