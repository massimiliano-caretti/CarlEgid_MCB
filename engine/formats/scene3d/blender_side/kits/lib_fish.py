"""
Fish of the object library (pure Python): goldfish, fish, shark, dolphin, whale from one parametric body.

The body is a smooth loft (rounded cross-sections, deepest just behind the head, narrowing to the tail stalk and
closing in a round snout), so it reads as a fish and not as boxes. The fins are thin membranes made as grids: the
tail (a fan or a crescent), the dorsal, the anal, the paired pelvic fins and the pectoral fins, which beat on their
own. Each membrane carries two per-vertex attributes the fin material reads: "fin_u" (0 at the body, 1 at the free
edge: the edge turns pale and transparent) and "fin_v" (across the fin: the fin rays).

Swimming is a travelling wave down the body: the lateral offset of a point at s (0 nose, 1 tail tip) is
A(s) sin(k s - w t) with A growing towards the tail. It is exactly two shape keys, "wave_sin" = A(s) sin(k s) and
"wave_cos" = A(s) cos(k s), keyed cos(w t) and -sin(w t) (anim kind "wave"): the objects kit beats them at a rate that
follows the swimming speed, so the body, the tail and the fins on it bend together.

    build_fish(size, color, style) -> [Part]          FISH_STYLES: goldfish, fish, shark, dolphin, whale
    body_profile(u, style) -> (half height, half width, centre z)   the loft (u 0 tail stalk .. 1 snout)
    wave_offsets(points, style, x_nose, x_tail) -> (sin key, cos key)
    scale_palette(color, tone) -> (base, belly, back)   the colours of scales (materials._scales, _fin)

Colour: a named colour on scales is deepened as a live fish's albedo is (a paint chip's would reach the view
transform's highlights and wash out), keeping its hue and saturation; a goldfish ("tone": "goldfish" on its body and
fins) asked in any warm colour (red, orange, gold: "pesce rosso" is a red fish by name) is a goldfish's orange,
hue GOLDFISH_HUE, with a lighter gold belly: measured on a Cycles still under the AgX view transform, the body reads
orange (hue 25-35 degrees), not the salmon red a red paint gives.
"""

from __future__ import annotations

import colorsys
import math

from .lib_parts import BLACK, Part, tint
from .meshes import sphere

# Stations of the body (u from the tail stalk to the snout): half height, half width, centre height, in body lengths
GOLDFISH_BODY = ((0.00, 0.070, 0.040, 0.000), (0.10, 0.090, 0.050, 0.000), (0.25, 0.150, 0.085, -0.005),
                 (0.42, 0.205, 0.112, -0.010), (0.58, 0.222, 0.122, -0.012), (0.72, 0.205, 0.116, -0.010),
                 (0.84, 0.160, 0.098, -0.008), (0.92, 0.112, 0.074, -0.006), (0.97, 0.068, 0.046, -0.008),
                 (1.00, 0.000, 0.000, -0.010))
SLENDER_BODY = ((0.00, 0.050, 0.040, 0.000), (0.12, 0.075, 0.060, 0.000), (0.30, 0.125, 0.095, -0.004),
                (0.50, 0.160, 0.115, -0.006), (0.68, 0.165, 0.118, -0.004), (0.82, 0.140, 0.100, 0.000),
                (0.92, 0.095, 0.070, 0.004), (0.975, 0.050, 0.040, 0.006), (1.00, 0.000, 0.000, 0.006))

