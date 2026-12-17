"""
Furniture of the object library (pure Python): tables, chairs, an armchair, a sofa, a bed, a bookshelf with books, a
cabinet, a rug, a floor lamp and a table lamp (a "bulb" part: the objects kit puts a light in it), a television, an
upright piano, a painting and a wall clock. Fronts face -Y; sizes are exact (lib_parts contract); edges bevelled.
"""

from __future__ import annotations

import math

from .lib_parts import BLACK, METAL, WHITE, Part, mix, tint
from .meshes import box, cylinder, lathe, merge, torus, turned_x


def _legs(w, d, h, inset, thick, round_legs=False):
    out = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = sx * (w / 2 - inset), sy * (d / 2 - inset)
            out.append(cylinder(thick / 2, h, (x, y, 0.0), 12) if round_legs else box(thick, thick, h, (x, y, h / 2)))
    return merge(*out)


def table_round(size, color, material, rng, **_):
    """A round table on one stem; an oval one when its depth is less than its length."""
    w, d, h = size
    top_t = 0.035 * h / 0.75
    oval = min(1.0, d / w)
    top = lathe([(w / 2, 0.0), (w / 2, top_t)], 48, (0, 0, h - top_t), sy=oval)
    stem = cylinder(min(w, d) * 0.045, h - top_t - 0.04, (0, 0, 0.04), 16)
    foot = lathe([(0.0, 0.0), (w * 0.28, 0.0), (w * 0.27, 0.025), (w * 0.08, 0.045), (0.0, 0.045)], 32,
                 cap_bottom=False, cap_top=False, sy=oval)
    return [Part("top", top, material, color, bevel=0.006),
            Part("stem", merge(stem, foot), material, tint(color, 0.8), bevel=0.003)]


def table(size, color, material, rng, **_):
    w, d, h = size
    top_t = 0.04 * h / 0.75
    apron = merge(box(w - 0.16, 0.025, 0.09, (0, -d / 2 + 0.07, h - top_t - 0.045)),
                  box(w - 0.16, 0.025, 0.09, (0, d / 2 - 0.07, h - top_t - 0.045)),
                  box(0.025, d - 0.16, 0.09, (-w / 2 + 0.07, 0, h - top_t - 0.045)),
                  box(0.025, d - 0.16, 0.09, (w / 2 - 0.07, 0, h - top_t - 0.045)))
    return [Part("top", box(w, d, top_t, (0, 0, h - top_t / 2)), material, color, smooth=False, bevel=0.006),
            Part("frame", merge(_legs(w, d, h - top_t, 0.07, 0.06), apron), material, tint(color, 0.85),
                 smooth=False, bevel=0.004)]


def chair(size, color, material, rng, **_):
    w, d, h = size
    seat_z = 0.5 * h
    seat_t = 0.04
    legs = _legs(w, d, seat_z - seat_t, 0.04, 0.04)
    back_legs = merge(box(0.04, 0.04, h - seat_z, (-w / 2 + 0.04, d / 2 - 0.04, seat_z + (h - seat_z) / 2)),
                      box(0.04, 0.04, h - seat_z, (w / 2 - 0.04, d / 2 - 0.04, seat_z + (h - seat_z) / 2)))
    rails = merge(*[box(w - 0.08, 0.025, 0.06, (0, d / 2 - 0.04, z)) for z in (h - 0.05, seat_z + 0.22)])
    return [Part("seat", box(w, d, seat_t, (0, 0, seat_z - seat_t / 2)), material, color, smooth=False, bevel=0.006),
            Part("frame", merge(legs, back_legs, rails), material, tint(color, 0.85), smooth=False, bevel=0.004)]


