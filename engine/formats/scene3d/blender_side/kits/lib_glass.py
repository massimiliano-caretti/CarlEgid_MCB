"""
Glass and containers of the object library (pure Python): a round fish bowl with water, gravel and a little weed, a
fish tank, a vase, a drinking glass, a bottle, a jar, a cup, a bowl, a plate and a candle. The glass has a real wall
(outer and inner surfaces) so light refracts through it in Cycles and EEVEE; the water is its own body, a hair inside
the glass, its surface the meniscus. The inner sizes follow library.ITEMS (inner, water), which the plan passes as
"inner" so the fish swim exactly inside. Water reads as water: a faint blue-green body, a surface just under the rim
that catches the light (a little reflective, slightly tinted) and a bright meniscus line where it meets the glass
(_surface); a vase, a glass, a jar or a bowl asked "with water" (or holding a swimmer) is filled the same way.
"""

from __future__ import annotations

import math

from .lib_leaves import weed
from .lib_parts import Part, tint
from .meshes import box, cylinder, lathe, merge, moved, tube

WALL = 0.004               # glass thickness (m), scaled down for small things
WATER = (0.74, 0.92, 0.88)  # the water's faint blue-green (a transmission tint: the fish stays in plain view)


def _waterline(top: float, height: float) -> dict:
    """The glass's shade for EEVEE, which draws the water on the glass (materials._glass_with_water); {} when dry."""
    return {"waterline": round(top, 5), "band": round(max(0.0012, 0.008 * height), 5)} if top > 0 else {}


def _surface(radius: float, top: float, sy: float = 1.0, opaque: bool = False) -> list:
    """The water's surface (a disc a hair above the body's top) and its meniscus against the glass, so the waterline
    is readable in EEVEE as well as in Cycles; in an opaque vessel, seen only from above, the disc is a clear
    reflecting sheet (shade "sheet": what swims below stays in view)."""
    lift = 0.0004
    rise = max(0.0015, 0.012 * radius)
    disc = lathe([(0.0, top + lift), (radius - 0.0005, top + lift)], 40, cap_bottom=False, cap_top=False, sy=sy)
    rim = lathe([(radius - max(0.003, 0.05 * radius), top + lift), (radius - 0.0004, top + lift + rise)], 40,
                cap_bottom=False, cap_top=False, sy=sy)
    return [Part("surface", disc, "water", WATER, shade={"surface": True, **({"sheet": True} if opaque else {})}),
            Part("meniscus", rim, "water", WATER, shade={"meniscus": True})]


def _bowl_profile(radius: float, centre_z: float, height: float, wall: float, steps: int = 18):
    """(outer profile bottom->top, inner profile top->bottom) of a sphere cut flat at z=0 and open at z=height."""
    def ring(r, z_from, z_to):
        points = []
        a0 = math.asin(max(-1.0, min(1.0, (z_from - centre_z) / r)))
        a1 = math.asin(max(-1.0, min(1.0, (z_to - centre_z) / r)))
        for k in range(steps + 1):
            a = a0 + (a1 - a0) * k / steps
            points.append((r * math.cos(a), centre_z + r * math.sin(a)))
        return points
    outer = [(0.0, 0.0)] + ring(radius, 0.0, height)
    inner = list(reversed(ring(radius - wall, wall, height)))
    return outer, inner


