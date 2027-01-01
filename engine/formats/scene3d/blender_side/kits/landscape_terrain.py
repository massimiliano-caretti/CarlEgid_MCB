"""
The relief of a landscape (pure numpy, no bpy: tested from the engine side): heights and zone weights of the
ground for the landscape plan (engine/formats/scene3d/landscape.py: Land.as_plan).

    height(x, y, plan) -> z                       numpy arrays in, numpy array out
    zones(x, y, z, plan, slope) -> {"forest", "shore", "rock", "snow", "wood", "alpine", "wet"}   weights 0-1 of
                                                  the ground's materials (slope: rise over run, else found by finite differences)
    axes(plan, quality) -> (xs, ys)               the grid: fine round the action, coarser out to the mountains

The ground is exactly flat (z 0) within FLAT_IN metres of the hero's route and of the clearing, so what the layout
placed stands on it and nothing needs a ray cast; it rolls into hills beyond FLAT_OUT. A lake's bed goes down from
its shore (the water's surface is the pool's level, a little below the flat ground: a low bank all round); a river
cuts its bed the same way. Mountains rise from the plan's `near` distance: ridged noise (sharp crests, soft valleys)
that grows to the plan's height at `near` + RISE metres, with a ring of foothills before them.
"""

from __future__ import annotations

import math

FLAT_IN = 22.0                       # metres from the route / the clearing where the ground is exactly flat
FLAT_OUT = 75.0                      # where the hills reach their full height
BANK = 10.0                          # metres: the bank's width outside a lake's water
SHORE_M = (1.5, 4.5)                 # metres from the water: pebbles, fading into the grass
WET_M = (0.3, 1.6)                   # metres from the water: the wet edge
FAR_STEP = 28.0                      # metres between the grid's lines out on the mountains
VALLEY_SIDES = 0.09                  # of the mountains' height: how high the valley's sides climb before them
RISE = 1800.0                        # metres over which the mountains grow to their height
FARTHER = 3500.0                     # metres from the action beyond which the grid's lines are FAR_STEP * 2.5 apart
SLOPE_STEP = 6.0                     # metres: the step of the slope's finite differences
CLEARING = 14.0                      # the clearing's radius round E when there is no route


def _smooth(edge0: float, edge1: float, x):
    import numpy as np

    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _hash(ix, iy, seed: int):
    """A deterministic pseudo-random value 0-1 per integer lattice point (vectorised)."""
    import numpy as np

    n = (ix.astype(np.int64) * 374761393 + iy.astype(np.int64) * 668265263 + seed * 2147483647) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFFFF).astype(np.float64) / float(0xFFFFFF)


def value_noise(x, y, scale: float, seed: int):
    """Smooth value noise in -1..1 with features `scale` metres apart."""
    import numpy as np

    u, v = x / scale, y / scale
    ix, iy = np.floor(u), np.floor(v)
    fx, fy = u - ix, v - iy
    sx, sy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a, b = _hash(ix, iy, seed), _hash(ix + 1, iy, seed)
    c, d = _hash(ix, iy + 1, seed), _hash(ix + 1, iy + 1, seed)
    return 2.0 * ((a + (b - a) * sx) * (1 - sy) + (c + (d - c) * sx) * sy) - 1.0


def _fbm(x, y, scale: float, seed: int, octaves: int = 4):
    total, amp, norm = 0.0, 1.0, 0.0
    for k in range(octaves):
        total = total + amp * value_noise(x, y, scale / (2 ** k), seed + 17 * k)
        norm += amp
        amp *= 0.5
    return total / norm


def _ridged(x, y, scale: float, seed: int, octaves: int = 5):
    """Ridged noise 0-1: sharp crests where the noise crosses zero, each octave weighted by the one before."""
    import numpy as np

    total, amp, weight, norm = 0.0, 1.0, 1.0, 0.0
    for k in range(octaves):
        ridge = 1.0 - np.abs(value_noise(x, y, scale / (2.1 ** k), seed + 31 * k))
        ridge = ridge * ridge * weight
        weight = np.clip(ridge * 1.6, 0.0, 1.0)
        total = total + amp * ridge
        norm += amp
        amp *= 0.48
    return total / norm


