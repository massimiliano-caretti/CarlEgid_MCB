"""
Animals and the faceless mannequin of the object library (pure Python), stylised and light: fish (goldfish, fish,
shark, dolphin, whale: lib_fish.py, a smooth body bending in a travelling wave, membrane fins), a manta ray that flaps, a turtle, a small bird and a
butterfly that flap, a duck, and four-legged animals (cat, dog, horse, cow, sheep, pig, llama, zebra, rabbit) from one
parametric body whose legs swing and tail wags.
Animals go forward along +X; the mannequin faces -Y (layout.forward_deg). Moving parts carry a pivot and an anim
(lib_parts): "stride" is the metres of one leg cycle, so the objects kit beats them in step with the speed.
"""

from __future__ import annotations

import math

from .lib_fish import FISH_STYLES, build_fish
from .lib_parts import BLACK, WHITE, Part, mix, tint
from .meshes import box, ellipsoid, lathe, merge, moved, prism, sphere, tube, turned_x, turned_y, turned_z


def _eye(x, y, z, r):
    return sphere(r, (x, y, z), 6, 8)


# --------------------------------------------------------------------------------------------------------------------
# fish
# --------------------------------------------------------------------------------------------------------------------

def goldfish(size, color, material, rng, **_):
    return build_fish(size, color, FISH_STYLES["goldfish"])


def fish(size, color, material, rng, **_):
    return build_fish(size, color, FISH_STYLES["fish"])


def shark(size, color, material, rng, **_):
    return build_fish(size, color, FISH_STYLES["shark"])


def dolphin(size, color, material, rng, **_):
    return build_fish(size, color, FISH_STYLES["dolphin"])


def whale(size, color, material, rng, **_):
    return build_fish(size, color, FISH_STYLES["whale"])


def manta_ray(size, color, material, rng, **_):
    """A flat diamond body with a thin tail; its two wings flap slowly about the body's long axis."""
    w, d, h = size
    cz = h / 2
    body = ellipsoid(w * 0.22, d * 0.16, h * 0.45, (w * 0.12, 0.0, cz), 8, 12)
    tail = tube((-w * 0.08, 0.0, cz), (-w / 2, 0.0, cz), h * 0.08, 5, 0.0005)
    parts = [Part("body", merge(body, tail), "skin", color, subsurf=1),
             Part("eyes", merge(_eye(w * 0.3, -d * 0.1, cz + h * 0.2, h * 0.06),
                                _eye(w * 0.3, d * 0.1, cz + h * 0.2, h * 0.06)), "plastic", BLACK)]
    for side in (-1, 1):
        root = (w * 0.12, side * d * 0.1, cz)
        wing = ([root, (w * 0.3, side * d * 0.2, cz), (w * 0.05, side * d / 2, cz + h * 0.1),
                 (-w * 0.1, side * d * 0.2, cz)], [(0, 1, 2, 3), (3, 2, 1, 0)])
        parts.append(Part(f"wing{side}", wing, "skin", tint(color, 0.9), smooth=False, pivot=root,
                          anim={"kind": "swing", "axis": 0, "deg": -side * 22.0, "hz": 0.5, "phase": 0.0,
                                "when": "always"}, shade={"thin": True}))
    return parts


# --------------------------------------------------------------------------------------------------------------------
# birds, a butterfly, a duck, a turtle
# --------------------------------------------------------------------------------------------------------------------