def fishbowl(size, color, material, rng, inner=None, water=0.8):
    w, _d, h = size
    radius = w / 2
    centre_z = float(inner["centre"][2]) if inner and inner.get("shape") == "sphere" else 0.52 * h
    wall = min(WALL, 0.02 * w)
    outer, in_profile = _bowl_profile(radius, centre_z, h, wall)
    # a rounded lip where the glass is cut: the rim catches the light and shows the glass's thickness
    lip_r = wall * 0.75
    mid = (outer[-1][0] + in_profile[0][0]) / 2
    lip = [(mid + lip_r * math.cos(a), h - lip_r * 0.4 + lip_r * math.sin(a))
           for a in (math.radians(v) for v in (0, 50, 90, 130, 180))]
    glass = lathe(outer + lip + in_profile[1:] + [(0.0, wall)], 48, cap_bottom=False, cap_top=False)
    parts = [Part("glass", glass, "glass", color, subsurf=0, shade=_waterline(water * h, h))]
    if water:
        top = water * h
        inside = radius - wall - 0.0006
        w_outer, _ = _bowl_profile(inside, centre_z, top, 0.0)
        # the surface: flat, rising a hair where it meets the glass (the meniscus), so its edge catches the light
        edge_r = w_outer[-1][0]
        surface = [(edge_r * 0.96, top - 0.0012), (edge_r * 0.85, top - 0.0016), (edge_r * 0.5, top - 0.0017),
                   (0.0, top - 0.0017)]
        body = lathe([(0.0, wall + 0.0006)] + [(r, max(z, wall + 0.0006)) for r, z in w_outer[1:]] + surface,
                     48, cap_bottom=False, cap_top=False)
        parts.append(Part("water", body, "water", WATER, role="water"))
        # EEVEE draws the waterline with these two; in Cycles the body's own surface and meniscus are traced
        parts += _surface(math.sqrt(max(0.0, inside ** 2 - (top - centre_z) ** 2)), top)
        floor_r = math.sqrt(max(0.0, (inside - 0.004) ** 2 - (wall + 0.006 - centre_z) ** 2))
        mound = [(0.0, wall + 0.001), (floor_r * 0.97, wall + 0.001), (floor_r * 0.93, wall + 0.008),
                 (floor_r * 0.7, wall + 0.016), (floor_r * 0.35, wall + 0.021), (0.0, wall + 0.022)]
        gravel = lathe(mound, 32, cap_bottom=False, cap_top=False)
        parts.append(Part("gravel", gravel, "stone", (0.62, 0.55, 0.45), shade={"pebbles": True}))
        parts.append(weed(rng, floor_r, wall + 0.012, (top - wall) * 0.8, back=(inner or {}).get("back")))
    return parts


def aquarium(size, color, material, rng, inner=None, water=0.88):
    w, d, h = size
    wall = min(0.006, 0.02 * min(w, d))
    rim = 0.012 * h
    walls = []
    for sx, sy, cx, cy in ((w, wall, 0, -d / 2 + wall / 2), (w, wall, 0, d / 2 - wall / 2),
                           (wall, d - 2 * wall, -w / 2 + wall / 2, 0), (wall, d - 2 * wall, w / 2 - wall / 2, 0)):
        walls.append(box(sx, sy, h - rim, (cx, cy, (h - rim) / 2)))
    walls.append(box(w, d, wall, (0, 0, wall / 2)))
    parts = [Part("glass", merge(*walls), "glass", color, smooth=False, shade=_waterline(water * h, h)),
             Part("frame", merge(box(w, d, rim, (0, 0, h - rim / 2)), box(w, d, rim * 0.8, (0, 0, rim * 0.4))),
                  "plastic", (0.02, 0.02, 0.02), smooth=False, bevel=0.002)]
    if water:
        top = water * h
        parts.append(Part("water", box(w - 2 * wall - 0.001, d - 2 * wall - 0.001, top - wall - 0.001,
                                       (0, 0, wall + (top - wall) / 2)), "water", WATER, smooth=False,
                          role="water"))
        inner_w, inner_d = w - 2 * wall - 0.001, d - 2 * wall - 0.001
        parts.append(Part("surface", box(inner_w, inner_d, 0.0008, (0, 0, top + 0.0004)), "water", WATER,
                          smooth=False, shade={"surface": True}))
        band = max(0.002, 0.01 * h)
        parts.append(Part("meniscus", merge(*[box(sx, sy, band, (cx, cy, top + band / 2)) for sx, sy, cx, cy in (
            (inner_w, 0.002, 0, -inner_d / 2 + 0.001), (inner_w, 0.002, 0, inner_d / 2 - 0.001),
            (0.002, inner_d, -inner_w / 2 + 0.001, 0), (0.002, inner_d, inner_w / 2 - 0.001, 0))]), "water", WATER,
            smooth=False, shade={"meniscus": True}))
        parts.append(Part("gravel", box(w - 2 * wall - 0.004, d - 2 * wall - 0.004, 0.02,
                                        (0, 0, wall + 0.011)), "stone", (0.35, 0.28, 0.2), smooth=False,
                          shade={"pebbles": True}))
    return parts