FISH_STYLES = {
    # tail: "fan" (a broad, flowing, slightly forked tail) or "crescent"; flukes: the tail lies flat and the body
    # waves up and down (dolphin, whale); tail_len and fin sizes in body lengths; wave: amplitude at the tail tip
    # (body lengths) and waves along the body; hz: beats a second when cruising. The sizes give each fish about the
    # proportions of its library item, so fitting it to the item's box does not squash the body
    "goldfish": {"body": GOLDFISH_BODY, "tone": "goldfish", "tail": "fan", "tail_len": 0.62, "tail_spread": 0.42,
                 "dorsal": 0.20, "dorsal_span": (0.30, 0.72), "anal": 0.13, "pelvic": 0.14, "pectoral": 0.15, "wave": 0.10,
                 "waves": 0.85, "hz": 2.4, "skin": "scales", "fin": "fin", "eye": 0.042, "iris": (0.85, 0.55, 0.12)},
    "fish": {"body": SLENDER_BODY, "tail": "fan", "tail_len": 0.36, "tail_spread": 0.26, "dorsal": 0.12,
             "dorsal_span": (0.35, 0.68), "anal": 0.08, "pelvic": 0.08, "pectoral": 0.10, "wave": 0.08,
             "waves": 0.9, "hz": 2.6, "skin": "scales", "fin": "fin", "eye": 0.034, "iris": (0.75, 0.72, 0.6)},
    "shark": {"body": SLENDER_BODY, "tail": "crescent", "tail_len": 0.30, "tail_spread": 0.20, "dorsal": 0.16,
              "dorsal_span": (0.48, 0.66), "anal": 0.05, "pelvic": 0.07, "pectoral": 0.13, "wave": 0.06,
              "waves": 0.7, "hz": 0.8, "skin": "skin", "fin": "skin", "eye": 0.018, "iris": (0.05, 0.05, 0.05)},
    "dolphin": {"body": SLENDER_BODY, "tail": "crescent", "flukes": True, "tail_len": 0.22, "tail_spread": 0.13,
                "dorsal": 0.07, "dorsal_span": (0.44, 0.62), "anal": 0.0, "pelvic": 0.0, "pectoral": 0.10,
                "wave": 0.05, "waves": 0.5, "hz": 1.0, "skin": "skin", "fin": "skin", "eye": 0.018,
                "iris": (0.05, 0.05, 0.05)},
    "whale": {"body": SLENDER_BODY, "tail": "crescent", "flukes": True, "tail_len": 0.18, "tail_spread": 0.20,
              "dorsal": 0.03, "dorsal_span": (0.30, 0.40), "anal": 0.0, "pelvic": 0.0, "pectoral": 0.17,
              "wave": 0.04, "waves": 0.45, "hz": 0.35, "skin": "skin", "fin": "skin", "eye": 0.012,
              "iris": (0.05, 0.05, 0.05)},
}
GOLDFISH_HUE = (28.0, 36.0)  # degrees (sRGB hue) a goldfish's body keeps to, whatever warm colour it was asked in
WARM = (-35.0, 55.0)         # the hues that are a goldfish's own (red through orange to gold)
RING = 24                    # points round a cross-section
STATIONS = 26                # cross-sections along the body


def _smooth(stations, u: float, column: int) -> float:
    """A station column at u, by a monotone cubic (Hermite with Catmull-Rom slopes, kept from overshooting)."""
    us = [s[0] for s in stations]
    if u <= us[0]:
        return stations[0][column]
    if u >= us[-1]:
        return stations[-1][column]
    k = max(i for i in range(len(us) - 1) if us[i] <= u)
    u0, u1 = us[k], us[k + 1]
    v0, v1 = stations[k][column], stations[k + 1][column]
    t = (u - u0) / (u1 - u0)

    def slope(i):
        a, b = max(0, i - 1), min(len(us) - 1, i + 1)
        return (stations[b][column] - stations[a][column]) / (us[b] - us[a])

    m0, m1 = slope(k) * (u1 - u0), slope(k + 1) * (u1 - u0)
    if (v1 - v0) * m0 <= 0:
        m0 = 0.0
    if (v1 - v0) * m1 <= 0:
        m1 = 0.0
    h00, h10 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t
    h01, h11 = -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
    return h00 * v0 + h10 * m0 + h01 * v1 + h11 * m1


def body_profile(u: float, style: dict) -> tuple[float, float, float]:
    """(half height, half width, centre z) of the body at u (0 tail stalk .. 1 snout), in body lengths; the snout
    closes on a quarter circle so the head is round."""
    stations = style["body"]
    hh, hw, cz = (_smooth(stations, u, c) for c in (1, 2, 3))
    near = stations[-2][0]
    if u > near:                                   # the snout: a rounded cap, not a cone
        f = math.sqrt(max(0.0, 1.0 - ((u - near) / (1.0 - near)) ** 2))
        hh, hw = stations[-2][1] * f, stations[-2][2] * f
    return max(0.0, hh), max(0.0, hw), cz