def _polyline_distance(x, y, points):
    """Distance (numpy) from every (x, y) to a polyline [(x, y), ...]."""
    import numpy as np

    best = np.full(np.shape(x), np.inf)
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        dx, dy = bx - ax, by - ay
        length2 = max(1e-9, dx * dx + dy * dy)
        u = np.clip(((x - ax) * dx + (y - ay) * dy) / length2, 0.0, 1.0)
        best = np.minimum(best, np.hypot(x - ax - u * dx, y - ay - u * dy))
    return best


def action_distance(x, y, plan: dict):
    """How far each point is from where things happen: the route, and the clearing round its end (or round E)."""
    import numpy as np

    route = plan.get("route") or []
    end = route[-1] if route else (0.0, 0.0)
    near = np.maximum(np.hypot(x - end[0], y - end[1]) - CLEARING, 0.0)
    if len(route) >= 2:
        near = np.minimum(near, _polyline_distance(x, y, route))
    return near


def _short(pool: dict) -> float:
    """A lake's shorter radius: metres along its shore become shares of its radius with it."""
    return max(1.0, min(float(pool["radii"][0]), float(pool["radii"][1])))


def _pool_radius(x, y, pool: dict):
    """The ellipse's normalised radius at each point: below 1 in the water."""
    import numpy as np

    cx, cy = pool["centre"]
    rx, ry = pool["radii"]
    return np.sqrt(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2)


def height(x, y, plan: dict):
    """The ground's height (module docstring)."""
    import numpy as np

    seed = int(plan.get("seed", 0)) % 100000
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    away = _smooth(FLAT_IN, FLAT_OUT, action_distance(x, y, plan))
    hills = float(plan.get("hills", 2.5))
    rolling = hills * (0.55 + _fbm(x, y, 140.0, seed + 1, 4)) + 0.35 * hills * _fbm(x, y, 37.0, seed + 2, 3)
    z = away * np.maximum(rolling, 0.0)
    mountains = plan.get("mountains")
    if mountains:
        near, top = float(mountains["near"]), float(mountains["height"])
        r = np.hypot(x, y * 0.85)
        grow = _smooth(near, near + RISE, r)
        ridged = _ridged(x, y, 1500.0, int(mountains.get("seed", 0)) + seed, 6)
        massif = 0.75 + 0.35 * value_noise(x, y, 3000.0, seed + 9)          # higher and lower stretches of the range
        foothills = _smooth(near * 0.55, near, r) * (1.0 - grow) * 0.12 * top * (0.5 + 0.5 * _fbm(x, y, 400.0, seed + 5))
        valley = float(mountains.get("valley", 0.0))     # the valley's sides climb from beyond the lake: the far
        sides = 0.0 if valley <= 0.0 else (               # woods stand on a slope, not in one row on the flat
            _smooth(valley, near * 0.6, r) * VALLEY_SIDES * top * (0.55 + 0.45 * _fbm(x, y, 260.0, seed + 6)))
        z = z + grow * top * (0.25 + 0.75 * ridged) * massif + foothills + sides
    for pool in plan.get("pools") or []:
        s = _pool_radius(x, y, pool)
        level, depth = float(pool["level"]), float(pool["depth"])
        bed = level - 0.3 - (depth - 0.3) * _smooth(1.0, 0.45, s)
        bank = _smooth(1.0, 1.0 + BANK / _short(pool), s)
        z = np.where(s < 1.0, bed, (level + 0.05) * (1.0 - bank) + z * bank)
    for river in plan.get("streams") or []:
        d = _polyline_distance(x, y, river["points"])
        half, level, depth = float(river["half"]), float(river["level"]), float(river["depth"])
        bed = level - 0.2 - (depth - 0.2) * _smooth(half, 0.25 * half, d)
        bank = _smooth(half, half * 2.2, d)
        z = np.where(d < half, np.minimum(z, bed), np.minimum(z, (level + 0.05) * (1.0 - bank) + z * bank))
    return z