def bird(size, color, material, rng, **_):
    w, d, h = size
    cz = h * 0.55
    body = ellipsoid(w * 0.32, w * 0.16, h * 0.32, (-w * 0.05, 0.0, cz), 8, 12)
    head = sphere(w * 0.13, (w * 0.25, 0.0, cz + h * 0.22), 8, 10)
    beak = turned_y(lathe([(0.0, 0.0), (w * 0.04, 0.0), (0.0, w * 0.12)], 8), 90.0)
    beak = moved(beak, (w * 0.36, 0.0, cz + h * 0.2))
    tail = ([(-w * 0.3, -w * 0.06, cz), (-w * 0.3, w * 0.06, cz), (-w / 2, w * 0.1, cz + h * 0.05),
             (-w / 2, -w * 0.1, cz + h * 0.05)], [(0, 1, 2, 3), (3, 2, 1, 0)])
    parts = [Part("body", merge(body, head), "fur", color, subsurf=1),
             Part("beak", beak, "plastic", (0.6, 0.4, 0.05)),
             Part("tail", tail, "fur", tint(color, 0.8), smooth=False),
             Part("eyes", merge(_eye(w * 0.33, -w * 0.08, cz + h * 0.25, w * 0.02),
                                _eye(w * 0.33, w * 0.08, cz + h * 0.25, w * 0.02)), "plastic", BLACK)]
    for side in (-1, 1):
        root = (0.0, side * w * 0.12, cz + h * 0.12)
        wing = ([root, (-w * 0.15, side * d / 2, cz + h * 0.14), (-w * 0.3, side * d * 0.42, cz + h * 0.12),
                 (-w * 0.18, side * w * 0.12, cz + h * 0.1)], [(0, 1, 2, 3), (3, 2, 1, 0)])
        parts.append(Part(f"wing{side}", wing, "fur", tint(color, 0.85), smooth=False, pivot=root,
                          anim={"kind": "swing", "axis": 0, "deg": -side * 38.0, "hz": 7.0, "phase": 0.0,
                                "when": "moving", "rest": -side * 0.0}))
    legs = merge(tube((0.0, -w * 0.05, cz - h * 0.25), (0.0, -w * 0.05, 0.0), w * 0.012, 5),
                 tube((0.0, w * 0.05, cz - h * 0.25), (0.0, w * 0.05, 0.0), w * 0.012, 5))
    parts.append(Part("legs", legs, "plastic", (0.4, 0.3, 0.1)))
    return parts


def butterfly(size, color, material, rng, **_):
    w, d, h = size
    body = ellipsoid(w * 0.45, w * 0.06, h / 2, (0.0, 0.0, h / 2), 6, 8)
    parts = [Part("body", body, "fur", BLACK)]
    for side in (-1, 1):
        root = (0.0, 0.0, h / 2)
        wing = ([root, (w * 0.5, side * d * 0.3, h / 2), (w * 0.3, side * d / 2, h / 2),
                 (-w * 0.2, side * d * 0.45, h / 2), (-w * 0.5, side * d * 0.2, h / 2)],
                [(0, 1, 2, 3, 4), (4, 3, 2, 1, 0)])
        parts.append(Part(f"wing{side}", wing, "paint", color, smooth=False, pivot=root,
                          anim={"kind": "swing", "axis": 0, "deg": -side * 60.0, "hz": 9.0, "phase": 0.0,
                                "when": "always"}, shade={"thin": True}))
    return parts


def duck(size, color, material, rng, **_):
    w, d, h = size
    body = ellipsoid(w * 0.45, d / 2, h * 0.3, (-w * 0.05, 0.0, h * 0.3), 10, 14)
    neck = tube((w * 0.22, 0.0, h * 0.4), (w * 0.28, 0.0, h * 0.78), w * 0.07, 8)
    head = sphere(w * 0.12, (w * 0.3, 0.0, h * 0.86), 8, 10)
    beak = moved(turned_y(lathe([(0.0, 0.0), (w * 0.05, 0.0), (w * 0.03, w * 0.12), (0.0, w * 0.13)], 8), 90.0),
                 (w * 0.38, 0.0, h * 0.84))
    return [Part("body", merge(body, neck), "fur", color, subsurf=1),
            Part("head", head, "fur", (0.02, 0.18, 0.06), subsurf=1),
            Part("beak", beak, "plastic", (0.85, 0.5, 0.05)),
            Part("eyes", merge(_eye(w * 0.38, -w * 0.07, h * 0.9, w * 0.015),
                               _eye(w * 0.38, w * 0.07, h * 0.9, w * 0.015)), "plastic", BLACK)]