def _vessel(profile_fractions, size, material, color, wall_fraction=0.06, segments=32, name="body"):
    """A thin-walled open vessel from an outer profile in fractions of (radius, height)."""
    w, d, h = size
    r = w / 2
    outer = [(fr * r, fz * h) for fr, fz in profile_fractions]
    wall = max(0.0015, wall_fraction * r)
    inner = [(max(0.0, rr - wall), max(wall, z)) for rr, z in reversed(outer[1:])]
    profile = [(0.0, 0.0)] + outer[1:] + inner + [(0.0, wall)]
    return Part(name, lathe(profile, segments, cap_bottom=False, cap_top=False, sy=d / w), material, color,
                bevel=0.0)


def _vessel_water(profile_fractions, size, water: float, wall_fraction=0.06, opaque: bool = False) -> list:
    """The water of a vessel filled to `water` of its height: a body inside its wall, its surface and meniscus."""
    if not water:
        return []
    w, d, h = size
    r = w / 2
    wall = max(0.0015, wall_fraction * r)
    top = water * h

    def inner_at(z: float) -> float:
        points = [(fr * r - wall - 0.0006, fz * h) for fr, fz in profile_fractions[1:]]
        for (r0, z0), (r1, z1) in zip(points, points[1:]):
            if z0 <= z <= z1 and z1 > z0:
                return max(0.001, r0 + (r1 - r0) * (z - z0) / (z1 - z0))
        return max(0.001, points[-1][0])

    levels = sorted({max(wall + 0.0006, fz * h) for _fr, fz in profile_fractions[1:] if fz * h < top} | {top})
    body = lathe([(0.0, wall + 0.0006)] + [(inner_at(z), z) for z in levels] + [(0.0, top)], 32,
                 cap_bottom=False, cap_top=False, sy=d / w)
    return [Part("water", body, "water", WATER, role="water")] + _surface(inner_at(top), top, d / w, opaque)


VASE = [(0.0, 0.0), (0.55, 0.0), (0.85, 0.2), (1.0, 0.45), (0.75, 0.75), (0.55, 0.9), (0.66, 1.0)]
GLASS = [(0.0, 0.0), (0.82, 0.0), (0.86, 0.05), (1.0, 1.0)]
JAR = [(0.0, 0.0), (0.95, 0.0), (1.0, 0.08), (1.0, 0.85), (0.86, 0.9), (0.86, 1.0)]
BOWL = [(0.0, 0.0), (0.45, 0.0), (0.5, 0.08), (0.8, 0.35), (0.97, 0.75), (1.0, 1.0)]


def vase(size, color, material, rng, inner=None, water=0.0):
    return [_clear(_vessel(VASE, size, material, color), water, size[2])] + _vessel_water(
        VASE, size, water, opaque=material != "glass")


def _clear(part: Part, water: float, height: float) -> Part:
    if part.material == "glass":
        part.shade = _waterline(water * height, height)
    return part


def drinking_glass(size, color, material, rng, inner=None, water=0.0):
    body = _clear(_vessel(GLASS, size, "glass" if material == "glass" else material, color, 0.05), water, size[2])
    return [body] + _vessel_water(GLASS, size, water, 0.05, opaque=material != "glass")


def jar(size, color, material, rng, inner=None, water=0.0):
    body = _clear(_vessel(JAR, size, "glass" if material == "glass" else material, color, 0.05), water, size[2])
    return [body] + _vessel_water(JAR, size, water, 0.05, opaque=material != "glass")