def _cushioned(w, d, h, seat_z, arm_w, back_t, color, material, cushions=1):
    base_h = seat_z * 0.55
    parts = [Part("base", box(w, d, base_h, (0, 0, 0.06 + base_h / 2)), material, color, smooth=False, bevel=0.03),
             Part("back", box(w - 2 * arm_w, back_t, h - 0.06 - base_h, (0, d / 2 - back_t / 2,
                                                                      0.06 + base_h + (h - 0.06 - base_h) / 2)),
                  material, color, smooth=False, bevel=0.05)]
    arms = merge(box(arm_w, d, seat_z + 0.12, (-w / 2 + arm_w / 2, 0, 0.06 + (seat_z + 0.06) / 2)),
                 box(arm_w, d, seat_z + 0.12, (w / 2 - arm_w / 2, 0, 0.06 + (seat_z + 0.06) / 2)))
    parts.append(Part("arms", arms, material, tint(color, 0.95), smooth=False, bevel=0.05))
    inner_w = (w - 2 * arm_w) / cushions
    seat_h = seat_z - 0.06 - base_h
    cush = [box(inner_w - 0.015, d - back_t - 0.02, seat_h, (-w / 2 + arm_w + inner_w * (k + 0.5), -back_t / 2,
                                                              0.06 + base_h + seat_h / 2)) for k in range(cushions)]
    parts.append(Part("cushions", merge(*cush), material, tint(color, 1.05), smooth=False, bevel=0.045))
    feet = _legs(w, d, 0.06, 0.08, 0.05, round_legs=True)
    parts.append(Part("feet", feet, "wood", (0.08, 0.04, 0.02)))
    return parts


def sofa(size, color, material, rng, **_):
    w, d, h = size
    return _cushioned(w, d, h, 0.52 * h, 0.16 * w / 2.0, 0.2 * d / 0.9, color, material, cushions=3)


def armchair(size, color, material, rng, **_):
    w, d, h = size
    return _cushioned(w, d, h, 0.52 * h, 0.15 * w / 0.85, 0.18 * d / 0.85, color, material, cushions=1)


def bed(size, color, material, rng, **_):
    w, d, h = size
    frame_h = 0.3 * h
    head_h = h
    parts = [Part("frame", merge(box(w - 0.06, d, frame_h, (0.03, 0, frame_h / 2 + 0.05)),
                                 _legs(w, d, 0.05, 0.06, 0.05)), "wood", (0.2, 0.1, 0.05), smooth=False, bevel=0.01),
             Part("headboard", box(0.06, d, head_h, (-w / 2 + 0.03, 0, head_h / 2)), "wood", (0.2, 0.1, 0.05),
                  smooth=False, bevel=0.01),
             Part("mattress", box(w - 0.1, d - 0.04, 0.22 * h / 0.55, (0.03, 0, frame_h + 0.05 + 0.11 * h / 0.55)),
                  "fabric", WHITE, smooth=False, bevel=0.04)]
    top = frame_h + 0.05 + 0.22 * h / 0.55
    parts.append(Part("blanket", box(w * 0.62, d - 0.02, max(0.02, h - top - 0.06),
                                     (w * 0.17, 0, top + max(0.02, h - top - 0.06) / 2)), material, color,
                      smooth=False, bevel=0.03))
    parts.append(Part("pillows", merge(box(0.35, d * 0.4, 0.08, (-w / 2 + 0.3, -d * 0.22, top + 0.04)),
                                       box(0.35, d * 0.4, 0.08, (-w / 2 + 0.3, d * 0.22, top + 0.04))),
                      "fabric", WHITE, smooth=False, bevel=0.035))
    return parts


def shelf(size, color, material, rng, **_):
    w, d, h = size
    t = 0.025
    boards = [box(t, d, h, (-w / 2 + t / 2, 0, h / 2)), box(t, d, h, (w / 2 - t / 2, 0, h / 2)),
              box(w, 0.01, h, (0, d / 2 - 0.005, h / 2))]
    levels = 5
    for k in range(levels + 1):
        z = min(h - t / 2, t / 2 + k * (h - t) / levels)
        boards.append(box(w - 2 * t, d - 0.01, t, (0, -0.005, z)))

    palette = [(0.5, 0.06, 0.04), (0.05, 0.15, 0.4), (0.06, 0.25, 0.1), (0.6, 0.45, 0.1), (0.25, 0.08, 0.3),
               (0.7, 0.68, 0.6)]
    book_parts = {}
    for k in range(levels):
        z0 = t + k * (h - t) / levels
        room = (h - t) / levels - t - 0.02
        x = -w / 2 + t + 0.01
        while x < w / 2 - t - 0.05:
            bw = rng.uniform(0.018, 0.045)
            bh = room * rng.uniform(0.7, 0.95)
            if rng.random() < 0.1:
                x += bw * 2
                continue
            if x + bw > w / 2 - t - 0.01:
                break
            colour = palette[rng.randrange(len(palette))]
            book_parts.setdefault(colour, []).append(box(bw, d * 0.75, bh, (x + bw / 2, -0.02, z0 + bh / 2)))
            x += bw + 0.002
    parts = [Part("boards", merge(*boards), material, color, smooth=False, bevel=0.003)]
    for index, (colour, meshes) in enumerate(sorted(book_parts.items())):
        parts.append(Part(f"books{index}", merge(*meshes), "paper", colour, smooth=False, bevel=0.002))
    return parts


