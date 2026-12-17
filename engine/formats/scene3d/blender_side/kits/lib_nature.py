"""
Nature in the object library (pure Python): a broad-leaved tree, a pine, a palm, a bush, a potted plant, a flower,
a rock (seeded, every one different), a grass tuft, a mushroom and a cloud. Canopies are clusters of lumpy blobs
(subdivided in Blender), so they read as foliage at any distance without thousands of leaves.
"""

from __future__ import annotations

import math

from .lib_parts import BARK, Part, mix, tint
from .meshes import cylinder, ellipsoid, lathe, merge, moved, sphere, tube


def _lumpy(mesh, rng, amount: float, centre):
    """Every vertex pushed in or out along its direction from `centre` by up to `amount` (a seeded lumpy blob)."""
    cx, cy, cz = centre
    out = []
    phases = [rng.uniform(0, 6.283) for _ in range(6)]
    for x, y, z in mesh[0]:
        dx, dy, dz = x - cx, y - cy, z - cz
        n = math.sqrt(dx * dx + dy * dy + dz * dz) or 1e-9
        bump = (math.sin(dx / n * 3.1 + phases[0]) * math.sin(dy / n * 2.7 + phases[1]) * 0.6
                + math.sin(dz / n * 4.3 + phases[2]) * 0.4)
        k = 1.0 + amount * bump
        out.append((cx + dx * k, cy + dy * k, cz + dz * k))
    return out, mesh[1]


def _canopy(rng, centre, radii, blobs, amount=0.12):
    cx, cy, cz = centre
    rx, ry, rz = radii
    meshes = [_lumpy(ellipsoid(rx * 0.75, ry * 0.75, rz * 0.75, centre, 8, 12), rng, amount, centre)]
    for _ in range(blobs):
        a = rng.uniform(0, 2 * math.pi)
        e = rng.uniform(-0.4, 0.7)
        r = rng.uniform(0.35, 0.5)
        p = (cx + math.cos(a) * rx * 0.5 * math.cos(e), cy + math.sin(a) * ry * 0.5 * math.cos(e),
             cz + rz * 0.45 * math.sin(e))
        meshes.append(_lumpy(ellipsoid(rx * r, ry * r, rz * r, p, 6, 10), rng, amount, p))
    return merge(*meshes)


def tree(size, color, material, rng, **_):
    w, d, h = size
    trunk_h = h * 0.45
    trunk = merge(tube((0, 0, 0), (0, 0, trunk_h + h * 0.15), w * 0.045, 10, w * 0.03),
                  tube((0, 0, trunk_h * 0.8), (w * 0.15, w * 0.05, trunk_h + h * 0.2), w * 0.02, 8, w * 0.012),
                  tube((0, 0, trunk_h * 0.9), (-w * 0.12, -w * 0.08, trunk_h + h * 0.18), w * 0.02, 8, w * 0.012))
    canopy = _canopy(rng, (0, 0, h * 0.66), (w / 2, d / 2, h * 0.34), 7)
    return [Part("trunk", trunk, "bark", BARK), Part("canopy", canopy, "leaf", color, subsurf=1)]


def pine(size, color, material, rng, **_):
    w, d, h = size
    trunk = tube((0, 0, 0), (0, 0, h * 0.95), w * 0.05, 8, w * 0.015)
    tiers = []
    for k in range(5):
        z0 = h * (0.15 + 0.16 * k)
        r = w / 2 * (1.0 - 0.17 * k)
        tiers.append(_lumpy(lathe([(0.0, 0.0), (r, 0.02 * h), (r * 0.85, 0.05 * h), (0.0, h * 0.3)], 14, (0, 0, z0),
                                  cap_bottom=False, cap_top=False), rng, 0.05, (0, 0, z0)))
    top = lathe([(0.0, 0.0), (w * 0.12, 0.0), (0.0, h * 0.2)], 10, (0, 0, h * 0.8), cap_bottom=True, cap_top=False)
    return [Part("trunk", trunk, "bark", BARK), Part("needles", merge(*tiers, top), "leaf", tint(color, 0.7))]


def palm(size, color, material, rng, **_):
    w, d, h = size
    points = [(w * 0.12 * math.sin(t * 1.4), 0.0, h * 0.85 * t) for t in [k / 8 for k in range(9)]]
    trunk = merge(*[tube(a, b, w * 0.035 * (1.1 - 0.3 * i / 8), 8, w * 0.035 * (1.1 - 0.3 * (i + 1) / 8))
                    for i, (a, b) in enumerate(zip(points, points[1:]))])
    top = points[-1]
    fronds = []
    for k in range(9):
        a = 2 * math.pi * k / 9 + rng.uniform(-0.2, 0.2)
        leaf = []
        for j in range(7):
            t = j / 6
            reach = w / 2 * t
            droop = h * 0.15 * t * t
            width = w * 0.06 * math.sin(math.pi * min(1.0, t * 1.1 + 0.05))
            cx, cy = top[0] + math.cos(a) * reach, top[1] + math.sin(a) * reach
            leaf.append(((cx - math.sin(a) * width, cy + math.cos(a) * width, top[2] + h * 0.05 - droop),
                         (cx + math.sin(a) * width, cy - math.cos(a) * width, top[2] + h * 0.05 - droop)))
        verts = [p for pair in leaf for p in pair]
        faces = [(2 * j, 2 * j + 1, 2 * j + 3, 2 * j + 2) for j in range(6)]
        faces += [tuple(reversed(f)) for f in faces]
        fronds.append((verts, faces))
    crown = sphere(w * 0.05, top, 5, 8)
    return [Part("trunk", merge(trunk, crown), "bark", (0.3, 0.22, 0.13)),
            Part("fronds", merge(*fronds), "leaf", color, smooth=False, shade={"thin": True})]


