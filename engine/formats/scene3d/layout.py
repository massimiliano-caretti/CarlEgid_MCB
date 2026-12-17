"""
Where every object of a composed scene goes (pure Python, deterministic for a seed): the placement resolver of the
3D scene composer. Each object is a box of its real size (library.py) with its origin at the bottom centre; the
relations put the boxes ON a top surface, IN a container's inner volume, UNDER a table, NEXT TO / IN FRONT OF /
BEHIND / AROUND / ABOVE another object, or SCATTERED over the ground, so nothing floats and nothing intersects.

    stage = stage_for(kind, floor_items)        the setting's areas: ground, walls, ceiling, water, flight band, lane
    layout = place(stage, entries, seed)         -> Layout(placed, notes)

Conventions (the Blender side follows them): metres, +Z up; the camera looks from -Y towards +Y; an object's front
faces -Y (furniture, people, things) or it moves forward along +X (animals, vehicles), which `forward_deg` says;
`yaw` turns it about its vertical axis (degrees).
"""

from __future__ import annotations

import dataclasses
import math
import random
from dataclasses import dataclass, field

from engine.formats.scene3d.library import ITEMS, Item

Box = tuple[float, float, float, float, float, float]          # x0, y0, z0, x1, y1, z1
EPS = 0.004
ROOM = (5.0, 4.2, 2.7)                                          # default room: width (X), depth (Y), height
ROOM_MAX = (12.0, 9.0, 3.2)


@dataclass(frozen=True)
class Stage:
    kind: str
    area: tuple[float, float, float, float]                    # x0, y0, x1, y1: where things stand by default
    ground: bool = True                                         # things rest on a ground (not in space)
    snap: bool = False                                          # the ground is uneven: heights found in Blender
    walls: tuple[float, float, float, float] | None = None      # a room's inner walls
    ceiling: float = 0.0                                        # 0 = open sky
    fly: tuple[float, float] = (2.5, 12.0)                      # heights of flying things
    water: Box | None = None                                    # where swimmers swim (x0, y0, z0, x1, y1, z1)
    surface: float | None = None                                # height of a water surface floaters float on
    float_area: tuple[float, float, float, float] | None = None
    lanes: tuple[float, ...] = ()                               # y of the lanes vehicles drive on (towards +X)
    outdoor: bool = True
    view: int = 1                                               # the camera looks towards +Y (1) or -Y (-1)

    def as_plan(self) -> dict:
        data = {"kind": self.kind, "area": list(self.area), "outdoor": self.outdoor, "ground": self.ground}
        if self.walls:
            data["walls"] = list(self.walls)
            data["ceiling"] = self.ceiling
        if self.water:
            data["water"] = list(self.water)
        if self.lanes:
            data["lanes"] = list(self.lanes)
        return data


def stage_for(kind: str, footprint: float = 0.0) -> Stage:
    """The stage of a setting; a room grows with the floor area its furniture needs (footprint, m^2)."""
    if kind == "beach":
        # the camera stands inland and looks out to sea, as the beach's own camera does; things stand on the dry
        # sand around the people's track (y = 4)
        return Stage("beach", (-12.0, 1.5, 12.0, 9.0), snap=True, fly=(3.0, 12.0),
                     water=(-25.0, -40.0, -2.0, 25.0, -8.0, -0.4), surface=0.0,
                     float_area=(-20.0, -30.0, 20.0, -9.0), view=-1)
    if kind == "meadow":
        return Stage("meadow", (-10.0, -5.0, 10.0, 10.0), fly=(2.5, 14.0))
    if kind == "road":
        return Stage("road", (-12.0, 5.5, 12.0, 14.0), fly=(3.0, 16.0), lanes=(-1.75, 1.75))
    if kind == "street":
        return Stage("street", (-12.0, 4.6, 12.0, 6.8), fly=(4.0, 18.0), lanes=(-2.0, 2.0))
    if kind == "studio":
        return Stage("studio", (-3.0, -2.0, 3.0, 3.0), walls=(-5.0, -6.0, 5.0, 4.0), ceiling=6.0, fly=(1.0, 3.5),
                     outdoor=False)
    if kind == "space":
        return Stage("space", (-15.0, -8.0, 15.0, 15.0), ground=False, fly=(-6.0, 8.0), outdoor=False)
    if kind == "underwater":
        return Stage("underwater", (-8.0, -3.0, 8.0, 9.0), fly=(0.5, 5.5), water=(-12.0, -6.0, 0.3, 12.0, 12.0, 6.0),
                     surface=None, outdoor=False)
    # a room: the default size, larger when the furniture needs more floor (about a third of it covered at most)
    width, depth, height = ROOM
    grow = math.sqrt(max(1.0, footprint * 3.0 / (width * depth)))
    width, depth = min(ROOM_MAX[0], width * grow), min(ROOM_MAX[1], depth * grow)
    half_w, half_d = round(width / 2, 3), round(depth / 2, 3)
    return Stage("room", (-half_w + 0.15, -half_d + 0.15, half_w - 0.15, half_d - 0.15),
                 walls=(-half_w, -half_d, half_w, half_d), ceiling=height, fly=(1.3, height - 0.4), outdoor=False)