def cabinet(size, color, material, rng, **_):
    w, d, h = size
    doors = merge(box(w / 2 - 0.02, 0.02, h - 0.14, (-w / 4, -d / 2 - 0.0, h / 2 + 0.03)),
                  box(w / 2 - 0.02, 0.02, h - 0.14, (w / 4, -d / 2 - 0.0, h / 2 + 0.03)))
    knobs = merge(cylinder(0.012, 0.025, (-0.04, -d / 2 - 0.01, h / 2 + 0.03), 10),
                  cylinder(0.012, 0.025, (0.04, -d / 2 - 0.01, h / 2 + 0.03), 10))
    knobs = turned_x(knobs, 0.0)
    return [Part("body", box(w, d - 0.02, h - 0.05, (0, 0.01, 0.05 + (h - 0.05) / 2)), material, color,
                 smooth=False, bevel=0.006),
            Part("doors", doors, material, tint(color, 0.95), smooth=False, bevel=0.004),
            Part("knobs", knobs, "metal", METAL),
            Part("feet", _legs(w, d, 0.05, 0.05, 0.04), "wood", (0.05, 0.03, 0.02), smooth=False)]


def rug(size, color, material, rng, **_):
    w, d, h = size
    return [Part("rug", box(w, d, h, (0, 0, h / 2)), "fabric", color, smooth=False, bevel=min(0.005, h * 0.4),
                 shade={"pattern": True})]


def _shade(r_bottom, r_top, height, z0):
    return lathe([(r_bottom, 0.0), (r_top, height), (r_top * 0.97, height), (r_bottom * 0.97, 0.0)], 32,
                 (0.0, 0.0, z0), cap_bottom=False, cap_top=False)


def lamp_floor(size, color, material, rng, **_):
    w, d, h = size
    shade_h = 0.22 * h / 1.6
    base = lathe([(0.0, 0.0), (w * 0.38, 0.0), (w * 0.36, 0.025), (0.0, 0.03)], 32, cap_bottom=False,
                 cap_top=False)
    pole = cylinder(0.012, h - shade_h * 0.6, (0, 0, 0.02), 10)
    shade = _shade(w / 2, w * 0.36, shade_h, h - shade_h)
    bulb = lathe([(0.0, 0.0), (0.03, 0.02), (0.035, 0.05), (0.02, 0.08), (0.0, 0.085)], 12,
                 (0.0, 0.0, h - shade_h * 0.75), cap_bottom=False, cap_top=False)
    return [Part("base", merge(base, pole), "metal", color),
            Part("shade", shade, "fabric", (0.8, 0.72, 0.55), shade={"glow": 0.6}),
            Part("bulb", bulb, "emissive", (1.0, 0.78, 0.5), role="bulb", shade={"strength": 15.0})]


def lamp(size, color, material, rng, **_):
    w, d, h = size
    shade_h = 0.42 * h
    body = lathe([(0.0, 0.0), (w * 0.28, 0.0), (w * 0.3, 0.06 * h), (w * 0.34, 0.25 * h), (w * 0.22, 0.45 * h),
                  (w * 0.08, 0.55 * h), (w * 0.05, 0.62 * h), (0.0, 0.62 * h)], 28, cap_bottom=False, cap_top=False)
    shade = _shade(w / 2, w * 0.34, shade_h, h - shade_h)
    bulb = lathe([(0.0, 0.0), (0.025, 0.02), (0.03, 0.04), (0.0, 0.06)], 12, (0.0, 0.0, h - shade_h * 0.85),
                 cap_bottom=False, cap_top=False)
    return [Part("body", body, material, color),
            Part("shade", shade, "fabric", (0.85, 0.78, 0.62), shade={"glow": 0.6}),
            Part("bulb", bulb, "emissive", (1.0, 0.78, 0.5), role="bulb", shade={"strength": 15.0})]