def _section(hh: float, hw: float, a: float) -> tuple[float, float]:
    """A rounded cross-section (a superellipse a little fuller than an ellipse): (y, z) at angle a."""
    c, s = math.cos(a), math.sin(a)
    n = 2.0 / 2.4
    return hw * math.copysign(abs(c) ** n, c), hh * math.copysign(abs(s) ** n, s)


def _body(style: dict) -> tuple[list, list]:
    """The loft from the tail stalk (x 0, closed by a small cap) to the snout (x 1), faces outwards."""
    verts, faces = [(-0.012, 0.0, 0.0)], []
    rings = []
    for i in range(STATIONS + 1):
        u = (i / STATIONS) ** 0.9
        hh, hw, cz = body_profile(u, style)
        if i == STATIONS or hh <= 1e-6:
            rings.append([len(verts)])
            verts.append((1.0, 0.0, cz))
            break
        ring = []
        for k in range(RING):
            y, z = _section(hh, hw, 2 * math.pi * k / RING)
            ring.append(len(verts))
            verts.append((u, y, cz + z))
        rings.append(ring)
    first = rings[0]
    for k in range(RING):
        faces.append((0, first[(k + 1) % RING], first[k]))
    for low, high in zip(rings, rings[1:]):
        for k in range(RING):
            k1 = (k + 1) % RING
            if len(high) == 1:
                faces.append((low[k], low[k1], high[0]))
            else:
                faces.append((low[k], low[k1], high[k1], high[k]))
    return _outward(verts, faces)


def _outward(verts, faces):
    """The faces turned outwards when the mesh's signed volume says they point in."""
    total = 0.0
    for face in faces:
        a = verts[face[0]]
        for i in range(1, len(face) - 1):
            b, c = verts[face[i]], verts[face[i + 1]]
            total += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                      + a[2] * (b[0] * c[1] - b[1] * c[0]))
    return verts, faces if total >= 0 else [tuple(reversed(f)) for f in faces]


def _membrane(root, edge, rows: int = 7, cols: int = 11, ruffle: float = 0.0):
    """
    A fin as a grid between its root line and its free edge: root(v) and edge(v) give points for v in 0..1. Returns
    (mesh, fin_u, fin_v): fin_u 0 at the root to 1 at the edge, fin_v across. `ruffle` waves the edge sideways (y).
    """
    verts, fin_u, fin_v, faces = [], [], [], []
    for r in range(rows + 1):
        u = r / rows
        for c in range(cols + 1):
            v = c / cols
            a, b = root(v), edge(v)
            wobble = ruffle * u * u * math.sin(v * math.pi * 5.0)
            verts.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u + wobble, a[2] + (b[2] - a[2]) * u))
            fin_u.append(u)
            fin_v.append(v)
    for r in range(rows):
        for c in range(cols):
            i = r * (cols + 1) + c
            faces.append((i, i + 1, i + cols + 2, i + cols + 1))
    return (verts, faces), fin_u, fin_v


def _lerp(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(len(a)))


def _tail(style: dict):
    """The caudal fin behind the stalk (x < 0): a broad fan with a shallow fork, or a stiff crescent."""
    length, spread = style["tail_len"], style["tail_spread"]
    stalk = style["body"][0][1]
    fan = style["tail"] == "fan"
    notch = 0.55 if fan else 0.35                                  # how far back the middle of the edge reaches

    def root(v):
        return (0.01, 0.0, (v - 0.5) * 2 * stalk * 0.9)

    def edge(v):
        w = abs(v - 0.5) * 2                                       # 0 in the middle, 1 at the lobes' tips
        reach = length * (notch + (1.0 - notch) * (w ** 0.8 if fan else w ** 0.6))
        height = spread * (w ** 0.9 if fan else w ** 0.7) * (1.0 if v >= 0.5 else -1.0)
        flow = -0.06 * length * w * w if fan else 0.0             # the lobes trail a little lower, like silk
        return (-reach, 0.0, height + flow)

    mesh, fin_u, fin_v = _membrane(root, edge, 8, 14, ruffle=0.015 if fan else 0.0)
    if style.get("flukes"):                                        # a dolphin's or a whale's tail lies flat
        mesh = ([(x, z, y) for x, y, z in mesh[0]], [tuple(reversed(f)) for f in mesh[1]])
    return mesh, fin_u, fin_v