@dataclass
class Placed:
    """One object instance where it goes."""

    id: str
    entry: int                                    # index in the spec's objects list
    key: str
    size: tuple[float, float, float]
    location: tuple[float, float, float]          # bottom centre
    yaw: float = 0.0                              # degrees
    relation: str = ""
    support: str = ""                             # id of what it rests on / is inside ("" = the ground)
    ref: str = ""                                 # id of the object its relation names (around, above, next to...)
    snap: bool = False                            # its height is found on the uneven ground in Blender
    scale_note: str = ""

    @property
    def item(self) -> Item:
        return ITEMS[self.key]

    @property
    def box(self) -> Box:
        return box_of(self.location, self.size, self.yaw)

    @property
    def forward_deg(self) -> float:
        return forward_deg(self.item)


@dataclass
class Entry:
    """What the layout needs of one spec object (compose.py makes them from the resolved spec)."""

    index: int
    key: str
    size: tuple[float, float, float]
    count: int = 1
    where: str = ""
    of: int | None = None                         # the entry it relates to
    motion: str = "none"


@dataclass
class Layout:
    placed: list[Placed] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def by_id(self, ident: str) -> Placed | None:
        return next((p for p in self.placed if p.id == ident), None)

    def of_entry(self, index: int) -> list[Placed]:
        return [p for p in self.placed if p.entry == index]


def forward_deg(item: Item) -> float:
    """The direction an item faces at yaw 0, in degrees from +X: animals and vehicles +X, the rest -Y (the camera)."""
    return 0.0 if item.group in ("animal", "vehicle") else -90.0


def box_of(location, size, yaw: float = 0.0) -> Box:
    x, y, z = location
    w, d, h = size
    a = math.radians(yaw)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    hx, hy = (w * c + d * s) / 2, (w * s + d * c) / 2
    return (x - hx, y - hy, z, x + hx, y + hy, z + h)


def overlaps(a: Box, b: Box) -> bool:
    return (a[0] < b[3] - EPS and b[0] < a[3] - EPS and a[1] < b[4] - EPS and b[1] < a[4] - EPS
            and a[2] < b[5] - EPS and b[2] < a[5] - EPS)


def inside_rect(box: Box, rect) -> bool:
    return box[0] >= rect[0] - EPS and box[1] >= rect[1] - EPS and box[3] <= rect[2] + EPS and box[4] <= rect[3] + EPS


def spiral(cx: float, cy: float, step: float, rings: int = 14):
    """Candidate points: the centre, then rings of points further and further out (8 more per ring)."""
    yield cx, cy
    for ring in range(1, rings + 1):
        count = 8 * ring
        for k in range(count):
            angle = 2 * math.pi * k / count + (0.0 if ring % 2 else math.pi / count)
            yield cx + math.cos(angle) * step * ring, cy + math.sin(angle) * step * ring


def inner_region(container: Placed) -> dict | None:
    """The inner volume of a container instance, in world coordinates (None: not a container)."""
    inner = container.item.inner
    if not inner:
        return None
    x, y, z = container.location
    w, d, h = container.size
    top_water = z + container.item.water * h if container.item.water else None
    if inner[0] == "sphere":
        _shape, centre_z, radius = inner
        region = {"shape": "sphere", "centre": [x, y, z + centre_z * h], "radius": radius * min(w, d),
                  "zmin": z + 0.07 * h, "zmax": z + 0.96 * h}
    else:
        _shape, inset, bottom, top = inner
        region = {"shape": "box", "min": [x - w / 2 + inset * w, y - d / 2 + inset * d, z + bottom * h],
                  "max": [x + w / 2 - inset * w, y + d / 2 - inset * d, z + top * h]}
        if inner[0] == "cylinder":
            region["shape"] = "cylinder"
            region["centre"] = [x, y]
            region["radius"] = (0.5 - inset) * min(w, d)
            region["zmin"], region["zmax"] = region["min"][2], region["max"][2]
    if top_water is not None:
        region["water"] = top_water
    return _rounded(region)