def zones(x, y, z, plan: dict, slope=None) -> dict:
    """Weights 0-1 of the ground's materials at each point: forest floor under the woods, pebbles by the water,
    the mountains' wooded lower slopes, alpine meadows above the trees, rock above them and on every cliff, snow
    above the snow line where the slope holds it."""
    import numpy as np

    x, y, z = (np.asarray(v, dtype=np.float64) for v in (x, y, z))
    forest = np.zeros_like(x)
    for x0, y0, x1, y1, density in plan.get("woods") or []:
        if density < 0.3:
            continue
        inside = (_smooth(x0 - 4, x0 + 10, x) * (1 - _smooth(x1 - 10, x1 + 4, x)) *
                  _smooth(y0 - 4, y0 + 10, y) * (1 - _smooth(y1 - 10, y1 + 4, y)))
        forest = np.maximum(forest, inside * min(1.0, density))
    forest = forest * (1.0 - _smooth(FLAT_IN * 0.3, 0.0, action_distance(x, y, plan)) * 0.6)
    shore = np.zeros_like(x)
    wet = np.zeros_like(x)
    for pool in plan.get("pools") or []:
        s = _pool_radius(x, y, pool)
        r = _short(pool)
        shore = np.maximum(shore, 1.0 - _smooth(1.0 + SHORE_M[0] / r, 1.0 + SHORE_M[1] / r, s))
        wet = np.maximum(wet, 1.0 - _smooth(1.0 + WET_M[0] / r, 1.0 + WET_M[1] / r, s))
    for river in plan.get("streams") or []:
        d = _polyline_distance(x, y, river["points"])
        shore = np.maximum(shore, 1.0 - _smooth(float(river["half"]) * 1.2, float(river["half"]) * 1.8, d))
        wet = np.maximum(wet, 1.0 - _smooth(float(river["half"]) + WET_M[0], float(river["half"]) + WET_M[1], d))
    if slope is None:                                              # rise over run (a grid passes its own)
        step = SLOPE_STEP
        slope = np.hypot(height(x + step, y, plan) - height(x - step, y, plan),
                         height(x, y + step, plan) - height(x, y - step, plan)) / (2 * step)
    steep = _smooth(0.55, 0.95, slope)                             # cliffs show their rock
    rock = steep
    snow = wood = alpine = np.zeros_like(x)
    mountains = plan.get("mountains")
    if mountains:
        top = float(mountains["height"])
        z_ = z + 0.05 * top * value_noise(x, y, 260.0, 41)       # the zones' lines are never level
        rock = np.maximum(steep, _smooth(0.16 * top, 0.3 * top, z_))
        wood = _smooth(20.0, 80.0, z) * (1.0 - _smooth(0.07 * top, 0.13 * top, z_)) * (1.0 - steep)
        alpine = _smooth(0.06 * top, 0.12 * top, z_) * (1.0 - rock)   # meadows above the trees, below the rock
        line = float(mountains.get("snow", 0.66)) * top
        snow = _smooth(line, line + 0.08 * top, z + 0.06 * top * value_noise(x, y, 180.0, 77)) * \
            (1.0 - _smooth(0.7, 1.15, slope))                     # snow lies where the slope holds it
    return {"forest": forest, "shore": shore, "rock": rock, "snow": snow, "wood": wood, "alpine": alpine, "wet": wet}


def axes(plan: dict, quality: str) -> tuple[list[float], list[float]]:
    """Grid coordinates: about `fine` metres apart round the action and the lake, coarser out to the mountains."""
    fine = {"preview": 2.2, "standard": 1.5, "high": 1.0}.get(quality, 1.5)
    route = plan.get("route") or [(0.0, 0.0)]
    x_lo, x_hi = min(p[0] for p in route) - 60.0, max(p[0] for p in route) + 60.0
    y_hi = 90.0
    for pool in plan.get("pools") or []:
        y_hi = max(y_hi, pool["centre"][1] + pool["radii"][1] + 30.0)
        x_lo, x_hi = min(x_lo, pool["centre"][0] - pool["radii"][0] - 20), max(x_hi, pool["centre"][0] + pool["radii"][0] + 20)
    mountains = plan.get("mountains")
    reach = float(mountains["far"]) + 1500.0 if mountains else 6000.0

    def axis(lo: float, hi: float) -> list[float]:
        values: set[float] = set()
        far = FAR_STEP if mountains else 400.0
        spans = [(lo, hi, fine), (lo - 300.0, lo, fine * 6), (hi, hi + 300.0, fine * 6),
                 (-FARTHER, lo - 300.0, far), (hi + 300.0, FARTHER, far),
                 (-reach, -FARTHER, far * 2.5), (FARTHER, reach, far * 2.5)]
        for start, end, step in spans:
            if end <= start:
                continue
            count = max(1, int(math.ceil((end - start) / step)))
            values.update(round(start + (end - start) * i / count, 3) for i in range(count + 1))
        values.update((-20000.0, 20000.0))
        return sorted(values)

    return axis(x_lo, x_hi), axis(-80.0, y_hi)
