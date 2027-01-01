"""
The variants of the object library's builders (pure Python, no bpy): what a name asks of a thing beyond its kind and
colour, read on the engine side (engine/formats/scene3d/variants.py), made here on the builder's parts. With no
variant nothing changes: the builders' defaults are today's look.

    parts = apply(key, parts, variant, size, color, material)    before lib_registry fits the parts to their size
    finish(parts)                                                after: the marks learn their part's size

    {"tail": "double"}        fish: a fantail's twin tails, splayed left and right (fit in the item's box)
    {"tail": "veil"}          fish: a longer, drooping, rippled tail (the engine makes the box longer)
    {"eyes": "bulging"}       fish and animals: big eyes standing out of the head
    {"crest": true}           birds: three feathers standing on the head
    {"legs": n}               tables: one stem, two trestles, three, four or more legs
    {"two_tone": true}        vehicles: the roof (or the upper body) in a second colour
    {"colors": {part: rgb}}   a part's own colour: fins, tail, eyes, wings, legs, top, roof, wheels; belly and rim
                              are marks of the material (a band below, a band at the top)
    {"pattern": "spots" | "stripes", "pattern_color": rgb}     marks on the main parts (materials_marks.py)

Marks are a shade entry ("marks": [[kind, rgb, density, [dx, dy, dz]]]) the materials read; a part keeps its own
material underneath, so a goldfish's scales stay scales between its spots.
"""

from __future__ import annotations

import math

from .lib_parts import Part, parts_bounds, tint
from .quadruped_species import SPECIES_KEYS
from .meshes import box, cylinder, lathe, merge, turned_x, turned_z

FISH = ("goldfish", "fish", "shark", "dolphin", "whale")
ANIMALS = SPECIES_KEYS          # every four-legged animal (quadruped_species.py): the cat, the dog... the lion
BIRDS = ("bird", "duck", "butterfly", "gull")
VEHICLES = ("car", "truck", "bus", "boat", "bicycle", "plane", "rocket")
VESSELS = ("vase", "bowl", "cup", "plate", "jar", "bottle")

# a part's name in the variant -> the builder parts it colours (by name prefix), per family
PART_NAMES = {
    "fish": {"fins": ("tail", "dorsal", "anal", "pelvic", "pectoral"), "tail": ("tail",), "eyes": ("eye",)},
    "bird": {"wings": ("wing",), "tail": ("tail",), "eyes": ("eye",), "beak": ("beak",), "legs": ("legs",),
             "crest": ("crest",), "head": ("head",)},
    "animal": {"tail": ("tail",), "eyes": ("eye",), "head": ("head",), "ears": ("ear",), "legs": ("leg",)},
    "furniture": {"legs": ("frame", "stem", "feet", "legs"), "top": ("top", "seat", "boards", "slats"),
                  "seat": ("seat", "cushions", "slats")},
    "vehicle": {"roof": ("roof", "cabin"), "wheels": ("hub", "wheel")},
}
# the parts a pattern covers besides those in the object's own colour
MAIN_PARTS = {"fish": ("body",), "animal": ("body", "head", "leg", "tail"), "bird": ("body", "wing"),
              "vehicle": ("body", "roof", "hull", "fuselage", "envelope"), "vessel": ("body",),
              "furniture": ("top", "seat")}
STRIPE_AXIS = {"vessel": 2, "vehicle": 2}                # stripes round a vase, along a car; across an animal
DOUBLE_YAW, DOUBLE_ROLL = 22.0, 12.0                     # degrees each twin tail turns away from the middle
DARK, LIGHT = (0.03, 0.03, 0.032), (0.8, 0.8, 0.78)


def family(key: str) -> str:
    for name, keys in (("fish", FISH), ("animal", ANIMALS), ("bird", BIRDS), ("vehicle", VEHICLES),
                       ("vessel", VESSELS)):
        if key in keys:
            return name
    return "furniture" if key in ("table", "table_round", "chair", "bench", "cabinet", "shelf", "sofa", "armchair",
                                  "bed") else ""