def bottle(size, color, material, rng, inner=None, water=0.0):
    w, d, h = size
    r = w / 2
    profile = [(0.0, 0.0), (r * 0.96, 0.0), (r, 0.03 * h), (r, 0.62 * h), (r * 0.9, 0.7 * h), (r * 0.36, 0.8 * h),
               (r * 0.3, 0.94 * h), (r * 0.36, 0.95 * h), (r * 0.36, h), (0.0, h)]
    return [Part("bottle", lathe(profile, 28, cap_bottom=False, cap_top=False), material, color)]


def cup(size, color, material, rng, inner=None, water=0.0):
    w, d, h = size
    body_w = d
    shape = [(0.0, 0.0), (0.85, 0.0), (0.92, 0.1), (1.0, 1.0)]
    body = _vessel(shape, (body_w, d, h), material, color, 0.08)
    body.mesh = moved(body.mesh, (-(w - body_w) / 2, 0.0, 0.0))
    cx = -(w - body_w) / 2 + body_w / 2
    handle_r = (w - body_w) * 0.55
    points = [(cx + handle_r * math.sin(math.pi * k / 8) * 1.75, 0.0, h * 0.5 + h * 0.3 * math.cos(math.pi * k / 8))
              for k in range(9)]
    handle = merge(*[tube(a, b, 0.009 * h / 0.095) for a, b in zip(points, points[1:])])
    (x0, _y0, _z0), (x1, _y1, _z1) = _xbounds(handle)
    handle = moved(handle, (w / 2 - x1, 0.0, 0.0)) if x1 > w / 2 else handle
    return [body, Part("handle", handle, material, color)]


def _xbounds(mesh):
    xs = [v[0] for v in mesh[0]]
    return (min(xs), 0, 0), (max(xs), 0, 0)


def bowl(size, color, material, rng, inner=None, water=0.0):
    return [_vessel(BOWL, size, material, color, 0.07)] + _vessel_water(BOWL, size, water, 0.07,
                                                                         opaque=material != "glass")


def plate(size, color, material, rng, inner=None, water=0.0):
    w, d, h = size
    r = w / 2
    profile = [(0.0, 0.0), (r * 0.55, 0.0), (r * 0.6, h * 0.3), (r * 0.62, h * 0.35), (r, h), (r * 0.97, h),
               (r * 0.6, h * 0.6), (0.0, h * 0.6)]
    return [Part("plate", lathe(profile, 40, cap_bottom=False, cap_top=False), material, color)]


def candle(size, color, material, rng, inner=None, water=0.0):
    w, d, h = size
    body_h = h * 0.82
    wax = cylinder(w / 2, body_h, segments=24)
    wick = cylinder(w * 0.04, h * 0.06, (0, 0, body_h), 6)
    flame = lathe([(0.0, 0.0), (w * 0.12, h * 0.03), (w * 0.14, h * 0.07), (w * 0.08, h * 0.12), (0.0, h * 0.18)],
                  12, (0.0, 0.0, body_h + h * 0.0), cap_bottom=False, cap_top=False)
    return [Part("wax", wax, "wax", color, bevel=0.002),
            Part("wick", wick, "plastic", (0.02, 0.02, 0.02)),
            Part("flame", flame, "emissive", (1.0, 0.55, 0.15), role="bulb", shade={"strength": 30.0},
                 anim={"kind": "flicker", "axis": 2, "deg": 0.0, "hz": 7.0, "phase": 0.0, "when": "always"},
                 pivot=(0.0, 0.0, body_h))]


def tinted_glass(color):
    return tint(color, 1.0)


BUILDERS = {"fishbowl": fishbowl, "aquarium": aquarium, "vase": vase, "glass": drinking_glass, "bottle": bottle,
            "jar": jar, "cup": cup, "bowl": bowl, "plate": plate, "candle": candle}