def turtle(size, color, material, rng, **_):
    w, d, h = size
    shell = lathe([(0.0, h * 0.15), (0.48, h * 0.15), (0.45, h * 0.45), (0.3, h * 0.85), (0.0, h)], 20,
                  cap_bottom=True, cap_top=False, sx=w * 0.75, sy=d * 0.95)
    shell = ([(x, y, z) for x, y, z in shell[0]], shell[1])
    head = ellipsoid(w * 0.1, w * 0.07, h * 0.18, (w * 0.4, 0.0, h * 0.3), 6, 10)
    parts = [Part("shell", shell, "stone", tint(color, 0.7), subsurf=1, shade={"pattern": True}),
             Part("head", head, "skin", color, subsurf=1)]
    for k, (sx, sy) in enumerate(((1, -1), (1, 1), (-1, -1), (-1, 1))):
        root = (sx * w * 0.2, sy * d * 0.3, h * 0.2)
        flipper = ellipsoid(w * 0.12, d * 0.2, h * 0.05, (root[0], root[1] + sy * d * 0.15, h * 0.12), 4, 8)
        parts.append(Part(f"flipper{k}", flipper, "skin", color, pivot=root,
                          anim={"kind": "swing", "axis": 0, "deg": 20.0 * sy, "hz": 0.8,
                                "phase": 0.0 if k in (0, 3) else math.pi, "when": "moving", "stride": 0.3}))
    return parts


# --------------------------------------------------------------------------------------------------------------------
# four-legged animals
# --------------------------------------------------------------------------------------------------------------------

QUADRUPEDS = {
    # leg height, body length, body height, head size, neck rise, snout, ears (kind, size), tail (length, up), extras
    "cat": {"leg": 0.42, "body": 0.62, "body_h": 0.34, "head": 0.2, "neck": 0.35, "snout": 0.25,
            "ears": ("pointed", 0.5), "tail": (0.45, 0.7), "stride": 0.35},
    "dog": {"leg": 0.5, "body": 0.62, "body_h": 0.32, "head": 0.2, "neck": 0.45, "snout": 0.6,
            "ears": ("floppy", 0.6), "tail": (0.28, 0.5), "stride": 0.6},
    "horse": {"leg": 0.55, "body": 0.6, "body_h": 0.25, "head": 0.18, "neck": 0.9, "snout": 1.1,
              "ears": ("pointed", 0.35), "tail": (0.35, -0.3), "stride": 1.6},
    "cow": {"leg": 0.48, "body": 0.68, "body_h": 0.38, "head": 0.18, "neck": 0.35, "snout": 0.8,
            "ears": ("side", 0.5), "tail": (0.4, -0.6), "stride": 1.1, "spots": True},
    "sheep": {"leg": 0.42, "body": 0.66, "body_h": 0.5, "head": 0.2, "neck": 0.3, "snout": 0.5,
              "ears": ("side", 0.4), "tail": (0.1, -0.3), "stride": 0.6, "wool": True},
    "pig": {"leg": 0.3, "body": 0.72, "body_h": 0.55, "head": 0.24, "neck": 0.15, "snout": 0.5,
            "ears": ("floppy", 0.5), "tail": (0.08, 0.4), "stride": 0.5},
    "llama": {"leg": 0.42, "body": 0.6, "body_h": 0.22, "head": 0.1, "neck": 2.6, "snout": 0.6,
              "ears": ("pointed", 0.7), "tail": (0.12, 0.2), "stride": 1.0},
    "zebra": {"leg": 0.55, "body": 0.6, "body_h": 0.27, "head": 0.18, "neck": 0.9, "snout": 1.1,
              "ears": ("pointed", 0.45), "tail": (0.35, -0.3), "stride": 1.6, "stripes": True},
    "rabbit": {"leg": 0.25, "body": 0.55, "body_h": 0.5, "head": 0.28, "neck": 0.3, "snout": 0.25,
               "ears": ("long", 1.4), "tail": (0.08, 0.3), "stride": 0.35},
}