def contrast(color) -> tuple:
    """A dark mark on a light thing, a light one on a dark thing."""
    r, g, b = (float(c) for c in tuple(color)[:3])
    return DARK if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.12 else LIGHT


def _named(part: Part, prefixes) -> bool:
    return any(part.name.startswith(p) for p in prefixes)


def _mark(part: Part, kind: str, rgb, density: float = 0.0, axis: int = 0, cut: float = 0.0) -> None:
    marks = list(part.shade.get("marks") or [])
    marks.append([kind, [round(float(c), 4) for c in tuple(rgb)[:3]], density, axis, cut])
    part.shade = {**part.shade, "marks": marks}


# ---- fish ----------------------------------------------------------------------------------------------------------

def _fish_style(key: str) -> dict:
    from .lib_fish import FISH_STYLES

    return FISH_STYLES[key]


def _rewave(part: Part, style: dict, tail_len: float) -> Part:
    from .lib_fish import wave_offsets

    if part.keys:
        sin_key, cos_key = wave_offsets(part.mesh[0], style, 1.0, -tail_len)
        part.keys = {"wave_sin": sin_key, "wave_cos": cos_key}
    return part


def _veil(part: Part, length: float) -> None:
    """A veil tail: longer (stretched back), drooping and rippled towards its free edge."""
    fin_u, fin_v = part.attrs.get("fin_u") or [], part.attrs.get("fin_v") or []
    verts = []
    for i, (x, y, z) in enumerate(part.mesh[0]):
        u = fin_u[i] if i < len(fin_u) else 0.0
        v = fin_v[i] if i < len(fin_v) else 0.5
        x = 0.01 + (x - 0.01) * 1.4
        z -= 0.16 * length * u * u
        y += 0.035 * u * u * math.sin(v * math.pi * 6.0)
        verts.append((x, y, z))
    part.mesh = (verts, part.mesh[1])


def _twin_tails(parts: list[Part]) -> list[Part]:
    """The tail made twice, each turned away from the middle (a fantail seen from above: a split fan)."""
    out = []
    for part in parts:
        if part.name != "tail":
            out.append(part)
            continue
        for side in (-1, 1):
            mesh = turned_z(part.mesh, side * DOUBLE_YAW, (0.01, 0.0, 0.0))
            mesh = turned_x(mesh, side * DOUBLE_ROLL, (0.0, 0.0, 0.0))
            out.append(Part(f"tail{side}", mesh, part.material, part.color, part.smooth, part.subsurf, part.bevel,
                            part.pivot, dict(part.anim) if part.anim else None, part.role, dict(part.shade),
                            dict(part.keys), dict(part.attrs)))
    return out


def _bulging(parts: list[Part]) -> None:
    """Big eyes standing out: each eye and its pupil grown about the eye's centre and pushed outwards."""
    eyes = {p.name[3:]: p for p in parts if p.name.startswith("eye")}
    for side, eye in eyes.items():
        xs, ys, zs = zip(*eye.mesh[0])
        centre = (sum(xs) / len(xs), sum(ys) / len(ys), sum(zs) / len(zs))
        radius = (max(ys) - min(ys)) / 2
        out = 1.0 if centre[1] >= 0 else -1.0
        pupils = [p for p in parts if p.name == f"pupil{side}"]
        for part in [eye] + pupils:
            part.mesh = ([(centre[0] + (x - centre[0]) * 1.7, centre[1] + (y - centre[1]) * 1.7 + out * radius * 0.6,
                           centre[2] + (z - centre[2]) * 1.7 + radius * 0.25) for x, y, z in part.mesh[0]],
                         part.mesh[1])


def _fish(key: str, parts: list[Part], variant: dict) -> list[Part]:
    style = _fish_style(key)
    tail_len = style["tail_len"]
    if variant.get("tail") == "veil":
        for part in parts:
            if part.name == "tail":
                _veil(part, tail_len)
        tail_len *= 1.4
    if variant.get("tail") == "double":
        parts = _twin_tails(parts)
    if variant.get("eyes") == "bulging":
        _bulging(parts)
    if variant.get("tail") or variant.get("eyes"):
        parts = [_rewave(p, style, tail_len) for p in parts]
    return parts