def bush(size, color, material, rng, **_):
    w, d, h = size
    return [Part("bush", _canopy(rng, (0, 0, h / 2), (w / 2, d / 2, h / 2), 6, 0.15), "leaf", color, subsurf=1)]


def plant(size, color, material, rng, **_):
    w, d, h = size
    pot_h = h * 0.32
    pot = lathe([(0.0, 0.0), (w * 0.3, 0.0), (w * 0.38, pot_h), (w * 0.36, pot_h), (w * 0.33, pot_h * 0.9),
                 (0.0, pot_h * 0.9)], 24, cap_bottom=False, cap_top=False)
    leaves = []
    for k in range(9):
        a = 2 * math.pi * k / 9 + rng.uniform(-0.3, 0.3)
        tilt = rng.uniform(0.35, 0.8)
        length = (h - pot_h) * rng.uniform(0.8, 1.0)
        tip = (math.cos(a) * w * 0.45 * tilt, math.sin(a) * d * 0.45 * tilt, pot_h + length)
        mid = (tip[0] * 0.5, tip[1] * 0.5, pot_h + length * 0.6)
        leaves.append(ellipsoid(w * 0.06, w * 0.06, length / 2, mid, 4, 8))
        leaves[-1] = _toward(leaves[-1], mid, tip)
    return [Part("pot", pot, "ceramic", (0.55, 0.25, 0.12)),
            Part("leaves", merge(*leaves), "leaf", color, subsurf=1)]


def _toward(mesh, centre, tip):
    """An upright ellipsoid leaned so its top points at tip (a small shear, enough for leaves)."""
    cx, cy, cz = centre
    dx, dy, dz = tip[0] - cx, tip[1] - cy, tip[2] - cz
    return [(x + (z - cz) / max(1e-6, dz) * dx, y + (z - cz) / max(1e-6, dz) * dy, z) for x, y, z in mesh[0]], mesh[1]


def flower(size, color, material, rng, **_):
    w, d, h = size
    head_z = h * 0.86
    stem = tube((0, 0, 0), (0, 0, head_z), w * 0.04, 6, w * 0.03)
    leaf = _toward(ellipsoid(w * 0.12, w * 0.05, h * 0.1, (w * 0.12, 0, h * 0.35), 4, 6), (w * 0.12, 0, h * 0.35),
                   (w * 0.35, 0, h * 0.5))
    petals = []
    for k in range(6):
        a = 2 * math.pi * k / 6
        petals.append(ellipsoid(w * 0.2, w * 0.12, h * 0.04, (math.cos(a) * w * 0.28, math.sin(a) * w * 0.28,
                                                                head_z + h * 0.06), 4, 8))
    centre = sphere(w * 0.13, (0, 0, head_z + h * 0.07), 5, 8)
    return [Part("stem", merge(stem, leaf), "leaf", (0.08, 0.3, 0.06)),
            Part("petals", merge(*petals), "fabric", color, shade={"petal": True}),
            Part("heart", centre, "fabric", (0.75, 0.55, 0.05))]


def rock(size, color, material, rng, **_):
    w, d, h = size
    blob = _lumpy(ellipsoid(w / 2, d / 2, h / 2, (0, 0, h / 2), 8, 12), rng, 0.18, (0, 0, h / 2))
    flat = [(x, y, max(0.0, z)) for x, y, z in blob[0]]
    return [Part("rock", (flat, blob[1]), "stone", color, subsurf=1, shade={"rough": 0.8})]


def grass(size, color, material, rng, **_):
    w, d, h = size
    blades = []
    for _k in range(14):
        a = rng.uniform(0, 2 * math.pi)
        r = rng.uniform(0.0, w * 0.25)
        base = (math.cos(a) * r, math.sin(a) * r, 0.0)
        tip = (base[0] + math.cos(a) * w * 0.25, base[1] + math.sin(a) * d * 0.25, h * rng.uniform(0.6, 1.0))
        blades.append(tube(base, tip, w * 0.02, 3, 0.0004))
    return [Part("blades", merge(*blades), "leaf", color, smooth=False)]


def mushroom(size, color, material, rng, **_):
    w, d, h = size
    stem = cylinder(w * 0.15, h * 0.6, segments=12, top_radius=w * 0.12)
    cap = lathe([(0.0, h * 0.5), (w / 2, h * 0.55), (w * 0.45, h * 0.72), (w * 0.3, h * 0.9), (0.0, h)], 20,
                cap_bottom=True, cap_top=False)
    dots = merge(*[sphere(w * 0.05, (math.cos(a) * w * 0.28, math.sin(a) * w * 0.28, h * 0.8), 4, 6)
                   for a in (0.3, 1.6, 2.9, 4.2, 5.4)])
    return [Part("stem", stem, "ceramic", (0.85, 0.82, 0.72)), Part("cap", cap, "plastic", color),
            Part("dots", dots, "plastic", (0.9, 0.9, 0.88))]


def cloud(size, color, material, rng, **_):
    w, d, h = size
    blobs = []
    for _k in range(7):
        r = rng.uniform(0.25, 0.4)
        p = (rng.uniform(-w * 0.3, w * 0.3), rng.uniform(-d * 0.2, d * 0.2), h * rng.uniform(0.35, 0.6))
        blobs.append(ellipsoid(w * r * 0.6, d * r, h * r, p, 6, 10))
    return [Part("cloud", merge(*blobs), "cloud", color, subsurf=1)]


BUILDERS = {"tree": tree, "pine": pine, "palm": palm, "bush": bush, "plant": plant, "flower": flower,
            "rock": rock, "grass": grass, "mushroom": mushroom, "cloud": cloud}

_unused = (mix, moved)