def _quadruped(size, color, style):
    w, d, h = size
    leg_h = h * style["leg"]
    body_len = w * style["body"]
    body_h = h * style["body_h"]
    body_cz = leg_h + body_h / 2
    body_x = -w * 0.06
    head_r = h * style["head"]
    neck_rise = head_r * 2.2 * style["neck"]
    head_x = body_x + body_len / 2 + head_r * 0.5
    head_z = min(h - head_r * 1.15, body_cz + body_h * 0.3 + neck_rise)
    fur = "fur" if not style.get("wool") else "fabric"
    body = ellipsoid(body_len / 2, d * 0.42, body_h / 2, (body_x, 0.0, body_cz), 10, 14)
    chest = ellipsoid(body_len * 0.22, d * 0.4, body_h * 0.48, (body_x + body_len * 0.3, 0.0, body_cz + body_h * 0.04),
                      8, 12)
    neck = tube((body_x + body_len * 0.38, 0.0, body_cz + body_h * 0.1), (head_x - head_r * 0.2, 0.0, head_z),
                head_r * 0.55, 10, head_r * 0.45)
    head = sphere(head_r, (head_x, 0.0, head_z), 8, 12)
    snout_len = head_r * style["snout"]
    snout = ellipsoid(max(head_r * 0.35, snout_len / 2 + head_r * 0.2), head_r * 0.5, head_r * 0.45,
                      (head_x + head_r * 0.55 + snout_len * 0.3, 0.0, head_z - head_r * 0.25), 6, 10)
    parts = [Part("body", merge(body, chest, neck), fur, color, subsurf=1,
                  shade={"spots": bool(style.get("spots")), "wool": bool(style.get("wool")),
                         "stripes": bool(style.get("stripes"))}),
             Part("head", merge(head, snout), fur if not style.get("wool") else "fur",
                  color if not style.get("wool") else (0.1, 0.08, 0.07), subsurf=1)]
    nose_x = head_x + head_r * 0.55 + snout_len * 0.3 + max(head_r * 0.35, snout_len / 2 + head_r * 0.2)
    parts.append(Part("nose", sphere(head_r * 0.12, (nose_x - head_r * 0.05, 0.0, head_z - head_r * 0.15), 5, 8),
                      "plastic", BLACK))
    for side in (-1, 1):
        parts.append(Part(f"eye{side}", _eye(head_x + head_r * 0.6, side * head_r * 0.45, head_z + head_r * 0.2,
                                             head_r * 0.13), "plastic", BLACK, shade={"glossy": True}))
        kind, ear = style["ears"]
        base = (head_x - head_r * 0.1, side * head_r * 0.5, head_z + head_r * 0.7)
        if kind == "pointed":
            mesh = tube(base, (base[0] - head_r * 0.05, base[1] + side * head_r * 0.1, base[2] + head_r * ear),
                        head_r * 0.28, 4, 0.0005)
        elif kind == "long":
            mesh = ellipsoid(head_r * 0.18, head_r * 0.1, head_r * ear / 2,
                             (base[0] - head_r * 0.1, base[1], base[2] + head_r * ear / 2), 6, 8)
        elif kind == "floppy":
            mesh = ellipsoid(head_r * 0.2, head_r * 0.1, head_r * ear / 2,
                             (base[0], base[1] + side * head_r * 0.35, base[2] - head_r * ear * 0.45), 6, 8)
        else:
            mesh = ellipsoid(head_r * 0.15, head_r * ear * 0.6, head_r * 0.08,
                             (base[0], base[1] + side * head_r * ear * 0.5, base[2] - head_r * 0.3), 6, 8)
        parts.append(Part(f"ear{side}", mesh, fur, tint(color, 0.9), subsurf=0))
    leg_r = max(0.006, min(d * 0.16, h * 0.065))
    for k, (front, side) in enumerate(((1, -1), (1, 1), (-1, -1), (-1, 1))):
        hip = (body_x + front * body_len * 0.34, side * d * 0.24, leg_h + body_h * 0.2)
        leg = tube(hip, (hip[0], hip[1], leg_h * 0.06), leg_r, 8, leg_r * 0.8)
        paw = ellipsoid(leg_r * 1.4, leg_r * 1.1, leg_r * 0.7, (hip[0] + leg_r * 0.3, hip[1], leg_r * 0.7), 4, 8)
        phase = 0.0 if k in (0, 3) else math.pi
        parts.append(Part(f"leg{k}", merge(leg, paw), fur, tint(color, 0.95), pivot=hip,
                          anim={"kind": "swing", "axis": 1, "deg": 26.0, "hz": 1.5, "phase": phase,
                                "when": "moving", "stride": style["stride"] * w}))
    length, up = style["tail"]
    if length > 0:
        root = (body_x - body_len / 2 + body_len * 0.04, 0.0, body_cz + body_h * 0.2)
        tip = (root[0] - w * length * 0.7, 0.0, root[2] + h * length * up)
        tip = (max(-w / 2, tip[0]), 0.0, max(leg_h * 0.3, min(h, tip[2])))
        tail = tube(root, tip, leg_r * (0.9 if not style.get("wool") else 1.6), 8, leg_r * 0.5)
        parts.append(Part("tail", tail, fur, tint(color, 0.9), pivot=root,
                          anim={"kind": "swing", "axis": 2, "deg": 18.0, "hz": 1.1, "phase": 0.0,
                                "when": "always"}))
    return parts