# ---- birds, tables, vehicles ---------------------------------------------------------------------------------------

def _crest(parts: list[Part], size, color, rgb) -> list[Part]:
    """Three feathers standing on the head, leaning back: on the head part, else the front top of the body."""
    w, _d, h = size
    host = next((p for p in parts if p.name == "head"), None) or next((p for p in parts if p.name == "body"), None)
    if host is None:
        return parts
    front = [v for v in host.mesh[0] if v[0] > w * 0.12] or host.mesh[0]
    base = max(front, key=lambda v: v[2])
    quads = []
    for k, lean in enumerate((-0.25, 0.0, 0.25)):
        tall = min(h * 0.2, w * 0.1) * (1.0 - abs(lean))
        root = (base[0] - w * 0.03 * k, base[1], base[2] - h * 0.01)
        tip = (root[0] - w * 0.06, root[1] + lean * w * 0.12, root[2] + tall)
        quads.append(([root, (root[0] - w * 0.04, root[1], root[2]), tip, (tip[0] + w * 0.03, tip[1], tip[2])],
                      [(0, 1, 2, 3), (3, 2, 1, 0)]))
    parts.append(Part("crest", merge(*quads), host.material, tuple(rgb) if rgb else tint(color, 0.75),
                      smooth=False, shade={"thin": True}))
    return parts


def _table_legs(key: str, parts: list[Part], size, legs: int) -> list[Part]:
    """The frame (or the stem) of a table rebuilt with this many legs; the top as it was."""
    w, d, h = size
    old = next((p for p in parts if p.name in ("frame", "stem")), None)
    if old is None:
        return parts
    top_t = (0.04 if key == "table" else 0.035) * h / 0.75
    tall = h - top_t
    thick = 0.06 if key == "table" else min(w, d) * 0.07
    if legs == 1:
        mesh = merge(cylinder(min(w, d) * 0.05, tall - 0.04, (0, 0, 0.04), 16),
                     lathe([(0.0, 0.0), (min(w, d) * 0.3, 0.0), (min(w, d) * 0.08, 0.045), (0.0, 0.045)], 32,
                           cap_bottom=False, cap_top=False))
    elif key == "table_round":
        spots = [(math.cos(2 * math.pi * k / legs) * w * 0.34, math.sin(2 * math.pi * k / legs) * d * 0.34)
                 for k in range(legs)]
        mesh = merge(*[cylinder(thick / 2, tall, (x, y, 0.0), 12) for x, y in spots],
                     lathe([(w * 0.36, 0.0), (w * 0.36, 0.05)], 32, (0, 0, tall - 0.05), cap_bottom=False,
                           cap_top=False, sy=d / w))
    elif legs == 2:                                            # two trestles, one at each end
        mesh = merge(*[box(thick, d - 0.14, tall, (sx * (w / 2 - 0.1), 0, tall / 2)) for sx in (-1, 1)],
                     box(w - 0.2, 0.04, 0.06, (0, 0, tall * 0.3)))
    else:
        x0, y0 = w / 2 - 0.07, d / 2 - 0.07
        if legs == 3:
            spots = [(-x0, -y0), (-x0, y0), (x0, 0.0)]
        else:
            per_side = (legs + 1) // 2
            xs = [-x0 + 2 * x0 * k / (per_side - 1) for k in range(per_side)]
            spots = [(x, sy * y0) for sy in (-1, 1) for x in xs][:legs]
        apron = merge(*[box(w - 0.16, 0.025, 0.09, (0, sy * (d / 2 - 0.07), tall - 0.045)) for sy in (-1, 1)],
                      *[box(0.025, d - 0.16, 0.09, (sx * (w / 2 - 0.07), 0, tall - 0.045)) for sx in (-1, 1)])
        mesh = merge(*[box(thick, thick, tall, (x, y, tall / 2)) for x, y in spots], apron)
    legs_part = Part(old.name, mesh, old.material, old.color, smooth=False, bevel=0.004, shade=dict(old.shade))
    return [legs_part if p is old else p for p in parts]


