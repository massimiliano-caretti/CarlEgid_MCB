"""
Open landscapes for the 3D scene composer (pure Python, deterministic for a seed): a forest, a lake, mountains,
hills, a river, alone or together ("a forest that opens onto a lake among mountains"), laid out round what happens in
them. The engine decides where every zone is, so the rules can be checked before Blender (no animal on the water, no
tree in the lake, the path clear); the landscape kit (blender_side/kits/landscape.py) builds what this plans.

    land = plan_land(features, steps, seed)       zones, the hero's route, the relief (Land)
    stage = land.stage(kind)                       the layout's stage: the clearing, the lake's water for swimmers
    forest.flora(land, boxes, paths, seed, quality) -> {"trees": [...], "grass": [...], ...}   after the layout

Conventions (layout.py): metres, +Z up, the camera on the -Y side looking towards +Y. The action ends at the origin
E (the clearing): a hero's route comes from -X and ends there; the places of its sequence are zones along the route
(the forest where its first act is, the lake at the end, its near shore SHORE metres beyond E, the water on the far
side from the camera, so the hero is seen against it). Features the route does not reach are the scenery: a lake
behind the clearing, a forest behind and beside it (never between the camera and the action), a river across behind,
mountains far behind (their ridges from MOUNTAINS_NEAR metres), hills as the relief round the flat clearing.
The ground is flat (z 0) where things stand: FLAT metres round the route and the clearing; the lake's bed goes down
from its shore.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from engine.formats.scene3d import sequence as seq

SHORE = 5.0                          # metres from the clearing's middle to the lake's near shore
CLEAR = 3.0                          # the route's half width kept free of trees and rocks
CAMERA_BAND = 26.0                   # metres on the camera's side of the route kept free (the follow shot stands there:
#                                      compose_shot keeps the camera within CAMERA_BAND - CAMERA_ROOM of the route)
CAMERA_ROOM = 4.0
CLEARING_HALF = 14.0                 # the clearing round E without a route: its half width, and the camera's side
CLEARING_Y = (-40.0, 8.0)
STAGE_REACH = 30.0                   # metres from E the layout's stage may grow to (the ground is flat there)
FLAT = 60.0                          # the flat ground round the action
LAKE_RY = (85.0, 130.0)              # metres: a lake's half depth (its half width 1.5-1.9 times that): a lake, not a pond
FAR_WOOD = 380.0                     # metres of forest beyond a lake's far shore, up the valley's sides
VALLEY_FROM = 25.0                   # metres beyond the far shore where the valley's sides start to climb
VALLEY_MIN = 240.0                   # metres from the action: where they climb when there is no lake
MOUNTAINS_NEAR = 1600.0              # metres: far enough to read big (the haze), near enough to fill the view
# trees per 100 m^2 of each kind of wood (a forest's 3 is a tree every 33 m^2: a closed forest)
FOREST, THINNING, SHORES, SCENERY, SCATTERED = 3.0, 0.5, 2.2, 2.4, 0.06
OPENING = 30.0                       # metres over which the forest thins before the place it opens onto


@dataclass(frozen=True)
class Pool:
    """A lake: an ellipse of water whose surface is `level`, its bed `depth` below."""

    cx: float
    cy: float
    rx: float
    ry: float
    level: float = -0.12
    depth: float = 3.0

    def contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        rx, ry = self.rx + margin, self.ry + margin
        return rx > 0 and ry > 0 and ((x - self.cx) / rx) ** 2 + ((y - self.cy) / ry) ** 2 <= 1.0

    def as_plan(self) -> dict:
        return {"centre": [round(self.cx, 3), round(self.cy, 3)], "radii": [round(self.rx, 3), round(self.ry, 3)],
                "level": self.level, "depth": self.depth}


@dataclass(frozen=True)
class Stream:
    """A river: a band of water `half` metres each side of a polyline (x, y)."""

    points: tuple
    half: float = 4.0
    level: float = -0.15
    depth: float = 1.4

    def distance(self, x: float, y: float) -> float:
        best = 1e18
        for (ax, ay), (bx, by) in zip(self.points, self.points[1:]):
            dx, dy = bx - ax, by - ay
            u = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / max(1e-9, dx * dx + dy * dy)))
            best = min(best, math.hypot(x - ax - u * dx, y - ay - u * dy))
        return best

    def contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        return self.distance(x, y) <= self.half + margin

    def as_plan(self) -> dict:
        return {"points": [[round(x, 3), round(y, 3)] for x, y in self.points], "half": self.half,
                "level": self.level, "depth": self.depth}


@dataclass
class Land:
    features: tuple
    pools: tuple = ()
    streams: tuple = ()
    woods: tuple = ()                # (x0, y0, x1, y1, density: trees per 100 m^2)
    route: list = field(default_factory=list)          # the hero's path [(x, y)], from its start to E
    band: float = CAMERA_BAND        # metres kept open on the camera's side of the route
    hills: float = 2.0               # metres of the rolling relief round the flat ground
    mountains: dict | None = None
    seed: int = 0

    def wet(self, x: float, y: float, margin: float = 0.0) -> bool:
        return any(w.contains(x, y, margin) for w in self.pools + self.streams)

    def wet_box(self, box, margin: float = 0.0) -> bool:
        """Whether a box (x0, y0, ..., x1, y1, ...) touches water (its corners, its middle and its sides' middles)."""
        x0, y0, x1, y1 = box[0], box[1], box[3], box[4]
        xs, ys = (x0, (x0 + x1) / 2, x1), (y0, (y0 + y1) / 2, y1)
        return any(self.wet(x, y, margin) for x in xs for y in ys)

    def route_y(self, x: float) -> float | None:
        """The route's y at x (it goes along +X), None off its ends."""
        if not self.route or x < self.route[0][0] or x > self.route[-1][0]:
            return None
        for (ax, ay), (bx, by) in zip(self.route, self.route[1:]):
            if ax <= x <= bx:
                return ay + (by - ay) * (x - ax) / max(1e-9, bx - ax)
        return self.route[-1][1]

    def kept_clear(self, x: float, y: float, margin: float = 0.0) -> bool:
        """The route and the camera's side of it (the follow shot), or the clearing and the camera's side of it."""
        ry = self.route_y(x)
        if ry is not None:
            return ry - self.band - margin <= y <= ry + CLEAR + margin
        if abs(x) <= CLEARING_HALF + margin:                  # the clearing and the camera in front of it
            return CLEARING_Y[0] - margin <= y <= CLEARING_Y[1] + margin
        return False

    def stage(self, kind: str, footprint: float = 0.0):
        """
        The layout's stage: the dry clearing round E (up to a metre short of a lake's shore); the water of a lake (a
        box inscribed in it), else of a river where it passes nearest the clearing, for swimmers and boats.
        """
        from engine.formats.scene3d.layout import Stage, grown

        water = surface = floats = None
        if self.pools:
            pool = self.pools[0]
            hx, hy = pool.rx / math.sqrt(2) * 0.9, pool.ry / math.sqrt(2) * 0.9
            cx, cy, level, depth = pool.cx, pool.cy, pool.level, pool.depth
        elif self.streams:
            river = self.streams[0]
            cx, cy = min(river.points, key=lambda p: math.hypot(*p))
            hx = hy = river.half * 0.6
            level, depth = river.level, river.depth
        if self.pools or self.streams:
            water = (cx - hx, cy - hy, level - depth + 0.4, cx + hx, cy + hy, level - 0.15)
            surface, floats = level, (cx - hx, cy - hy, cx + hx, cy + hy)
        far = SHORE - 1.0 if self.pools else 10.0
        x0, y0, x1, y1 = grown((-12.0, -6.0, 12.0, far), footprint)     # more room for more (layout.grown), on the
        area = (max(x0, -STAGE_REACH), max(y0, -STAGE_REACH), min(x1, STAGE_REACH), min(y1, far))  # flat ground
        return Stage(kind, area, fly=(2.5, 16.0), water=water, surface=surface, float_area=floats, wet=self)

    def end_at(self, x: float, y: float) -> None:
        """The route moved so it ends where the layout put its hero (the clearing's middle, give or take)."""
        if self.route:
            ex, ey = self.route[-1]
            self.route = [(round(px + x - ex, 4), round(py + y - ey, 4)) for px, py in self.route]

    def as_plan(self) -> dict:
        data = {"features": list(self.features), "hills": self.hills, "flat": FLAT,
                "pools": [p.as_plan() for p in self.pools], "streams": [s.as_plan() for s in self.streams],
                "woods": [[round(v, 3) for v in w] for w in self.woods]}
        if self.route:
            data["route"] = [[round(x, 3), round(y, 3)] for x, y in self.route]
        if self.mountains:
            data["mountains"] = dict(self.mountains)
        return data


def _curve(length: float, seed: int) -> list[tuple[float, float]]:
    """A gentle route of the given length along +X ending at E, coming a little from the camera's side."""
    rng = random.Random(f"{seed}:route")
    bend, wiggle = rng.uniform(0.10, 0.16), rng.uniform(0.6, 1.4)
    raw = []
    for k in range(65):
        u = k / 64
        raw.append((-(1 - u), -bend * (1 - u) ** 2 + 0.012 * wiggle * math.sin(math.pi * 3 * u) * (1 - u)))
    arc = sum(math.dist(a, b) for a, b in zip(raw, raw[1:]))
    scale = length / max(1e-9, arc)
    return [(round(x * scale, 4), round(y * scale, 4)) for x, y in raw]


def _point_at(route: list, distance: float) -> tuple[float, float]:
    left = distance
    for a, b in zip(route, route[1:]):
        seg = math.dist(a, b)
        if left <= seg:
            t = left / max(1e-9, seg)
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        left -= seg
    return route[-1]


def plan_land(features, steps: list | None = None, seed: int = 0) -> Land:
    """The zones of a landscape round the action (module docstring). steps: the hero's timed sequence (or None)."""
    features = tuple(dict.fromkeys(f for f in features))
    rng = random.Random(f"{seed}:land")
    steps = list(steps or [])
    points = seq.profile(steps)
    route: list = []
    total = seq.length(steps) if steps else 0.0
    if total > 1.0:
        route = _curve(total, seed)
    land = Land(features=features, route=route, seed=seed, hills=9.0 if "hills" in features else 2.5)
    pools, streams, woods = [], [], []
    if "lake" in features:
        ry = rng.uniform(*LAKE_RY)
        rx = ry * rng.uniform(1.5, 1.9)
        pools.append(Pool(cx=round(rx * 0.12, 3), cy=round(SHORE + ry, 3), rx=round(rx, 3), ry=round(ry, 3)))
    if "river" in features:
        far = pools[0].cy - pools[0].ry if pools else 0.0
        y0 = 12.0 if not pools else far + 4.0
        pts = []
        for k in range(41):
            x = -260.0 + 13.0 * k
            if pools and x > pools[0].cx - pools[0].rx * 0.6:
                break                                        # it flows into the lake
            pts.append((x, y0 + 6.0 * math.sin(x / 37.0 + rng.uniform(0, 0.3)) + (0.0 if not pools else 0.02 * x)))
        if pools:
            pts.append((pools[0].cx - pools[0].rx * 0.6, pools[0].cy))
        streams.append(Stream(points=tuple((round(x, 3), round(y, 3)) for x, y in pts),
                              half=round(rng.uniform(3.0, 5.0), 2)))
    if "forest" in features:
        reach = None
        if route:
            where = next((s for s in steps if s.travel and s.place == "forest"), None)
            if where is not None or steps[0].place in ("", "forest"):
                end_t = where.t1 if where is not None else steps[0].t1
                reach = _point_at(route, seq.gone(points, end_t))[0]
        if reach is not None:                                # the forest the route runs through, then thinning
            start = route[0][0]
            woods.append((start - 90.0, -70.0, reach, 150.0, FOREST))
            woods.append((reach, -70.0, reach + OPENING, 150.0, THINNING))     # the forest opens onto the place
        else:
            woods.append((-160.0, 14.0, 160.0, 170.0, SCENERY))
            woods.append((-160.0, -60.0, -26.0, 14.0, SCENERY * 0.85))
            woods.append((26.0, -60.0, 160.0, 14.0, SCENERY * 0.85))
        if pools:                                            # the far shores wooded
            pool = pools[0]
            woods.append((pool.cx - pool.rx - 40.0, pool.cy - 10.0, pool.cx + pool.rx + 40.0,
                          pool.cy + pool.ry + FAR_WOOD, SHORES))
    else:
        woods.append((-200.0, 40.0, 200.0, 220.0, SCATTERED))   # a few trees far off, as in a meadow
    land.pools, land.streams, land.woods = tuple(pools), tuple(streams), tuple(woods)
    if "mountains" in features:
        land.mountains = {"near": MOUNTAINS_NEAR, "far": 6000.0, "height": round(rng.uniform(1300.0, 1800.0), 1),
                          "snow": round(rng.uniform(0.42, 0.52), 3), "seed": rng.randint(0, 9999),
                          "valley": round(max([p.cy + p.ry + VALLEY_FROM for p in pools] + [VALLEY_MIN]), 1)}
    return land
