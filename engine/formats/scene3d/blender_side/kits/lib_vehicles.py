"""
Vehicles, buildings and street things of the object library (pure Python): a car, a truck, a bus, a bicycle, a boat,
a small plane, a hot-air balloon, a toy balloon, a rocket; a house, a tall building, a fence, a street light and a
bench. Vehicles go forward along +X; their wheels spin with the distance travelled (anim "spin", per_m turns a
metre), propellers turn; headlights, tail lights and windows have their own materials.
"""

from __future__ import annotations

import math

from .lib_parts import BLACK, DARK_METAL, METAL, WHITE, Part, tint
from .meshes import (box, cylinder, ellipsoid, lathe, merge, moved, prism, side_prism, sphere, torus, tube,
                     turned_x, turned_y)

GLASS_DARK = (0.04, 0.05, 0.06)


def _wheel(x, y, r, width):
    tyre = turned_x(torus(r - width * 0.35, width * 0.4, (0, 0, 0), 24, 8), 90.0)
    hub = turned_x(cylinder(r * 0.62, width * 0.7, (0, 0, -width * 0.35), 16), 90.0)
    return moved(tyre, (x, y, r)), moved(hub, (x, y, r))


def _wheels(parts, positions, r, width, spokes_color=METAL):
    for k, (x, y) in enumerate(positions):
        tyre, hub = _wheel(x, y, r, width)
        spin = {"kind": "spin", "axis": 1, "per_m": 1.0 / (2 * math.pi * r)}
        parts.append(Part(f"tyre{k}", tyre, "rubber", (0.02, 0.02, 0.02), pivot=(x, y, r), anim=spin))
        parts.append(Part(f"hub{k}", hub, "metal", spokes_color, pivot=(x, y, r), anim=dict(spin)))


def car(size, color, material, rng, **_):
    w, d, h = size
    r = h * 0.23
    body_top = h * 0.55
    # side profile (x, z) of the lower body, counter-clockwise seen from +Y
    lower = [(-w / 2, r * 0.75), (w / 2 - 0.04 * w, r * 0.75), (w / 2, r * 1.2), (w / 2 - 0.02 * w, body_top * 0.95),
             (w * 0.25, body_top), (-w / 2 + 0.03 * w, body_top), (-w / 2, body_top * 0.85)]
    cabin = [(-w * 0.32, body_top), (w * 0.2, body_top), (w * 0.02, h), (-w * 0.25, h), (-w * 0.36, body_top + 0.05)]
    body = side_prism(lower, -d / 2, d / 2)
    roof = side_prism(cabin, -d * 0.44, d * 0.44)
    windows = side_prism([(x * 0.97, z) for x, z in cabin][:4], -d * 0.445, d * 0.445)
    windows = ([(x, y, min(h * 0.985, max(body_top + 0.02, z))) for x, y, z in windows[0]], windows[1])
    parts = [Part("body", body, "paint", color, smooth=False, bevel=0.04),
             Part("roof", roof, "paint", color, smooth=False, bevel=0.05),
             Part("windows", windows, "glass_dark", GLASS_DARK, smooth=False, bevel=0.01)]
    lights = merge(box(0.03, d * 0.18, h * 0.06, (w / 2 - 0.01, -d * 0.33, body_top * 0.8)),
                   box(0.03, d * 0.18, h * 0.06, (w / 2 - 0.01, d * 0.33, body_top * 0.8)))
    tails = merge(box(0.03, d * 0.16, h * 0.05, (-w / 2 + 0.01, -d * 0.34, body_top * 0.78)),
                  box(0.03, d * 0.16, h * 0.05, (-w / 2 + 0.01, d * 0.34, body_top * 0.78)))
    parts += [Part("headlights", lights, "emissive", (1.0, 0.95, 0.85), smooth=False, shade={"strength": 4.0}),
              Part("taillights", tails, "emissive", (0.8, 0.02, 0.02), smooth=False, shade={"strength": 2.0}),
              Part("bumpers", merge(box(0.08, d * 0.96, h * 0.08, (w / 2 - 0.04, 0, r * 0.95)),
                                    box(0.08, d * 0.96, h * 0.08, (-w / 2 + 0.04, 0, r * 0.95))),
                   "plastic", DARK_METAL, smooth=False, bevel=0.02)]
    _wheels(parts, [(w * 0.31, -d / 2 + d * 0.11), (w * 0.31, d / 2 - d * 0.11), (-w * 0.3, -d / 2 + d * 0.11),
                    (-w * 0.3, d / 2 - d * 0.11)], r, d * 0.12)
    return parts