def _two_tone(parts: list[Part], color, rgb) -> None:
    """The roof in a second colour (asked, else one that stands out); with no roof part, the upper body."""
    second = tuple(rgb) if rgb else contrast(color)
    roof = [p for p in parts if p.name in ("roof", "cabin")]
    for part in roof:
        part.color = second
    if not roof:
        for part in parts:
            if part.name in ("body", "hull", "fuselage", "frame"):
                _mark(part, "above", second, cut=0.55)


# ---- the one call ---------------------------------------------------------------------------------------------------

def apply(key: str, parts: list[Part], variant: dict | None, size, color, material: str = "") -> list[Part]:
    """The builder's parts with the variant made (unchanged for no variant or a key with no family)."""
    if not variant or not parts:
        return parts
    kind = family(key)
    colors = {name: tuple(rgb) for name, rgb in (variant.get("colors") or {}).items()
              if isinstance(rgb, (list, tuple)) and len(rgb) >= 3}
    if kind == "fish":
        parts = _fish(key, parts, variant)
    elif kind == "animal" and variant.get("eyes") == "bulging":
        for part in parts:
            if part.name.startswith("eye"):
                xs, ys, zs = zip(*part.mesh[0])
                c = (sum(xs) / len(xs), sum(ys) / len(ys), sum(zs) / len(zs))
                part.mesh = ([tuple(c[i] + (v[i] - c[i]) * 1.6 for i in range(3)) for v in part.mesh[0]],
                             part.mesh[1])
    if kind == "bird" and (variant.get("crest") or "crest" in colors):
        parts = _crest(parts, size, color, colors.get("crest"))
    if key in ("table", "table_round") and isinstance(variant.get("legs"), int):
        parts = _table_legs(key, parts, size, max(1, min(8, variant["legs"])))
    if kind == "vehicle" and (variant.get("two_tone") or "roof" in colors):   # a bus's roof: its upper body
        _two_tone(parts, color, colors.get("roof"))
    names = PART_NAMES.get(kind, {})
    for name, rgb in sorted(colors.items(), key=lambda pair: -len(names.get(pair[0], ()))):   # fins, then the tail
        if name in names:
            for part in parts:
                if _named(part, names[name]) and not part.name.startswith("pupil"):
                    part.color = rgb
    body = [p for p in parts if p.name == "body"] or parts[:1]
    if "belly" in colors:
        for part in body:
            _mark(part, "below", colors["belly"], cut=0.36)
    if "rim" in colors:
        for part in parts[:1]:
            _mark(part, "above", colors["rim"], cut=0.9)
    pattern = variant.get("pattern")
    if pattern in ("spots", "stripes"):
        rgb = variant.get("pattern_color") or contrast(color)
        main = MAIN_PARTS.get(kind, ())
        own = tuple(float(c) for c in tuple(color)[:3])
        for part in parts:
            if part.role or part.material in ("water", "glass", "emissive"):
                continue
            if _named(part, main) or tuple(float(c) for c in part.color[:3]) == own:
                kind_of = "dots" if pattern == "spots" and kind == "vessel" else pattern
                _mark(part, kind_of, rgb, axis=STRIPE_AXIS.get(kind, 0))
    return parts


def finish(parts: list[Part]) -> list[Part]:
    """The marks' density, set from their part's fitted size: about seven spots or stripes along the longest side."""
    for part in parts:
        marks = part.shade.get("marks")
        if not marks or not part.mesh[0]:
            continue
        (x0, y0, z0), (x1, y1, z1) = parts_bounds([part])
        dims = [round(max(1e-4, v), 5) for v in (x1 - x0, y1 - y0, z1 - z0)]
        longest = max(dims)
        done = []
        for kind, rgb, density, axis, cut in marks:
            if not density:
                density = {"spots": 6.0, "dots": 7.0, "stripes": 6.0}.get(kind, 1.0) / longest
            done.append([kind, rgb, round(density, 4), axis, cut, dims])
        part.shade = {**part.shade, "marks": done}
    return parts