def _dorsal(style: dict):
    u0, u1 = style["dorsal_span"]

    def root(v):
        u = u0 + (u1 - u0) * v
        hh, _hw, cz = body_profile(u, style)
        return (u, 0.0, cz + hh * 0.92)

    def edge(v):
        u = u0 + (u1 - u0) * v
        hh, _hw, cz = body_profile(u, style)
        tall = style["dorsal"] * (0.35 + 0.65 * math.sin(math.pi * min(1.0, v * 1.25)) ** 0.7) * (0.55 + 0.45 * v)
        return (u - 0.10 * (1.0 - v) * style["dorsal"], 0.0, cz + hh * 0.92 + tall)

    return _membrane(root, edge, 6, 10, ruffle=0.006)


def _anal(style: dict):
    def root(v):
        u = 0.12 + 0.16 * v
        hh, _hw, cz = body_profile(u, style)
        return (u, 0.0, cz - hh * 0.9)

    def edge(v):
        u = 0.12 + 0.16 * v
        hh, _hw, cz = body_profile(u, style)
        return (u - 0.08, 0.0, cz - hh * 0.9 - style["anal"] * (0.4 + 0.6 * math.sin(math.pi * v)))

    return _membrane(root, edge, 5, 6, ruffle=0.004)


def _paired(style: dict, u_at: float, size: float, side: int, down: float, out: float):
    """A paired fin (pelvic or pectoral) on one side: a rounded paddle swept back, down and out."""
    hh, hw, cz = body_profile(u_at, style)
    base = (u_at, side * hw * 0.8, cz - hh * down)

    def root(v):
        return (base[0] + (v - 0.5) * size * 0.35, base[1], base[2])

    def edge(v):
        sweep = size * (0.55 + 0.45 * math.sin(math.pi * v))
        return (base[0] - sweep * 0.8 + (v - 0.5) * size * 0.3, base[1] + side * sweep * out,
                base[2] - sweep * 0.55)

    mesh, fin_u, fin_v = _membrane(root, edge, 4, 6)
    return mesh, fin_u, fin_v, base


def wave_offsets(points, style: dict, x_nose: float, x_tail: float) -> tuple[list, list]:
    """The swimming wave's two shape keys for these points: (sin key, cos key) as moved points, offset sideways (y)
    for fish, up and down (z) for the mammals with flukes."""
    amp, k = style["wave"], 2 * math.pi * style["waves"]
    span = max(1e-6, x_nose - x_tail)
    axis = 2 if style.get("flukes") else 1
    sin_key, cos_key = [], []
    for point in points:
        s = min(1.0, max(0.0, (x_nose - point[0]) / span))
        a = amp * (0.03 + 0.97 * s * s) * span
        for key, offset in ((sin_key, a * math.sin(k * s)), (cos_key, a * math.cos(k * s))):
            moved = list(point)
            moved[axis] += offset
            key.append(tuple(moved))
    return sin_key, cos_key


def _srgb(value: float) -> float:
    value = max(0.0, min(1.0, value))
    return value * 12.92 if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def _linear(value: float) -> float:
    value = max(0.0, min(1.0, value))
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def hsv_of(color) -> tuple[float, float, float]:
    """(hue in degrees -180..180, saturation, value) of a linear RGB colour, as it is seen (sRGB)."""
    h, sat, v = colorsys.rgb_to_hsv(*(_srgb(c) for c in tuple(color)[:3]))
    return ((h * 360.0 + 180.0) % 360.0) - 180.0, sat, v


