"""
Every procedural builder of the object library by key (pure Python), and the one call the objects kit makes:

    parts = build_parts(key, size, color, material, seed, inner=None, water=0.0, variant=None)

The parts come back fitted to exactly `size` (origin at the bottom centre): a builder may overshoot a little (a
roof's overhang, a tail), and the normaliser scales every part and pivot so the whole object is the size the layout
placed. An unknown key builds the primitive, so a plan from a newer engine never breaks an older Blender side. A
variant (a double tail, blue fins, spots: lib_variants.py) is made on the builder's parts; none keeps their look.
"""

from __future__ import annotations

import random

from . import lib_animals, lib_furniture, lib_glass, lib_nature, lib_quadrupeds, lib_things, lib_variants, lib_vehicles
from .lib_parts import Part, parts_bounds

BUILDERS = {**lib_glass.BUILDERS, **lib_furniture.BUILDERS, **lib_animals.BUILDERS, **lib_nature.BUILDERS,
            **lib_vehicles.BUILDERS, **lib_things.BUILDERS, **lib_quadrupeds.BUILDERS}


def normalise(parts: list[Part], size) -> list[Part]:
    """Parts scaled per axis and moved so their union is exactly `size`, bottom centre at the origin."""
    (x0, y0, z0), (x1, y1, z1) = parts_bounds(parts)
    sx = size[0] / max(1e-9, x1 - x0)
    sy = size[1] / max(1e-9, y1 - y0)
    sz = size[2] / max(1e-9, z1 - z0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2

    def move(point):
        return ((point[0] - cx) * sx, (point[1] - cy) * sy, (point[2] - z0) * sz)

    for part in parts:
        part.mesh = ([move(v) for v in part.mesh[0]], part.mesh[1])
        part.pivot = move(part.pivot)
        part.keys = {name: [move(v) for v in points] for name, points in part.keys.items()}
    return parts


def build_parts(key: str, size, color, material: str, seed: int, inner=None, water: float = 0.0,
                variant: dict | None = None) -> list[Part]:
    builder = BUILDERS.get(key, BUILDERS["primitive"])
    rng = random.Random(f"{seed}:{key}")
    size = tuple(max(1e-4, float(v)) for v in size)
    parts = builder(size, tuple(color), material, rng, inner=inner, water=water)
    parts = lib_variants.apply(key, parts, variant, size, tuple(color), material)
    return lib_variants.finish(normalise([p for p in parts if p.mesh[0]], size))
