"""
The contract of the object library's builders (pure Python, no bpy): a builder makes an object of exactly the size it
is given as a list of Parts, origin at the bottom centre, front towards -Y or forward along +X (layout.forward_deg).

    def build(size, color, material, rng) -> list[Part]

A Part is a mesh, its material (materials.py kind + colour), its finish (smooth shading, subdivision, bevel) and,
for parts that move, its pivot and its animation:

    anim = {"kind": "swing", "axis": 0|1|2, "deg": amplitude, "hz": beats a second, "phase": radians,
            "when": "always" | "moving"}            a tail that wags, wings that flap, legs that walk
    anim = {"kind": "spin", "axis": 0|1|2, "per_m": turns per metre travelled}   wheels
    anim = {"kind": "wave", "hz", "when", "busy"}  two shape keys "wave_sin" / "wave_cos" keyed cos and -sin of the
            swimming phase: a travelling wave down a fish's body (lib_fish.py)
    role:  "water" (inside a container), "bulb" (a light is put at its centre), "flame" (a candle's flicker)

The objects kit (objects.py) realises the parts in Blender; tests check every builder against its size with no
Blender at all (tests/unit/formats/scene3d/test_composer_library.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .meshes import Mesh, Vec, bounds, merge


@dataclass
class Part:
    name: str
    mesh: Mesh
    material: str
    color: tuple
    smooth: bool = True
    subsurf: int = 0
    bevel: float = 0.0
    pivot: Vec = (0.0, 0.0, 0.0)
    anim: dict | None = None
    role: str = ""
    shade: dict = field(default_factory=dict)            # extra material settings (emission strength, roughness)
    keys: dict = field(default_factory=dict)             # shape keys: name -> moved vertices (anim kind "wave")
    attrs: dict = field(default_factory=dict)            # per-vertex float attributes the material reads (fin_u)
    weights: dict = field(default_factory=dict)          # skin weights {bone: [weight per vertex]} (rigged animals)


def tint(color, factor: float) -> tuple:
    """A colour made darker (< 1) or lighter (> 1), kept in 0..1."""
    return tuple(max(0.0, min(1.0, c * factor)) for c in color[:3])


def mix(a, b, t: float) -> tuple:
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def parts_bounds(parts: list[Part]) -> tuple[Vec, Vec]:
    return bounds(merge(*[p.mesh for p in parts if p.mesh[0]]))


BLACK = (0.01, 0.01, 0.012)
WHITE = (0.8, 0.8, 0.78)
METAL = (0.6, 0.6, 0.62)
DARK_METAL = (0.08, 0.08, 0.09)
WOOD = (0.25, 0.12, 0.05)
LEAF = (0.05, 0.22, 0.04)
BARK = (0.12, 0.07, 0.035)