def from_hsv(hue: float, sat: float, value: float) -> tuple[float, float, float]:
    """The linear RGB of a seen (sRGB) hue in degrees, saturation and value."""
    return tuple(round(_linear(c), 4) for c in colorsys.hsv_to_rgb((hue % 360.0) / 360.0, sat, value))


def scale_palette(color, tone: str = "") -> tuple[tuple, tuple, tuple]:
    """(base, belly, back) linear colours of scales in this named colour: a goldfish's warm colour turned to its
    orange with a gold belly and a redder back; any other colour deepened with its hue and saturation kept."""
    hue, sat, value = hsv_of(color)
    if tone == "goldfish" and sat >= 0.45 and WARM[0] <= hue <= WARM[1]:
        hue = min(GOLDFISH_HUE[1], max(GOLDFISH_HUE[0], hue))
        base = from_hsv(hue, 0.93, 0.8)
        return base, from_hsv(hue + 10.0, 0.62, 0.9), from_hsv(hue - 7.0, 0.95, 0.5)
    value = value * 0.78
    return (from_hsv(hue, sat, value), from_hsv(hue + 6.0, sat * 0.6, min(1.0, value * 1.25 + 0.08)),
            from_hsv(hue, sat, value * 0.55))


def build_fish(size, color, style: dict) -> list[Part]:
    """Every part of a fish of this style (pure numbers; lib_registry fits them to exactly `size`)."""
    fin_color = tint(color, 1.12)
    x_nose, x_tail = 1.0, -style["tail_len"]
    wave = {"kind": "wave", "hz": style["hz"], "when": "always", "busy": 2.2}

    def waved(part: Part) -> Part:
        sin_key, cos_key = wave_offsets(part.mesh[0], style, x_nose, x_tail)
        part.keys = {"wave_sin": sin_key, "wave_cos": cos_key}
        part.anim = dict(wave)
        return part

    tone = {"tone": style["tone"]} if style.get("tone") else {}
    parts = [waved(Part("body", _body(style), style["skin"], color, subsurf=1, shade=dict(tone)))]
    fins = [("tail", _tail(style))]
    if style["dorsal"] > 0:
        fins.append(("dorsal", _dorsal(style)))
    if style["anal"] > 0:
        fins.append(("anal", _anal(style)))
    for name, (mesh, fin_u, fin_v) in fins:
        parts.append(waved(Part(name, mesh, style["fin"], fin_color, subsurf=1,
                                shade={"thin": True, **tone}, attrs={"fin_u": fin_u, "fin_v": fin_v})))
    for side in (-1, 1):
        if style["pelvic"] > 0:
            mesh, fin_u, fin_v, _base = _paired(style, 0.50, style["pelvic"], side, 0.85, 0.35)
            parts.append(waved(Part(f"pelvic{side}", mesh, style["fin"], fin_color, subsurf=1,
                                    shade={"thin": True, **tone}, attrs={"fin_u": fin_u, "fin_v": fin_v})))
        mesh, fin_u, fin_v, base = _paired(style, 0.74, style["pectoral"], side, 0.45, 0.75)
        parts.append(Part(f"pectoral{side}", mesh, style["fin"], fin_color, subsurf=1, pivot=base,
                          shade={"thin": True, **tone}, attrs={"fin_u": fin_u, "fin_v": fin_v},
                          anim={"kind": "swing", "axis": 2, "deg": 22.0 * side, "hz": style["hz"] * 0.9,
                                "phase": 0.0 if side > 0 else math.pi, "when": "always"}))
    radius = style["eye"]
    hh, hw, cz = body_profile(0.86, style)
    for side in (-1, 1):
        centre = (0.86, side * hw * 0.78, cz + hh * 0.22)
        parts.append(waved(Part(f"eye{side}", sphere(radius, centre, 8, 12), "plastic", style["iris"],
                                shade={"glossy": True})))
        pupil = (centre[0] + radius * 0.15, centre[1] + side * radius * 0.55, centre[2])
        parts.append(waved(Part(f"pupil{side}", sphere(radius * 0.58, pupil, 8, 12), "plastic", BLACK,
                                shade={"glossy": True})))
    return parts