def _quad(name):
    def build(size, color, material, rng, **_):
        return _quadruped(size, color, QUADRUPEDS[name])
    build.__name__ = name
    return build


# --------------------------------------------------------------------------------------------------------------------
# the mannequin: a faceless wooden figure (never anyone)
# --------------------------------------------------------------------------------------------------------------------

def mannequin(size, color, material, rng, **_):
    w, d, h = size
    k = h / 1.75
    hip_z, shoulder_z = 0.92 * k, 1.42 * k
    parts = [Part("torso", merge(ellipsoid(0.15 * k, 0.1 * k, 0.24 * k, (0, 0, 1.22 * k), 8, 12),
                                 ellipsoid(0.14 * k, 0.1 * k, 0.1 * k, (0, 0, hip_z + 0.02 * k), 6, 10),
                                 tube((0, 0, 1.44 * k), (0, 0, 1.53 * k), 0.04 * k, 8)), "wood", color, subsurf=1),
             Part("head", ellipsoid(0.085 * k, 0.1 * k, 0.12 * k, (0, -0.005 * k, 1.63 * k), 8, 12), "wood", color,
                  subsurf=1)]
    for side in (-1, 1):
        hip = (side * 0.085 * k, 0.0, hip_z)
        leg = merge(tube(hip, (side * 0.09 * k, 0.0, 0.5 * k), 0.06 * k, 8, 0.045 * k),
                    sphere(0.045 * k, (side * 0.09 * k, 0.0, 0.5 * k), 5, 8),
                    tube((side * 0.09 * k, 0.0, 0.5 * k), (side * 0.09 * k, 0.01 * k, 0.07 * k), 0.045 * k, 8,
                         0.035 * k),
                    ellipsoid(0.045 * k, 0.11 * k, 0.035 * k, (side * 0.09 * k, -0.06 * k, 0.035 * k), 4, 8))
        parts.append(Part(f"leg{side}", leg, "wood", color, pivot=hip,
                          anim={"kind": "swing", "axis": 0, "deg": 24.0, "hz": 1.0,
                                "phase": 0.0 if side > 0 else math.pi, "when": "moving", "stride": 1.3 * k}))
        shoulder = (side * 0.19 * k, 0.0, shoulder_z)
        arm = merge(sphere(0.045 * k, shoulder, 5, 8),
                    tube(shoulder, (side * 0.23 * k, 0.0, 1.13 * k), 0.04 * k, 8, 0.033 * k),
                    tube((side * 0.23 * k, 0.0, 1.13 * k), (side * 0.25 * k, -0.02 * k, 0.86 * k), 0.032 * k, 8,
                         0.026 * k),
                    ellipsoid(0.03 * k, 0.02 * k, 0.06 * k, (side * 0.25 * k, -0.025 * k, 0.8 * k), 4, 8))
        parts.append(Part(f"arm{side}", arm, "wood", color, pivot=shoulder,
                          anim={"kind": "swing", "axis": 0, "deg": 18.0, "hz": 1.0,
                                "phase": math.pi if side > 0 else 0.0, "when": "moving", "stride": 1.3 * k}))
    return parts


BUILDERS = {"goldfish": goldfish, "fish": fish, "shark": shark, "dolphin": dolphin, "whale": whale,
            "manta_ray": manta_ray, "bird": bird,
            "butterfly": butterfly, "duck": duck, "turtle": turtle, "mannequin": mannequin,
            **{name: _quad(name) for name in QUADRUPEDS}}

_unused = (box, prism, turned_x, turned_z, mix, WHITE)