def tv(size, color, material, rng, **_):
    w, d, h = size
    stand_h = 0.12 * h
    screen = box(w, d * 0.4, h - stand_h, (0, 0, stand_h + (h - stand_h) / 2))
    glass = box(w * 0.97, 0.002, (h - stand_h) * 0.95, (0, -d * 0.2 - 0.001, stand_h + (h - stand_h) / 2))
    stand = merge(box(w * 0.3, d, 0.015, (0, 0, 0.0075)), box(0.05, 0.03, stand_h, (0, 0, stand_h / 2)))
    return [Part("frame", screen, "plastic", BLACK, smooth=False, bevel=0.004),
            Part("screen", glass, "emissive", (0.05, 0.1, 0.2), smooth=False, shade={"strength": 0.6,
                                                                                     "screen": True}),
            Part("stand", stand, "metal", (0.1, 0.1, 0.1), smooth=False)]


def piano(size, color, material, rng, **_):
    w, d, h = size
    body = merge(box(w, d * 0.45, h, (0, d / 2 - d * 0.225, h / 2)),
                 box(w, d, 0.06, (0, 0, 0.72)), box(0.05, d, 0.72, (-w / 2 + 0.025, 0, 0.36)),
                 box(0.05, d, 0.72, (w / 2 - 0.025, 0, 0.36)))
    keys_white = box(w - 0.12, d * 0.3, 0.025, (0, -d / 2 + d * 0.15 + 0.01, 0.76))
    keys_black = merge(*[box(0.012, d * 0.18, 0.012, (-w / 2 + 0.1 + k * (w - 0.2) / 36, -d / 2 + d * 0.2, 0.778))
                         for k in range(36) if k % 7 not in (2, 6)])
    return [Part("body", body, "paint", color, smooth=False, bevel=0.008),
            Part("keys", keys_white, "plastic", (0.85, 0.84, 0.8), smooth=False),
            Part("sharps", keys_black, "plastic", BLACK, smooth=False)]


def painting(size, color, material, rng, **_):
    w, d, h = size
    frame = merge(box(w, d, 0.05, (0, 0, 0.025)), box(w, d, 0.05, (0, 0, h - 0.025)),
                  box(0.05, d, h, (-w / 2 + 0.025, 0, h / 2)), box(0.05, d, h, (w / 2 - 0.025, 0, h / 2)))
    canvas = box(w - 0.1, d * 0.4, h - 0.1, (0, d * 0.1, h / 2))
    return [Part("frame", frame, "metal", color, smooth=False, bevel=0.006),
            Part("canvas", canvas, "paper", mix(color, (0.2, 0.35, 0.5), 0.7), smooth=False,
                 shade={"painting": True})]


def clock(size, color, material, rng, **_):
    w, d, h = size
    r = w / 2
    face = turned_x(cylinder(r * 0.9, d * 0.6, (0, 0, 0), 40), 90.0)
    rim = turned_x(torus(r * 0.93, r * 0.07, (0, 0, 0), 40, 10), 90.0)
    hands = merge(box(0.008, 0.004, r * 0.55, (0, -d * 0.62, r * 0.27)),
                  box(r * 0.75, 0.004, 0.008, (r * 0.37, -d * 0.66, 0)))
    parts = [Part("face", face, "plastic", WHITE), Part("rim", rim, "plastic", color),
             Part("hands", hands, "metal", BLACK, smooth=False)]
    for p in parts:
        verts = [(x, y + d * 0.3, z + h / 2) for x, y, z in p.mesh[0]]
        p.mesh = (verts, p.mesh[1])
    # a little second hand going round
    hand = box(0.004, 0.003, r * 0.8, (0, -d * 0.7 + d * 0.3, h / 2 + r * 0.4))
    parts.append(Part("second", hand, "paint", (0.6, 0.02, 0.02), smooth=False, pivot=(0.0, 0.0, h / 2),
                      anim={"kind": "turn", "axis": 1, "deg": -6.0, "hz": 1.0, "phase": 0.0, "when": "always"}))
    return parts


BUILDERS = {"table_round": table_round, "table": table, "chair": chair, "armchair": armchair, "sofa": sofa,
            "bed": bed, "shelf": shelf, "cabinet": cabinet, "rug": rug, "lamp_floor": lamp_floor, "lamp": lamp,
            "tv": tv, "piano": piano, "painting": painting, "clock": clock}

_ = math
