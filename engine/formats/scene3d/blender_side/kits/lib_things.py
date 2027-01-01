"""
Small things, space and plain shapes of the object library (pure Python): a ball, a cardboard box, a book, an
apple, a fruit, a planet with rings or bands, a moon, a glowing star; a sphere, a cylinder, a cone, a pyramid, a
torus; and the "primitive" an unknown name becomes (a rounded block in its colour).
"""

from __future__ import annotations

import math

from .lib_parts import Part, tint
from .meshes import box, cylinder, ellipsoid, lathe, merge, prism, sphere, torus, tube


def ball(size, color, material, rng, **_):
    w, d, h = size
    return [Part("ball", sphere(w / 2, (0, 0, h / 2), 16, 24), material if material != "plastic" else "rubber",
                 color, shade={"pattern": True})]


def cardboard_box(size, color, material, rng, **_):
    w, d, h = size
    tape = box(w * 0.2, d + 0.002, 0.003, (0, 0, h - 0.001))
    return [Part("box", box(w, d, h, (0, 0, h / 2)), material, color, smooth=False, bevel=min(0.008, w * 0.02)),
            Part("tape", tape, "plastic", tint(color, 1.3), smooth=False)]


def book(size, color, material, rng, **_):
    w, d, h = size
    cover = 0.003
    return [Part("cover", merge(box(w, d, cover, (0, 0, cover / 2)), box(w, d, cover, (0, 0, h - cover / 2)),
                                box(0.006, d, h, (-w / 2 + 0.003, 0, h / 2))), "paper", color, smooth=False),
            Part("pages", box(w - 0.008, d - 0.006, h - 2 * cover, (0.002, 0, h / 2)), "paper", (0.85, 0.82, 0.72),
                 smooth=False)]


def apple(size, color, material, rng, **_):
    w, d, h = size
    body = lathe([(0.0, h * 0.05), (w * 0.3, 0.0), (w * 0.48, h * 0.35), (w * 0.47, h * 0.7), (w * 0.3, h * 0.88),
                  (0.0, h * 0.8)], 20, cap_bottom=False, cap_top=False)
    stem = tube((0, 0, h * 0.8), (w * 0.03, 0, h), w * 0.03, 5)
    return [Part("apple", body, "plastic", color, subsurf=1, shade={"glossy": True}),
            Part("stem", stem, "bark", (0.15, 0.08, 0.03))]


def fruit(size, color, material, rng, **_):
    w, d, h = size
    return [Part("fruit", sphere(w / 2, (0, 0, h / 2), 12, 18), "plastic", color, shade={"peel": True})]


def planet(size, color, material, rng, **_):
    w, d, h = size
    r = h / 2
    parts = [Part("planet", sphere(r, (0, 0, r), 24, 36), "stone", color, shade={"bands": True})]
    return parts


def moon(size, color, material, rng, **_):
    w, d, h = size
    return [Part("moon", sphere(h / 2, (0, 0, h / 2), 24, 36), "stone", color, shade={"craters": True})]


def star(size, color, material, rng, **_):
    w, d, h = size
    return [Part("star", sphere(h / 2, (0, 0, h / 2), 16, 24), "emissive", color, role="bulb",
                 shade={"strength": 25.0})]


def shape_sphere(size, color, material, rng, **_):
    w, d, h = size
    return [Part("sphere", ellipsoid(w / 2, d / 2, h / 2, (0, 0, h / 2), 16, 24), material, color)]


def shape_cylinder(size, color, material, rng, **_):
    w, d, h = size
    mesh = cylinder(w / 2, h, segments=32)
    return [Part("cylinder", ([(x, y * d / w, z) for x, y, z in mesh[0]], mesh[1]), material, color,
                 bevel=min(0.01, w * 0.03))]


def shape_cone(size, color, material, rng, **_):
    w, d, h = size
    return [Part("cone", lathe([(0.0, 0.0), (w / 2, 0.0), (0.0, h)], 32, cap_bottom=False, cap_top=False,
                               sy=d / w), material, color)]


def shape_pyramid(size, color, material, rng, **_):
    w, d, h = size
    verts = [(-w / 2, -d / 2, 0), (w / 2, -d / 2, 0), (w / 2, d / 2, 0), (-w / 2, d / 2, 0), (0, 0, h)]
    faces = [(3, 2, 1, 0), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)]
    return [Part("pyramid", (verts, faces), material, color, smooth=False)]


def shape_torus(size, color, material, rng, **_):
    w, d, h = size
    minor = h / 2
    return [Part("torus", torus(w / 2 - minor, minor, (0, 0, h / 2), 40, 16), material, color)]


def primitive(size, color, material, rng, **_):
    w, d, h = size
    return [Part("shape", box(w, d, h, (0, 0, h / 2)), material, color, smooth=False,
                 bevel=min(0.04, 0.12 * min(w, d, h)))]


BUILDERS = {"ball": ball, "box": cardboard_box, "book": book, "apple": apple, "fruit": fruit, "planet": planet,
            "moon": moon, "star": star, "sphere": shape_sphere, "cylinder": shape_cylinder, "cone": shape_cone,
            "pyramid": shape_pyramid, "torus": shape_torus, "primitive": primitive}

_unused = (math, prism)