def _boxy(size, color, cab_len, r_frac, windows_z):
    w, d, h = size
    r = h * r_frac
    parts = [Part("body", box(w, d, h - r * 0.9, (0, 0, r * 0.9 + (h - r * 0.9) / 2)), "paint", color,
                  smooth=False, bevel=0.06)]
    rows = []
    z0, z1 = windows_z
    x = -w / 2 + 0.4
    while x < w / 2 - cab_len - 0.3:
        rows.append(box(0.9, d + 0.01, (z1 - z0) * h, (x + 0.45, 0, (z0 + z1) / 2 * h)))
        x += 1.15
    rows.append(box(0.04, d * 0.9, (z1 - z0) * h * 1.1, (w / 2 - 0.01, 0, (z0 + z1) / 2 * h)))
    parts.append(Part("windows", merge(*rows), "glass_dark", GLASS_DARK, smooth=False))
    parts.append(Part("headlights", merge(box(0.03, 0.25, 0.12, (w / 2 + 0.005, -d * 0.36, r * 1.3)),
                                          box(0.03, 0.25, 0.12, (w / 2 + 0.005, d * 0.36, r * 1.3))),
                      "emissive", (1.0, 0.95, 0.85), smooth=False, shade={"strength": 4.0}))
    xs = [w / 2 - cab_len * 0.6, -w / 2 + w * 0.2]
    _wheels(parts, [(x, side * (d / 2 - 0.15)) for x in xs for side in (-1, 1)], r, 0.3)
    return parts


def truck(size, color, material, rng, **_):
    w, d, h = size
    parts = _boxy(size, color, w * 0.28, 0.16, (0.55, 0.8))
    parts[0] = Part("body", merge(box(w * 0.7, d, h * 0.84, (-w * 0.15, 0, h * 0.16 + h * 0.42)),
                                  box(w * 0.28, d, h * 0.62, (w * 0.36, 0, h * 0.16 + h * 0.31))),
                    "paint", color, smooth=False, bevel=0.05)
    return parts


def bus(size, color, material, rng, **_):
    return _boxy(size, color, 0.6, 0.15, (0.48, 0.82))


def bicycle(size, color, material, rng, **_):
    w, d, h = size
    r = w * 0.2
    rear, front = (-w / 2 + r, 0.0, r), (w / 2 - r, 0.0, r)
    bb = (-w * 0.05, 0.0, r * 0.95)
    seat = (-w * 0.15, 0.0, h * 0.8)
    head = (w * 0.24, 0.0, h * 0.82)
    tube_r = 0.018
    frame = merge(tube(rear, bb, tube_r * 0.7), tube(bb, seat, tube_r), tube(seat, head, tube_r),
                  tube(bb, head, tube_r * 1.1), tube(rear, seat, tube_r * 0.7), tube(head, front, tube_r * 0.9),
                  tube(head, (head[0] - 0.02, 0.0, h * 0.95), tube_r * 0.8))
    bar = tube((head[0] - 0.02, -d / 2 + 0.04, h * 0.95), (head[0] - 0.02, d / 2 - 0.04, h * 0.95), 0.012)
    saddle = ellipsoid(0.12, 0.06, 0.025, (seat[0] - 0.01, 0.0, h * 0.82), 4, 8)
    parts = [Part("frame", merge(frame, bar), "paint", color), Part("saddle", saddle, "rubber", BLACK)]
    for k, (x, _y, z) in enumerate((rear, front)):
        rim = turned_x(torus(r * 0.95, r * 0.05, (0, 0, 0), 32, 6), 90.0)
        spokes = merge(*[tube((0, 0, 0), (math.cos(a) * r * 0.92, 0.0, math.sin(a) * r * 0.92), 0.0025, 4)
                         for a in [2 * math.pi * i / 12 for i in range(12)]])
        spin = {"kind": "spin", "axis": 1, "per_m": 1.0 / (2 * math.pi * r)}
        parts.append(Part(f"wheel{k}", moved(merge(rim, spokes), (x, 0.0, z)), "rubber", (0.03, 0.03, 0.03),
                          pivot=(x, 0.0, z), anim=spin, smooth=False))
    return parts


