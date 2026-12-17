"""
Open landscapes for the 3D scene composer (pure Python, deterministic for a seed): a forest, a lake, mountains,
hills, a river, alone or together ("a forest that opens onto a lake among mountains"), laid out round what happens in
them. The engine decides where every zone is, so the rules can be checked before Blender (no animal on the water, no
tree in the lake, the path clear); the landscape kit (blender_side/kits/landscape.py) builds what this plans.

    land = plan_land(features, steps, seed)       zones, the hero's route, the relief (Land)
    stage = land.stage(kind)                       the layout's stage: the clearing, the lake's water for swimmers
    flora(land, boxes, paths, seed, quality, pick) -> {"trees": [...], "grass": [...], ...}   after the layout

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
CAMERA_BAND = 18.0                   # metres on the camera's side of the route kept free (the follow shot stands there)
FLAT = 60.0                          # the flat ground round the action
MOUNTAINS_NEAR = 900.0
WATER_MARGIN = 2.5                   # no tree nearer the water than this
NEAR_TREES = 75.0                    # metres from the action: real (heavy) tree models nearer, light ones further
# how many of each kind of plant, by quality (the grass only near the camera, the heavy trees only near: LOD)
BUDGET = {"preview": {"trees": 50, "far_trees": 160, "grass": 3000, "ferns": 80, "rocks": 24},
          "standard": {"trees": 90, "far_trees": 320, "grass": 7000, "ferns": 180, "rocks": 40},
          "high": {"trees": 140, "far_trees": 520, "grass": 14000, "ferns": 320, "rocks": 60}}
GRASS_SPACING = 0.8                  # metres between grass clumps near the camera
GRASS_HEIGHT = (0.2, 0.42)           # metres: a clump of meadow grass (the models are made about this tall)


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
            return ry - CAMERA_BAND - margin <= y <= ry + CLEAR + margin
        if abs(x) <= 14.0 + margin:                           # the clearing and the camera in front of it
            return -40.0 - margin <= y <= 8.0 + margin
        return False

    def stage(self, kind: str):
        """
        The layout's stage: the dry clearing round E (up to a metre short of a lake's shore); the water of a lake (a
        box inscribed in it), else of a river where it passes nearest the clearing, for swimmers and boats.
        """
        from engine.formats.scene3d.layout import Stage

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
        return Stage(kind, (-12.0, -6.0, 12.0, SHORE - 1.0 if self.pools else 10.0), fly=(2.5, 16.0), water=water,
                     surface=surface, float_area=floats, wet=self)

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
        ry = rng.uniform(30.0, 42.0)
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
            woods.append((start - 90.0, -70.0, reach, 150.0, 1.0))
            woods.append((reach, -70.0, reach + 22.0, 150.0, 0.35))
        else:
            woods.append((-160.0, 14.0, 160.0, 170.0, 0.8))
            woods.append((-160.0, -60.0, -26.0, 14.0, 0.7))
            woods.append((26.0, -60.0, 160.0, 14.0, 0.7))
        if pools:                                            # the far shores wooded
            pool = pools[0]
            woods.append((pool.cx - pool.rx - 40.0, pool.cy - 10.0, pool.cx + pool.rx + 40.0,
                          pool.cy + pool.ry + 120.0, 0.9))
    else:
        woods.append((-200.0, 40.0, 200.0, 220.0, 0.06))         # a few trees far off, as in a meadow
    land.pools, land.streams, land.woods = tuple(pools), tuple(streams), tuple(woods)
    if "mountains" in features:
        land.mountains = {"near": MOUNTAINS_NEAR, "far": 4200.0, "height": round(rng.uniform(1100.0, 1500.0), 1),
                          "snow": round(rng.uniform(0.42, 0.52), 3), "seed": rng.randint(0, 9999)}
    return land


def _grid(rng: random.Random, x0: float, y0: float, x1: float, y1: float, spacing: float):
    """Jittered grid points (one per cell): an even, natural spread with no two closer than about spacing / 3."""
    nx, ny = max(1, int((x1 - x0) / spacing)), max(1, int((y1 - y0) / spacing))
    for i in range(nx):
        for j in range(ny):
            yield (x0 + (i + rng.uniform(0.15, 0.85)) * spacing, y0 + (j + rng.uniform(0.15, 0.85)) * spacing)


def _free(x: float, y: float, boxes, margin: float) -> bool:
    return not any(b[0] - margin <= x <= b[3] + margin and b[1] - margin <= y <= b[4] + margin for b in boxes)


def _near_first(points: list, cap: int, centre=(0.0, 0.0)) -> list:
    points.sort(key=lambda p: math.hypot(p[0] - centre[0], p[1] - centre[1]))
    return points[:cap]


def _action_distance(land: Land, x: float, y: float) -> float:
    """How far a point is from the route (or from E without one)."""
    if len(land.route) < 2:
        return math.hypot(x, y)
    return min(math.hypot(x - px, y - py) for px, py in land.route[::4] + [land.route[-1]])


def flora(land: Land, boxes, paths, seed: int, quality: str = "standard") -> dict:
    """
    Where the plants and rocks stand: trees in the woods (dense where the forest is, far apart elsewhere), grass
    clumps near the camera's view (LOD: none far away; real tree models within NEAR_TREES of the action, light
    ones beyond), ferns and bushes under the trees near the action, rocks along
    the shore and in the wood. Never in or by the water, never on the route or the camera's side of it, never on a
    placed object or an object's path. Each point is [x, y, variant 0-999, scale, yaw degrees]; the Blender side
    picks the model from the variant and fits it to `scale` metres of height.
    """
    rng = random.Random(f"{seed}:flora")
    budget = BUDGET.get(quality, BUDGET["standard"])
    walked = [(x, y) for path in paths for x, y, *_z in path]

    def ok(x, y, wet_margin, clear_margin=0.0, box_margin=1.0):
        if land.wet(x, y, wet_margin) or land.kept_clear(x, y, clear_margin):
            return False
        if not _free(x, y, boxes, box_margin):
            return False
        return all(math.hypot(x - px, y - py) > CLEAR for px, py in walked)

    trees = []
    for x0, y0, x1, y1, density in land.woods:
        spacing = 10.0 / math.sqrt(max(1e-3, density))
        for x, y in _grid(rng, x0, y0, x1, y1, spacing):
            if ok(x, y, WATER_MARGIN, 1.0, 2.0):
                trees.append([round(x, 2), round(y, 2), rng.randint(0, 999), round(rng.uniform(9.0, 17.0), 2),
                              round(rng.uniform(0, 360), 1)])
    centre = land.route[len(land.route) * 2 // 3] if land.route else (0.0, 12.0)
    near = [t for t in trees if _action_distance(land, t[0], t[1]) <= NEAR_TREES]
    far = [t for t in trees if _action_distance(land, t[0], t[1]) > NEAR_TREES]
    trees = _near_first(near, budget["trees"], centre)
    far_trees = _near_first(far, budget["far_trees"], centre)
    grass, ferns, rocks = [], [], []
    xs = [p[0] for p in land.route] or [0.0]
    gx0, gx1 = min(xs) - 25.0, max(xs) + 30.0
    for x, y in _grid(rng, gx0, -30.0, gx1, 42.0, GRASS_SPACING):
        base = land.route_y(x)
        base = 0.0 if base is None else base
        if not (base - 9.0 <= y <= base + 34.0):
            continue                                             # near the camera's view only
        if land.wet(x, y, 0.6) or not _free(x, y, boxes, 0.2):
            continue
        grass.append([round(x, 2), round(y, 2), rng.randint(0, 999), round(rng.uniform(*GRASS_HEIGHT), 2),
                      round(rng.uniform(0, 360), 1)])
    grass = _near_first(grass, budget["grass"], centre)
    wooded = [w for w in land.woods if w[4] >= 0.3]
    for x0, y0, x1, y1, _density in wooded:
        for x, y in _grid(rng, x0, y0, x1, y1, 4.5):
            if ok(x, y, 1.0, 0.5, 0.6):
                ferns.append([round(x, 2), round(y, 2), rng.randint(0, 999), round(rng.uniform(0.5, 1.3), 2),
                              round(rng.uniform(0, 360), 1)])
    ferns = _near_first(ferns, budget["ferns"], centre)
    for pool in land.pools:
        for k in range(40):
            a = 2 * math.pi * k / 40 + rng.uniform(-0.05, 0.05)
            r = 1.0 + rng.uniform(0.02, 0.09)
            x, y = pool.cx + pool.rx * r * math.cos(a), pool.cy + pool.ry * r * math.sin(a)
            if ok(x, y, 0.4, 0.5, 0.8) and rng.random() < 0.55:
                rocks.append([round(x, 2), round(y, 2), rng.randint(0, 999), round(rng.uniform(0.4, 1.6), 2),
                              round(rng.uniform(0, 360), 1)])
    for x0, y0, x1, y1, _density in wooded:
        for x, y in _grid(rng, x0, y0, x1, y1, 24.0):
            if ok(x, y, 1.0, 0.5, 1.0):
                rocks.append([round(x, 2), round(y, 2), rng.randint(0, 999), round(rng.uniform(0.5, 2.2), 2),
                              round(rng.uniform(0, 360), 1)])
    rocks = _near_first(rocks, budget["rocks"], centre)
    return {"trees": trees, "far_trees": far_trees, "grass": grass, "ferns": ferns, "rocks": rocks}