def _rounded(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    return value


def region_half_extent(region: dict) -> tuple[float, float, float]:
    """Half sizes of the largest box that fits in a region (x, y, z)."""
    if region["shape"] == "sphere":
        r = region["radius"]
        low = max(region["zmin"], region["centre"][2] - r)
        high = min(region.get("water", region["zmax"]), region["zmax"], region["centre"][2] + r)
        return r * 0.62, r * 0.62, max(0.0, (high - low) / 2)
    if region["shape"] == "cylinder":
        r = region["radius"]
        high = min(region.get("water", region["zmax"]), region["zmax"])
        return r * 0.7, r * 0.7, max(0.0, (high - region["zmin"]) / 2)
    high = min(region.get("water", region["max"][2]), region["max"][2])
    return ((region["max"][0] - region["min"][0]) / 2, (region["max"][1] - region["min"][1]) / 2,
            max(0.0, (high - region["min"][2]) / 2))


class _Resolver:
    def __init__(self, stage: Stage, entries: list[Entry], seed: int):
        self.stage = stage
        self.entries = entries
        self.rng = random.Random(f"{seed}:layout")
        self.out = Layout()

    # ---- checks
    def free(self, box: Box, ignore: set[str] = frozenset()) -> bool:
        stage = self.stage
        if stage.walls and not stage.outdoor and stage.kind == "room":
            walls = stage.walls
            if not inside_rect(box, (walls[0] + 0.01, walls[1] + 0.01, walls[2] - 0.01, walls[3] - 0.01)):
                return False
            if stage.ceiling and box[5] > stage.ceiling - 0.01:
                return False
        return not any(overlaps(box, other.box) for other in self.out.placed if other.id not in ignore)

    def add(self, entry: Entry, number: int, location, size, yaw=0.0, relation="", support="", note="",
            ref: str = "") -> Placed:
        key = entry.key
        placed = Placed(id=f"{key}_{entry.index + 1}_{number + 1}", entry=entry.index, key=key,
                        size=tuple(round(v, 4) for v in size),
                        location=tuple(round(v, 4) for v in location), yaw=round(yaw, 3), relation=relation,
                        support=support, ref=ref, snap=self.stage.snap and not support, scale_note=note)
        if note:
            self.out.notes.append(note)
        self.out.placed.append(placed)
        return placed

    # ---- the ground and the walls
    def on_ground(self, entry: Entry, number: int, size, prefer=None, yaw=0.0, base=0.0):
        stage = self.stage
        x0, y0, x1, y1 = stage.area
        cx, cy = prefer or self.preferred(entry, size)
        step = max(0.05, min(2.0, 0.35 * max(size[0], size[1])))
        for px, py in spiral(cx, cy, step, rings=int(min(40, 2 + max(x1 - x0, y1 - y0) / step))):
            box = box_of((px, py, base), size, yaw)
            if inside_rect(box, stage.area) or not stage.ground:
                if self.free(box):
                    return (px, py, base)
        self.out.notes.append(f"{entry.key}: not enough free room, placed anyway")
        return (cx, cy, base)

    def preferred(self, entry: Entry, size) -> tuple[float, float]:
        x0, y0, x1, y1 = self.stage.area
        item = ITEMS[entry.key]
        cy = (y0 + y1) / 2
        if item.group == "building" or (item.group == "plant" and size[2] > 3):
            cy = y1 - size[1] / 2                                         # big things stand at the back
        if self.stage.kind == "room":
            cy = (y0 + y1) / 2 + 0.1 * (y1 - y0)
        return 0.0, min(y1 - size[1] / 2, max(y0 + size[1] / 2, cy))

    def against_wall(self, entry: Entry, number: int, size, hang: float = 0.0):
        walls = self.stage.walls
        w, d, h = size
        base = max(0.0, hang - h / 2) if hang else 0.0
        if hang and self.stage.ceiling:
            base = min(base, self.stage.ceiling - h - 0.1)
        options = [(0.0, walls[3] - d / 2 - 0.02, 0.0)]
        x_span = (walls[2] - walls[0]) / 2 - w / 2 - 0.1
        for k in range(1, 9):
            for sign in (-1, 1):
                x = sign * k * (w / 2 + 0.25) * 0.9
                if abs(x) <= x_span:
                    options.append((x, walls[3] - d / 2 - 0.02, 0.0))
        for side, yaw in ((walls[0] + d / 2 + 0.02, -90.0), (walls[2] - d / 2 - 0.02, 90.0)):
            for k in range(0, 6):
                y = walls[3] - w / 2 - 0.3 - k * (w / 2 + 0.2)
                if y - w / 2 > walls[1] + 0.6:
                    options.append((side, y, yaw))
        for x, y, yaw in options:
            if self.free(box_of((x, y, base), size, yaw)):
                return (x, y, base), yaw
        return self.on_ground(entry, number, size, base=base), 0.0

    # ---- relative places
    top_region = staticmethod(lambda ref: top_region(ref))

    def fit_scale(self, size, room_w: float, room_d: float, room_h: float | None = None) -> float:
        ratio = min(room_w / max(size[0], 1e-6), room_d / max(size[1], 1e-6),
                    (room_h / max(size[2], 1e-6)) if room_h else 1e9)
        return min(1.0, ratio * 0.95)

    def on(self, entry: Entry, number: int, ref: Placed, size, yaw=0.0):
        rect, z = self.top_region(ref)
        scale = self.fit_scale(size, rect[2] - rect[0], rect[3] - rect[1])
        note = ""
        if scale < 1.0:
            size = tuple(v * scale for v in size)
            note = f"{entry.key} made {scale:.2f}x smaller to fit on the {ref.key}"
        cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        step = max(0.01, 0.3 * max(size[0], size[1]))
        for px, py in spiral(cx, cy, step, rings=12):
            box = box_of((px, py, z), size, yaw)
            if inside_rect(box, rect) and self.free(box, {ref.id}):
                return (px, py, z), size, note
        return None, size, note

    def inside(self, entry: Entry, number: int, ref: Placed, size, moving: bool):
        region = inner_region(ref)
        hx, hy, hz = region_half_extent(region)
        scale = self.fit_scale(size, 2 * hx, 2 * hy, 2 * hz if hz > 0 else None)
        note = ""
        if scale < 1.0:
            size = tuple(v * scale for v in size)
            note = f"{entry.key} made {scale:.2f}x smaller to fit in the {ref.key}"
        if region["shape"] == "box":
            cx = (region["min"][0] + region["max"][0]) / 2
            cy = (region["min"][1] + region["max"][1]) / 2
            bottom = region["min"][2]
        else:
            cx, cy = region["centre"][0], region["centre"][1]
            bottom = region["zmin"] if region["shape"] != "sphere" else region["zmin"] + 0.02 * ref.size[2]
        z = bottom
        if moving:                                                   # swimmers start mid-water
            top = min(region.get("water", 1e9), region["zmax"] if "zmax" in region else region["max"][2])
            z = max(bottom, (bottom + top) / 2 - size[2] / 2)
        angle = 2 * math.pi * number / max(1, entry.count) + self.rng.uniform(0, 0.6)
        spread = min(hx, hy) * 0.45 if entry.count > 1 else 0.0
        return (cx + math.cos(angle) * spread, cy + math.sin(angle) * spread, z), size, note, region

    def beside(self, entry: Entry, number: int, ref: Placed, size, order: tuple[str, ...], yaw=0.0):
        rx0, ry0, rz0, rx1, ry1, _rz1 = ref.box
        w, d, _h = size
        gap = max(0.03, min(0.8, 0.12 * max(ref.size[0], ref.size[1], w, d)))
        support = self.out.by_id(ref.support) if ref.support else None
        rect = self.top_region(support)[0] if support and ref.relation == "on" else None
        for ring in range(0, 6):
            extra = ring * (max(w, d) + gap)
            spots = {
                "right": ((rx1 + gap + extra + w / 2), (ry0 + ry1) / 2),
                "left": ((rx0 - gap - extra - w / 2), (ry0 + ry1) / 2),
                "front": ((rx0 + rx1) / 2, ry0 - gap - extra - d / 2),
                "back": ((rx0 + rx1) / 2, ry1 + gap + extra + d / 2)}
            for side in order:
                x, y = spots[side]
                for shift in (0.0, 0.6, -0.6):
                    px = x + (shift * (rx1 - rx0) if side in ("front", "back") else 0.0)
                    py = y + (shift * (ry1 - ry0) if side in ("left", "right") else 0.0)
                    box = box_of((px, py, rz0), size, yaw)
                    if rect and not inside_rect(box, rect):
                        continue
                    if not rect and self.stage.ground and not inside_rect(box, self._wide_area()):
                        continue
                    if self.free(box):
                        return (px, py, rz0)
        return None

    def _wide_area(self):
        x0, y0, x1, y1 = self.stage.walls if self.stage.kind == "room" else self.stage.area
        if self.stage.outdoor:
            return (x0 - 15, y0 - 6, x1 + 15, y1 + 15)
        return (x0, y0, x1, y1)


def top_region(ref: Placed) -> tuple[tuple[float, float, float, float], float]:
    """The rectangle things rest on (world) and its height: the top, or a seat's front part."""
    w, d, h = ref.size
    top = ref.item.top
    local = (-w / 2 + 0.04 * w, -d / 2 + 0.04 * d, w / 2 - 0.04 * w, d / 2 - 0.04 * d)
    if top < 0.99:                                                  # a seat: its front part, away from the back
        local = (-w / 2 + 0.12 * w, -d / 2 + 0.06 * d, w / 2 - 0.12 * w, d / 2 - 0.32 * d)
    corners = [_rotate(px, py, ref.yaw) for px in (local[0], local[2]) for py in (local[1], local[3])]
    xs = [ref.location[0] + c[0] for c in corners]
    ys = [ref.location[1] + c[1] for c in corners]
    return (min(xs), min(ys), max(xs), max(ys)), ref.location[2] + top * h


def _rotate(x: float, y: float, yaw: float) -> tuple[float, float]:
    a = math.radians(yaw)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


MOVING = ("swim", "fly", "walk", "run", "drive", "ride", "path", "drift", "orbit")


def _order(entries: list[Entry]) -> list[Entry]:
    """Entries with what they relate to placed first (a reference loop is broken where it closes)."""
    done: list[Entry] = []
    seen: set[int] = set()

    def visit(entry: Entry, chain: set[int]):
        if entry.index in seen:
            return
        if entry.of is not None and entry.of not in chain:
            target = next((e for e in entries if e.index == entry.of), None)
            if target is not None:
                visit(target, chain | {entry.index})
        if entry.index not in seen:
            seen.add(entry.index)
            done.append(entry)

    for entry in entries:
        visit(entry, {entry.index})
    return done


def place(stage: Stage, entries: list[Entry], seed: int = 0) -> Layout:
    """Every entry's instances placed on the stage (see the module docstring)."""
    water_containers = [e for e in entries if ITEMS[e.key].inner and ITEMS[e.key].water]
    moved_in = []
    if water_containers and not stage.water:      # a swimmer with nowhere to swim goes into the bowl or the tank
        fixed = []
        for entry in entries:
            item = ITEMS[entry.key]
            swims = entry.motion == "swim" or (entry.motion == "none" and item.idle == "swim")
            if swims and entry.of is None and entry.where in ("", "scattered") and entry not in water_containers:
                container = water_containers[0]
                entry = dataclasses.replace(entry, where="in", of=container.index)
                moved_in.append(f"{entry.key}: put in the {container.key} (it needs water)")
            fixed.append(entry)
        entries = fixed
    resolver = _Resolver(stage, entries, seed)
    out = resolver.out
    out.notes.extend(moved_in)
    for entry in _order(entries):
        item = ITEMS[entry.key]
        refs = out.of_entry(entry.of) if entry.of is not None else []
        relation = entry.where
        swims = entry.motion == "swim" or (entry.motion == "none" and item.idle == "swim")
        if relation and relation != "scattered" and not refs:
            if entry.of is not None:
                out.notes.append(f"{entry.key}: {relation} what? the other object was not placed")
            relation = ""
        if relation == "in" and refs and not refs[0].item.inner:
            fallback = "next_to" if refs[0].item.group in ("building", "vehicle", "plant") else "on"
            out.notes.append(f"{entry.key}: the {refs[0].key} has no inside, placed {fallback.replace('_', ' ')} it")
            relation = fallback
        if relation == "under" and refs and not (refs[0].item.under and entry.size[2] <= refs[0].item.under *
                                                  refs[0].size[2] * 0.95):
            out.notes.append(f"{entry.key}: no room under the {refs[0].key}, placed next to it")
            relation = "next_to"
        for number in range(entry.count):
            _place_one(resolver, entry, number, relation, refs, swims)
    return out


def _place_one(resolver: _Resolver, entry: Entry, number: int, relation: str, refs: list[Placed],
               swims: bool) -> None:
    stage, out = resolver.stage, resolver.out
    item = ITEMS[entry.key]
    size = entry.size
    ref = refs[number % len(refs)] if refs else None
    if relation == "on" and ref is not None:
        spot, size2, note = resolver.on(entry, number, ref, size)
        if spot is not None:
            resolver.add(entry, number, spot, size2, relation="on", support=ref.id, note=note, ref=ref.id)
            return
        out.notes.append(f"{entry.key}: no free room on the {ref.key}, placed next to it")
        relation = "next_to"
    if relation == "in" and ref is not None:
        spot, size2, note, _region = resolver.inside(entry, number, ref, size, swims or entry.motion in MOVING)
        resolver.add(entry, number, spot, size2, relation="in", support=ref.id, note=note, ref=ref.id)
        return
    if relation == "under" and ref is not None:
        x0, y0, _z0, x1, y1, _z1 = ref.box
        inset = 0.15 * min(ref.size[0], ref.size[1])
        rect = (x0 + inset, y0 + inset, x1 - inset, y1 - inset)
        for px, py in spiral((x0 + x1) / 2, (y0 + y1) / 2, 0.3 * max(size[0], size[1]), rings=6):
            box = box_of((px, py, ref.location[2]), size)
            if inside_rect(box, rect) and resolver.free(box, {ref.id}):
                resolver.add(entry, number, (px, py, ref.location[2]), size, relation="under", support=ref.support,
                             ref=ref.id)
                return
        relation = "next_to"
    if relation == "around" and ref is not None:
        cx, cy = ref.location[0], ref.location[1]
        radius = max(ref.size[0], ref.size[1]) / 2 + max(0.05, 0.1 * max(size)) + max(size[0], size[1]) / 2
        for attempt in range(4):
            angle = -math.pi / 2 + 2 * math.pi * number / max(1, entry.count) + attempt * 0.2
            px, py = cx + math.cos(angle) * radius, cy + math.sin(angle) * radius
            yaw = math.degrees(angle + math.pi) - forward_deg(item)
            box = box_of((px, py, ref.location[2]), size, yaw)
            if resolver.free(box):
                resolver.add(entry, number, (px, py, ref.location[2]), size, yaw=yaw, relation="around",
                             support=ref.support, ref=ref.id)
                return
            radius += 0.15 * max(size)
        relation = "next_to"
    if relation == "above" and ref is not None:
        gap = max(0.15, 0.5 * size[2])
        z = ref.box[5] + gap
        if stage.ceiling and z + size[2] > stage.ceiling - 0.02:
            z = max(ref.box[5] + 0.02, stage.ceiling - size[2] - 0.02)
        angle = 2 * math.pi * number / max(1, entry.count)
        spread = 0.0 if entry.count == 1 else max(ref.size[0], ref.size[1]) * 0.35
        resolver.add(entry, number, (ref.location[0] + math.cos(angle) * spread,
                                     ref.location[1] + math.sin(angle) * spread, z), size, relation="above",
                     support="", ref=ref.id)
        return
    if relation in ("next_to", "in_front_of", "behind") and ref is not None:
        order = {"next_to": ("right", "left", "front", "back"), "in_front_of": ("front", "right", "left"),
                 "behind": ("back", "right", "left")}[relation]
        spot = resolver.beside(entry, number, ref, size, order)
        if spot is not None:
            on_support = ref.support if ref.relation == "on" else ""
            resolver.add(entry, number, spot, size, relation=relation, support=on_support, ref=ref.id)
            return
        out.notes.append(f"{entry.key}: no free room {relation.replace('_', ' ')} the {ref.key}")
    if relation == "scattered":
        if ref is not None:
            rect, z = resolver.top_region(ref)
        else:   # outdoors the land around is wide: scattered things fill it behind and beside the action
            x0, y0, x1, y1 = stage.area
            far = (y0, y1 + 12) if stage.view > 0 else (y0, y1)
            rect, z = ((x0 - 14, far[0], x1 + 14, far[1]) if stage.outdoor else stage.area), 0.0
        ignore = {ref.id} if ref is not None else set()
        for _ in range(80):
            px = resolver.rng.uniform(rect[0] + size[0] / 2, max(rect[0] + size[0] / 2, rect[2] - size[0] / 2))
            py = resolver.rng.uniform(rect[1] + size[1] / 2, max(rect[1] + size[1] / 2, rect[3] - size[1] / 2))
            yaw = resolver.rng.uniform(0, 360) if item.group in ("plant", "nature", "thing") else 0.0
            box = box_of((px, py, z), size, yaw)
            if resolver.free(box, ignore):
                resolver.add(entry, number, (px, py, z), size, yaw=yaw, relation="scattered",
                             support=ref.id if ref is not None else "", ref=ref.id if ref is not None else "")
                return
        out.notes.append(f"{entry.key}: no more free room to scatter")
        return
    _default(resolver, entry, number, size, swims)


def _default(resolver: _Resolver, entry: Entry, number: int, size, swims: bool) -> None:
    stage = resolver.stage
    item = ITEMS[entry.key]
    rng = resolver.rng
    if stage.kind == "room" and (item.hang or item.wall):
        spot, yaw = resolver.against_wall(entry, number, size, item.hang)
        resolver.add(entry, number, spot, size, yaw=yaw)
        return
    if item.floats and stage.surface is not None and stage.float_area:
        x0, y0, x1, y1 = stage.float_area
        prefer = ((x0 + x1) / 2 + number * size[0] * 1.6, y1 - size[1] - number * size[1] * 1.4)
        spot = (prefer[0], prefer[1], stage.surface - 0.25 * size[2])
        resolver.add(entry, number, spot, size)
        return
    if (swims or entry.motion == "swim") and stage.water:
        x0, y0, z0, x1, y1, z1 = stage.water
        school = resolver.out.of_entry(entry.index)
        if school:                                  # a school keeps together around its first fish
            first = school[0].location
            reach = max(size) * 2.5
            spot = (min(x1, max(x0, first[0] + rng.uniform(-reach, reach))),
                    min(y1, max(y0, first[1] + rng.uniform(-reach, reach))),
                    min(z1 - size[2], max(z0, first[2] + rng.uniform(-reach, reach) * 0.5)))
        else:
            spot = (rng.uniform(max(x0, -2.5), min(x1, 2.5)), rng.uniform(max(y0, 0.0), min(y1, 3.0)),
                    rng.uniform(z0 + 0.3, max(z0 + 0.3, min(z1, z0 + 2.2) - size[2])))
        resolver.add(entry, number, spot, size)
        return
    flies = entry.motion == "fly" or (entry.motion in ("none", "drift") and item.idle in ("fly", "drift")
                                      and item.group in ("animal", "vehicle", "sky"))
    if item.group == "sky" or flies or not stage.ground:
        z0, z1 = stage.fly
        if item.group == "sky":
            z0, z1 = (40.0, 70.0) if stage.outdoor else (z0, z1)
        if item.key in ("plane", "hot_air_balloon") and stage.outdoor:
            z0, z1 = 25.0, 60.0
        x0, y0, x1, y1 = stage.area
        for _ in range(60):
            px = rng.uniform(x0, x1)
            py = rng.uniform(y0, y1) + (20.0 if item.group == "sky" else 0.0)
            pz = rng.uniform(z0, max(z0, z1 - size[2]))
            if stage.kind == "space":
                py = rng.uniform(y0, y1)
            box = box_of((px, py, pz), size)
            if resolver.free(box):
                resolver.add(entry, number, (px, py, pz), size)
                return
        resolver.add(entry, number, ((x0 + x1) / 2, (y0 + y1) / 2, z0), size)
        return
    if item.group == "vehicle" and stage.lanes:
        lane = stage.lanes[number % len(stage.lanes)]
        x = -number * (size[0] + 6.0)
        yaw = 0.0 if lane < 0 else 180.0
        resolver.add(entry, number, (x, lane, 0.0), size, yaw=yaw)
        return
    prefer = None
    if number and resolver.out.of_entry(entry.index):
        last = resolver.out.of_entry(entry.index)[-1]
        prefer = (last.location[0], last.location[1])
    spot = resolver.on_ground(entry, number, size, prefer=prefer)
    resolver.add(entry, number, spot, size)