def boat(size, color, material, rng, **_):
    w, d, h = size
    hull_h = h * 0.45
    deck = [(-w / 2, -d * 0.42), (w * 0.15, -d / 2), (w * 0.4, -d * 0.3), (w / 2, 0.0), (w * 0.4, d * 0.3),
            (w * 0.15, d / 2), (-w / 2, d * 0.42)]
    keel = [(x * 0.75, y * 0.5) for x, y in deck]
    n = len(deck)
    verts = [(x, y, 0.0) for x, y in keel] + [(x, y, hull_h) for x, y in deck]
    faces = [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    faces += [(k, (k + 1) % n, n + (k + 1) % n, n + k) for k in range(n)]
    cabin = box(w * 0.3, d * 0.55, h * 0.3, (-w * 0.1, 0, hull_h + h * 0.15))
    window = box(w * 0.31, d * 0.56, h * 0.1, (-w * 0.1, 0, hull_h + h * 0.2))
    mast = tube((-w * 0.1, 0, hull_h + h * 0.3), (-w * 0.1, 0, h), 0.03)
    return [Part("hull", (verts, faces), "paint", color, smooth=False, bevel=0.03),
            Part("stripe", box(w * 0.8, d * 0.85, h * 0.04, (-w * 0.05, 0, hull_h * 0.75)), "paint",
                 (0.05, 0.12, 0.4), smooth=False),
            Part("cabin", cabin, "paint", WHITE, smooth=False, bevel=0.03),
            Part("window", window, "glass_dark", GLASS_DARK, smooth=False),
            Part("mast", mast, "metal", METAL)]


def plane(size, color, material, rng, **_):
    w, d, h = size
    body_r = h * 0.18
    fuselage = turned_y(lathe([(0.0, 0.0), (body_r * 0.6, w * 0.05), (body_r, w * 0.2), (body_r, w * 0.6),
                               (body_r * 0.4, w * 0.95), (0.0, w)], 16, cap_bottom=False, cap_top=False), 90.0)
    fuselage = moved(fuselage, (-w / 2, 0.0, h * 0.45))
    wings = box(w * 0.16, d, h * 0.04, (w * 0.08, 0, h * 0.4))
    tail = merge(box(w * 0.1, d * 0.3, h * 0.03, (-w * 0.43, 0, h * 0.55)),
                 prism([(-w / 2, -0.04), (-w * 0.36, -0.04), (-w * 0.36, 0.04), (-w / 2, 0.04)], h * 0.5, h))
    prop = box(0.05, h * 0.05, h * 0.8, (w / 2, 0, h * 0.45))
    return [Part("fuselage", fuselage, "paint", color), Part("wings", merge(wings, tail), "paint", color,
                                                             smooth=False, bevel=0.03),
            Part("propeller", prop, "metal", DARK_METAL, smooth=False, pivot=(w / 2, 0, h * 0.45),
                 anim={"kind": "turn", "axis": 0, "deg": 360.0 * 20, "hz": 1.0, "phase": 0.0, "when": "always"})]


def hot_air_balloon(size, color, material, rng, **_):
    w, d, h = size
    basket_h = h * 0.07
    envelope = lathe([(0.0, h * 0.25), (w * 0.12, h * 0.27), (w * 0.3, h * 0.38), (w * 0.47, h * 0.58),
                      (w * 0.5, h * 0.72), (w * 0.44, h * 0.87), (w * 0.28, h * 0.97), (0.0, h)], 24,
                     cap_bottom=True, cap_top=False)
    basket = box(w * 0.14, w * 0.14, basket_h, (0, 0, basket_h / 2))
    ropes = merge(*[tube((sx * w * 0.06, sy * w * 0.06, basket_h), (sx * w * 0.11, sy * w * 0.11, h * 0.26), 0.02, 4)
                    for sx in (-1, 1) for sy in (-1, 1)])
    return [Part("envelope", envelope, "fabric", color, shade={"stripes": True}),
            Part("basket", basket, "wood", (0.35, 0.22, 0.1), smooth=False, bevel=0.05),
            Part("ropes", ropes, "fabric", (0.2, 0.15, 0.1))]


def balloon(size, color, material, rng, **_):
    w, d, h = size
    body = ellipsoid(w / 2, d / 2, h * 0.42, (0, 0, h * 0.58), 10, 16)
    knot = lathe([(0.0, h * 0.1), (w * 0.05, h * 0.14), (0.0, h * 0.17)], 8)
    string = tube((0, 0, 0), (0, 0, h * 0.14), 0.0015, 4)
    return [Part("balloon", merge(body, knot), "rubber", color, shade={"glossy": True}),
            Part("string", string, "fabric", WHITE)]


def rocket(size, color, material, rng, **_):
    w, d, h = size
    r = w * 0.17
    body = lathe([(0.0, h * 0.06), (r, h * 0.06), (r, h * 0.7), (r * 0.6, h * 0.88), (0.0, h)], 24,
                 cap_bottom=True, cap_top=False)
    fins = merge(*[turned_z_mesh(prism([(r * 0.9, -0.03), (w / 2, -0.03), (w / 2, 0.03), (r * 0.9, 0.03)], 0.0,
                                       h * 0.22), a) for a in (0, 120, 240)])
    nozzle = lathe([(r * 0.5, h * 0.01), (r * 0.7, h * 0.06)], 16, cap_bottom=False, cap_top=False)
    flame = lathe([(0.0, 0.0), (r * 0.5, h * 0.03), (r * 0.5, h * 0.06)], 12, cap_bottom=False, cap_top=False)
    window = turned_y(cylinder(r * 0.22, 0.02, (0, 0, 0), 16), 90.0)
    return [Part("body", body, "paint", color), Part("fins", fins, "paint", (0.6, 0.05, 0.03), smooth=False),
            Part("nozzle", nozzle, "metal", DARK_METAL),
            Part("window", moved(window, (r * 0.98, 0, h * 0.6)), "glass_dark", (0.1, 0.25, 0.4)),
            Part("flame", flame, "emissive", (1.0, 0.45, 0.1), role="bulb", shade={"strength": 20.0})]


def turned_z_mesh(mesh, degrees):
    from .meshes import turned_z

    return turned_z(mesh, degrees)


def house(size, color, material, rng, **_):
    w, d, h = size
    wall_h = h * 0.58
    walls = box(w, d, wall_h, (0, 0, wall_h / 2))
    roof = side_prism([(-w / 2 - 0.3, wall_h - 0.05), (w / 2 + 0.3, wall_h - 0.05), (0.0, h)], -d / 2 - 0.3,
                      d / 2 + 0.3)
    roof = ([(x, y, min(h, z)) for x, y, z in roof[0]], roof[1])
    door = box(1.0, 0.1, 2.1, (w * 0.15, -d / 2 - 0.03, 1.05))
    windows = merge(box(1.2, 0.1, 1.2, (-w * 0.25, -d / 2 - 0.03, wall_h * 0.55)),
                    box(1.2, 0.1, 1.2, (w * 0.35, -d / 2 - 0.03, wall_h * 0.55)),
                    box(0.1, 1.2, 1.2, (w / 2 + 0.03, 0.0, wall_h * 0.55)),
                    box(0.1, 1.2, 1.2, (-w / 2 - 0.03, 0.0, wall_h * 0.55)))
    chimney = box(0.6, 0.6, h * 0.25, (w * 0.25, d * 0.15, h * 0.8))
    parts = [Part("walls", walls, "plaster", color, smooth=False, bevel=0.03),
             Part("roof", roof, "ceramic", (0.42, 0.12, 0.06), smooth=False, shade={"tiles": True}),
             Part("door", door, "wood", (0.25, 0.1, 0.05), smooth=False, bevel=0.02),
             Part("windows", windows, "window", (0.9, 0.7, 0.4), smooth=False),
             Part("chimney", chimney, "plaster", tint(color, 0.8), smooth=False)]
    # roof overhang widens the bounds: the builder contract keeps size exact (lib_registry normalises)
    return parts


def tower(size, color, material, rng, **_):
    w, d, h = size
    body = box(w, d, h, (0, 0, h / 2))
    return [Part("tower", body, "facade", color, smooth=False, bevel=0.05)]


def fence(size, color, material, rng, **_):
    w, d, h = size
    posts = merge(*[box(0.08, d, h, (-w / 2 + 0.04 + k * (w - 0.08) / 3, 0, h / 2)) for k in range(4)])
    rails = merge(box(w, d * 0.5, 0.08, (0, 0, h * 0.35)), box(w, d * 0.5, 0.08, (0, 0, h * 0.8)))
    return [Part("fence", merge(posts, rails), "wood", color, smooth=False, bevel=0.01)]


def streetlight(size, color, material, rng, **_):
    w, d, h = size
    pole = tube((0, 0, 0), (0, 0, h * 0.97), 0.07, 10, 0.05)
    arm = tube((0, 0, h * 0.95), (w / 2 - 0.05, 0, h * 0.95), 0.04, 8)
    head = box(0.35, 0.22, 0.08, (w / 2 - 0.12, 0, h * 0.95))
    head = ([(min(w / 2, x), y, z) for x, y, z in head[0]], head[1])
    bulb = box(0.25, 0.15, 0.02, (w / 2 - 0.12, 0, h * 0.95 - 0.045))
    pole_mesh = merge(pole, arm)
    return [Part("pole", pole_mesh, "metal", color), Part("head", head, "metal", color, smooth=False),
            Part("bulb", bulb, "emissive", (1.0, 0.8, 0.55), smooth=False, role="bulb", shade={"strength": 20.0})]


def bench(size, color, material, rng, **_):
    w, d, h = size
    seat_z = 0.52 * h
    slats = merge(*[box(w, d / 4 - 0.01, 0.03, (0, -d / 2 + d / 8 + k * d / 4, seat_z)) for k in range(3)],
                  *[box(w, 0.025, 0.08, (0, d / 2 - 0.04, seat_z + 0.12 + k * 0.12)) for k in range(3)])
    legs = merge(*[box(0.05, d, seat_z, (sx * (w / 2 - 0.15), 0, seat_z / 2)) for sx in (-1, 1)],
                 *[box(0.05, 0.05, h - seat_z, (sx * (w / 2 - 0.15), d / 2 - 0.04, seat_z + (h - seat_z) / 2))
                   for sx in (-1, 1)])
    return [Part("slats", slats, "wood", color, smooth=False, bevel=0.006),
            Part("legs", legs, "metal", DARK_METAL, smooth=False)]


BUILDERS = {"car": car, "truck": truck, "bus": bus, "bicycle": bicycle, "boat": boat, "plane": plane,
            "hot_air_balloon": hot_air_balloon, "balloon": balloon, "rocket": rocket, "house": house,
            "tower": tower, "fence": fence, "streetlight": streetlight, "bench": bench}

_unused = (sphere,)
