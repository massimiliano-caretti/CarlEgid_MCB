"""
A landscape's plants and stones, planned engine side (numpy, deterministic for a seed): where every tree, sapling,
bush, fern, grass clump, log, rock, pebble and reed of landscape.Land stands. The landscape kit instances them
(blender_side/kits/landscape_flora.py: one point cloud per kind, the installed models picked by `variant`).

    flora(land, boxes, paths, seed, quality, engine) -> {kind: [[x, y, variant 0-999, size, yaw degrees], ...]}

`size` is the height in metres for the trees, saplings, ferns, grass and rocks (the model is fitted to it), and a
factor of the model's own size for the "real" kinds of compose_landscape.FORMS (a bush, a log, a pebble keep
their proportions).

A forest, not rows: the trees of a wood come in clumps (a Thomas cluster process: clump centres, trees spread round
them, some alone), never nearer each other than TREE_GAP; conifers and broadleaves in stands (a smooth noise field
decides which, broadleaves more where the wood thins); saplings in the gaps; bushes and ferns under the trees and
along the path's edge; logs and stumps on the forest floor; trees close along the far side of the hero's route, so
it runs between them (the camera's side stays open: landscape.Land.kept_clear). Near the action the real models,
beyond NEAR_TREES lighter ones (LOD). Every kind has a budget by quality, filled nearest the action first (the
route's whole length, not one point). The water, the route, the camera's side, the placed objects and their paths
are masked out in one vectorised pass (a few milliseconds: the composer runs on the engine's event loop).
"""

from __future__ import annotations

import math

import numpy as np

from engine.formats.scene3d.blender_side.kits.landscape_terrain import value_noise

CLEAR = 3.0                          # the route's half width kept free of trees and rocks (landscape.CLEAR)
WATER_MARGIN = 2.5                   # no tree nearer the water than this
SETBACK = 14.0                       # metres: how much further back from the water a stretch of the treeline stands
NEAR_TREES = 75.0                    # metres from the action: real (heavy) tree models nearer, light ones further
TREE_GAP = 3.2                       # metres: two trunks never nearer
CLUMP = 5.5                          # metres: the spread of a clump of trees round its centre
CLUMP_SIZE = 4.0                     # trees per clump on average
LONE = 0.3                           # the share of a wood's trees standing alone (no clump)
OVERSAMPLE = 1.7                     # candidates per tree kept (the masks and the gap take the rest)
# heights in metres of each kind of tree
HEIGHT = {"trees": (15.0, 26.0), "broadleaves": (9.0, 15.0), "saplings": (1.6, 4.8), "far_trees": (9.0, 23.0)}
BROADLEAF = (0.12, 0.5)              # broadleaves' share of a dense wood's trees, and of a thinning one
EDGE_SPACING = (5.0, 11.0)           # metres between the trees standing along the route's far side
EDGE_SHARE = 0.55                    # a tree at a wood's very edge is this share of the height of one inside it
EDGE_DEPTH = 30.0                    # metres into the wood where the trees reach their full height
TREELINE = 8.0                       # far trees: a metre into the wood counts as this many metres further away
BUDGET = {"preview": {"trees": 90, "broadleaves": 30, "saplings": 40, "far_trees": 1500, "shrubs": 60, "ferns": 120,
                      "deadwood": 10, "grass": 9000, "rocks": 24, "pebbles": 120, "reeds": 60},
          "standard": {"trees": 150, "broadleaves": 50, "saplings": 80, "far_trees": 2600, "shrubs": 120,
                       "ferns": 260, "deadwood": 18, "grass": 16000, "rocks": 40, "pebbles": 260, "reeds": 140},
          "high": {"trees": 220, "broadleaves": 80, "saplings": 140, "far_trees": 4000, "shrubs": 220, "ferns": 420,
                   "deadwood": 30, "grass": 26000, "rocks": 60, "pebbles": 420, "reeds": 260}}
EEVEE = {"trees": 0.6, "broadleaves": 0.6, "saplings": 0.6, "far_trees": 0.3}   # of the budget, for EEVEE
# metres of a body's reach round its point per unit of its size (the height of a normalised model, the factor of a
# real one): what keeps clear of the route besides CLEAR
REACH = {"rocks": 0.8, "deadwood": 3.0, "shrubs": 1.0, "saplings": 0.3, "trees": 0.06, "broadleaves": 0.08}
GRASS_SPACING = 0.6                  # metres between grass clumps near the camera
GRASS_BAND = (24.0, 34.0)            # metres before (the camera's side, landscape.CAMERA_BAND) and beyond the route
GRASS_HEIGHT = (0.2, 0.42)           # metres: a clump of meadow grass
REED_HEIGHT = (0.9, 1.7)
SHALLOW = 0.06                       # of a lake's radius: the shallow margin reeds stand in
OPEN_SHORE = 12.0                    # metres each side of where the action ends: the shore stays open (the view)


def _rng(seed: int, name: str) -> np.random.Generator:
    return np.random.default_rng(abs(hash_of(f"{seed}:{name}")))


def hash_of(text: str) -> int:
    """A stable integer of a text (Python's own hash changes between runs)."""
    value = 2166136261
    for byte in text.encode():
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value


# ---- masks ------------------------------------------------------------------------------------------------------

def wet(land, x, y, margin=0.0):
    """Whether each point is in a lake or a river (vectorised Land.wet; margin: metres, one or one per point)."""
    out = np.zeros(np.shape(x), dtype=bool)
    for pool in land.pools:
        rx, ry = np.maximum(pool.rx + margin, 1e-6), np.maximum(pool.ry + margin, 1e-6)
        out |= (((x - pool.cx) / rx) ** 2 + ((y - pool.cy) / ry) ** 2 <= 1.0) & (pool.rx + margin > 0)
    for river in land.streams:
        out |= polyline_distance(x, y, river.points) <= river.half + margin
    return out


def coarse(points, step: float = 4.0) -> list:
    """A polyline with its points at least `step` metres apart (its ends kept): distances to a smooth route within
    centimetres, many times faster."""
    points = [tuple(p[:2]) for p in points]
    if len(points) <= 2:
        return points
    out = [points[0]]
    for p in points[1:-1]:
        if math.dist(p, out[-1]) >= step:
            out.append(p)
    out.append(points[-1])
    return out


def polyline_distance(x, y, points):
    best = np.full(np.shape(x), np.inf)
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        dx, dy = bx - ax, by - ay
        u = np.clip(((x - ax) * dx + (y - ay) * dy) / max(1e-9, dx * dx + dy * dy), 0.0, 1.0)
        best = np.minimum(best, np.hypot(x - ax - u * dx, y - ay - u * dy))
    return best


def kept_clear(land, x, y, margin: float = 0.0):
    """Vectorised Land.kept_clear: the route and the camera's side of it, or the clearing and the camera's side."""
    from engine.formats.scene3d.landscape import CLEARING_HALF, CLEARING_Y

    out = np.zeros(np.shape(x), dtype=bool)
    if len(land.route) >= 2:
        rx = np.array([p[0] for p in land.route])
        ry = np.array([p[1] for p in land.route])
        on = (x >= rx[0]) & (x <= rx[-1])
        base = np.interp(x, rx, ry)
        out |= on & (y >= base - land.band - margin) & (y <= base + CLEAR + margin)
        rest = ~on
    else:
        rest = np.ones(np.shape(x), dtype=bool)
    out |= rest & (np.abs(x) <= CLEARING_HALF + margin) & (y >= CLEARING_Y[0] - margin) & (y <= CLEARING_Y[1] + margin)
    return out


def action_distance(land, x, y):
    """How far each point is from the route (or from E without one)."""
    if len(land.route) < 2:
        return np.hypot(x, y)
    return polyline_distance(x, y, coarse(land.route))


def _usable(land, x, y, boxes, walked, wet_margin: float, clear_margin: float, box_margin: float):
    keep = ~wet(land, x, y, wet_margin) & ~kept_clear(land, x, y, clear_margin)
    for b in boxes:
        keep &= ~((x >= b[0] - box_margin) & (x <= b[3] + box_margin) & (y >= b[1] - box_margin) &
                  (y <= b[4] + box_margin))
    for path in walked:
        if len(path) >= 2:
            keep &= polyline_distance(x, y, path) > CLEAR
        elif path:
            keep &= np.hypot(x - path[0][0], y - path[0][1]) > CLEAR
    return keep


# ---- scatter ----------------------------------------------------------------------------------------------------

def clumps(rng, x0: float, y0: float, x1: float, y1: float, count: int, spread: float = CLUMP,
           size: float = CLUMP_SIZE, lone: float = LONE):
    """About `count` points in the box, in clumps (a Thomas process) with a share of lone ones."""
    count = max(0, int(count))
    if count == 0 or x1 <= x0 or y1 <= y0:
        return np.zeros(0), np.zeros(0)
    alone = int(round(count * lone))
    parents = max(1, int(round((count - alone) / size)))
    px, py = rng.uniform(x0, x1, parents), rng.uniform(y0, y1, parents)
    which = rng.integers(0, parents, count - alone)
    cx = px[which] + rng.normal(0.0, spread, count - alone)
    cy = py[which] + rng.normal(0.0, spread, count - alone)
    x = np.concatenate([cx, rng.uniform(x0, x1, alone)])
    y = np.concatenate([cy, rng.uniform(y0, y1, alone)])
    inside = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
    return x[inside], y[inside]


def spaced(x, y, gap: float, taken=None) -> np.ndarray:
    """The indices of the points kept, in their order, so no two kept (nor one kept and one `taken`) are nearer
    than `gap`: the first point of each grid cell (cells `gap` wide), then of each pair of neighbouring cells nearer
    than `gap` the later one goes (vectorised: a forest's thousands of candidates in a few milliseconds)."""
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    if len(x) == 0:
        return np.zeros(0, dtype=np.int64)
    held = np.asarray(taken if taken is not None and len(taken) else np.zeros((0, 2)), dtype=np.float64)
    ax, ay = np.concatenate([held[:, 0], x]), np.concatenate([held[:, 1], y])
    rank = np.concatenate([np.full(len(held), -1), np.arange(len(x))])     # what is taken always stays
    i = np.floor((ax - ax.min()) / gap).astype(np.int64) + 1
    j = np.floor((ay - ay.min()) / gap).astype(np.int64) + 1
    cell = i * (j.max() + 2) + j
    order = np.lexsort((rank, cell))
    first = order[np.concatenate([[True], cell[order][1:] != cell[order][:-1]])]
    owner = np.full((i.max() + 2, j.max() + 2), -1, dtype=np.int64)
    owner[i[first], j[first]] = first
    alive = np.zeros(len(ax), dtype=bool)
    alive[first] = True
    for di, dj in ((1, 0), (0, 1), (1, 1), (1, -1)):
        other = owner[i[first] + di, j[first] + dj]
        a, b = first[other >= 0], other[other >= 0]
        clash = (ax[a] - ax[b]) ** 2 + (ay[a] - ay[b]) ** 2 < gap * gap
        a, b = a[clash], b[clash]
        alive[np.where(rank[a] > rank[b], a, b)] = False
    alive &= rank >= 0
    return np.sort(rank[alive])


def edge_depth(land, x, y):
    """Metres from each point to the nearest edge of its wood (the wood's border, the water's shore)."""
    depth = np.zeros(np.shape(x))
    for x0, y0, x1, y1, _density in land.woods:
        inside = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
        depth = np.where(inside, np.maximum(depth, np.minimum.reduce([x - x0, x1 - x, y - y0, y1 - y])), depth)
    for pool in land.pools:
        s = np.sqrt(((x - pool.cx) / pool.rx) ** 2 + ((y - pool.cy) / pool.ry) ** 2)
        depth = np.minimum(depth, np.maximum(0.0, (s - 1.0) * min(pool.rx, pool.ry)))
    return depth


def _points(rng, x, y, low: float, high: float, skew: float = 1.0, grown=None) -> list:
    """[[x, y, variant, size, yaw]] rows: sizes between low and high (skew > 1: more of the small ones); `grown`
    (0-1 per point) scales the size from EDGE_SHARE to whole (the trees at a wood's edge are lower)."""
    n = len(x)
    size = low + (high - low) * rng.random(n) ** skew
    if grown is not None:
        size = size * (EDGE_SHARE + (1.0 - EDGE_SHARE) * grown)
    variant = rng.integers(0, 1000, n)
    yaw = rng.uniform(0.0, 360.0, n)
    rows = np.stack([np.round(x, 2), np.round(y, 2), variant, np.round(size, 2), np.round(yaw, 1)], axis=1)
    return [[a, b, int(v), s, w] for a, b, v, s, w in rows.tolist()]


def _nearest(land, x, y, cap: int):
    order = np.argsort(action_distance(land, x, y), kind="stable")[:max(0, cap)]
    return x[order], y[order]


def _edge(land, rng, dense):
    """Trees along the far side of the route where it runs through a dense wood: it runs between them."""
    if len(land.route) < 2:
        return np.zeros(0), np.zeros(0)
    xs, ys = [], []
    start, end = land.route[0][0], land.route[-1][0]
    at = start + rng.uniform(0.0, EDGE_SPACING[0])
    while at < end:
        base = float(np.interp(at, [p[0] for p in land.route], [p[1] for p in land.route]))
        if any(w[0] <= at <= w[2] and w[1] <= base <= w[3] for w in dense):
            xs.append(at + rng.uniform(-1.0, 1.0))
            ys.append(base + CLEAR + rng.uniform(1.0, 7.0))
        at += rng.uniform(*EDGE_SPACING)
    return np.asarray(xs), np.asarray(ys)


def _trees(land, rng, boxes, walked, budget):
    """The woods' trees: (conifers near, broadleaves near, saplings, far trees)."""
    dense = [w for w in land.woods if w[4] >= 1.0]
    ex, ey = _edge(land, rng, dense)
    xs, ys = [ex], [ey]
    for x0, y0, x1, y1, density in land.woods:
        count = (x1 - x0) * (y1 - y0) * density / 100.0 * OVERSAMPLE
        x, y = clumps(rng, x0, y0, x1, y1, min(count, 6000))
        xs.append(x)
        ys.append(y)
    x, y = np.concatenate(xs), np.concatenate(ys)
    first = action_distance(land, x, y)
    first[:len(ex)] = -1.0                            # the route's edge trees first, then nearest the action
    setback = WATER_MARGIN + SETBACK * np.clip(value_noise(x, y, 30.0, land.seed % 100000 + 3), 0.0, 1.0)
    keep = _usable(land, x, y, boxes, walked, setback, 1.0, 2.0)      # an uneven treeline along the shore
    order = np.argsort(first[keep], kind="stable")
    x, y = x[keep][order], y[keep][order]
    kept = spaced(x, y, TREE_GAP)
    x, y = x[kept], y[kept]
    near = action_distance(land, x, y) <= NEAR_TREES
    thin = np.zeros(len(x))
    for x0, y0, x1, y1, density in land.woods:          # the thinner the wood, the more broadleaves
        inside = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
        thin = np.where(inside & (thin == 0), 1.0 / (1.0 + density), thin)
    stands = 0.5 + 0.5 * value_noise(x, y, 60.0, land.seed % 100000 + 7)
    share = BROADLEAF[0] + (BROADLEAF[1] - BROADLEAF[0]) * np.clip(2.0 * thin - 0.5, 0.0, 1.0)
    broad = stands < share * 1.6
    tx, ty = _nearest(land, x[near & ~broad], y[near & ~broad], budget["trees"])
    bx, by = _nearest(land, x[near & broad], y[near & broad], budget["broadleaves"])
    fx, fy = x[~near], y[~near]                       # far: the treelines first (what is seen across open ground
    order = np.argsort(TREELINE * edge_depth(land, fx, fy) + action_distance(land, fx, fy), kind="stable")
    fx, fy = fx[order][:budget["far_trees"]], fy[order][:budget["far_trees"]]     # or water), then the nearest
    standing = np.stack([np.concatenate([tx, bx]), np.concatenate([ty, by])], axis=1) if len(tx) + len(bx) else \
        np.zeros((0, 2))
    sx, sy = np.zeros(0), np.zeros(0)
    for x0, y0, x1, y1, _density in dense:            # young trees in the gaps of the forest
        a, b = clumps(rng, x0, y0, x1, y1, min(4000, (x1 - x0) * (y1 - y0) / 100.0 * 1.5), spread=4.0)
        sx, sy = np.concatenate([sx, a]), np.concatenate([sy, b])
    keep = _usable(land, sx, sy, boxes, walked, WATER_MARGIN, 1.0, 1.5) & \
        (action_distance(land, sx, sy) <= NEAR_TREES)
    sx, sy = _nearest(land, sx[keep], sy[keep], budget["saplings"] * 3)
    kept = spaced(sx, sy, 2.4, taken=standing.tolist())[:budget["saplings"]]
    def grown(px, py):
        t = np.clip(edge_depth(land, px, py) / EDGE_DEPTH, 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    return {"trees": _points(rng, tx, ty, *HEIGHT["trees"], skew=0.8, grown=grown(tx, ty)),
            "broadleaves": _points(rng, bx, by, *HEIGHT["broadleaves"]),
            "saplings": _points(rng, sx[kept], sy[kept], *HEIGHT["saplings"], skew=1.4),
            "far_trees": _points(rng, fx, fy, *HEIGHT["far_trees"], skew=0.9, grown=grown(fx, fy))}, standing


def _floor(land, rng, boxes, walked, budget, trunks):
    """Under the trees near the action: bushes (round the trunks and along the path's far edge), ferns, logs."""
    wooded = [w for w in land.woods if w[4] >= 0.3]
    out = {}
    for kind, per_100, spread, margin in (("shrubs", 2.2, 2.5, 0.8), ("ferns", 4.0, 3.0, 0.6),
                                          ("deadwood", 0.35, 8.0, 1.2)):
        xs, ys = [], []
        if len(trunks) and kind != "deadwood":         # round the trunks (shade-tolerant undergrowth)
            pick = rng.integers(0, len(trunks), min(len(trunks) * 3, 3000))
            angle, radius = rng.uniform(0, 2 * math.pi, len(pick)), rng.uniform(1.0, spread + 1.0, len(pick))
            xs.append(trunks[pick, 0] + radius * np.cos(angle))
            ys.append(trunks[pick, 1] + radius * np.sin(angle))
        for x0, y0, x1, y1, _density in wooded:
            a, b = clumps(rng, x0, y0, x1, y1, min(5000, (x1 - x0) * (y1 - y0) / 100.0 * per_100), spread=spread)
            xs.append(a)
            ys.append(b)
        if kind == "shrubs" and len(land.route) >= 2:   # the path's far edge
            ex = rng.uniform(land.route[0][0], land.route[-1][0], 160)
            ey = np.interp(ex, [p[0] for p in land.route], [p[1] for p in land.route]) + CLEAR + rng.uniform(0.3, 4.0,
                                                                                                             160)
            inside = np.zeros(len(ex), dtype=bool)
            for x0, y0, x1, y1, density in land.woods:
                inside |= (density >= 1.0) & (ex >= x0) & (ex <= x1) & (ey >= y0) & (ey <= y1)
            xs.append(ex[inside])
            ys.append(ey[inside])
        x, y = (np.concatenate(xs), np.concatenate(ys)) if xs else (np.zeros(0), np.zeros(0))
        keep = _usable(land, x, y, boxes, walked, 1.0, 0.4, margin) & (action_distance(land, x, y) <= NEAR_TREES)
        x, y = _nearest(land, x[keep], y[keep], budget[kind] * 2)
        kept = spaced(x, y, {"shrubs": 1.2, "ferns": 0.7, "deadwood": 4.0}[kind])[:budget[kind]]
        low, high = {"shrubs": (1.4, 3.0), "ferns": (0.5, 1.3), "deadwood": (0.7, 1.2)}[kind]
        out[kind] = _points(rng, x[kept], y[kept], low, high)
    return out


def _grass(land, rng, boxes, budget):
    """Grass clumps near the camera's view only (none far away), thinner on the forest floor."""
    xs = [p[0] for p in land.route] or [0.0]
    gx0, gx1 = min(xs) - 25.0, max(xs) + 30.0
    nx, ny = int((gx1 - gx0) / GRASS_SPACING), int((sum(GRASS_BAND) + 30.0) / GRASS_SPACING)
    gx = gx0 + (np.arange(nx)[:, None] + rng.uniform(0.15, 0.85, (nx, ny))) * GRASS_SPACING
    gy = -GRASS_BAND[0] - 8.0 + (np.arange(ny)[None, :] + rng.uniform(0.15, 0.85, (nx, ny))) * GRASS_SPACING
    x, y = gx.ravel(), gy.ravel()
    if len(land.route) >= 2:
        base = np.interp(x, [p[0] for p in land.route], [p[1] for p in land.route])
    else:
        base = np.zeros(len(x))
    keep = (y >= base - GRASS_BAND[0]) & (y <= base + GRASS_BAND[1]) & ~wet(land, x, y, 0.6)
    for b in boxes:
        keep &= ~((x >= b[0] - 0.2) & (x <= b[3] + 0.2) & (y >= b[1] - 0.2) & (y <= b[4] + 0.2))
    shade = np.zeros(len(x), dtype=bool)
    for x0, y0, x1, y1, density in land.woods:
        shade |= (density >= 1.0) & (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
    keep &= ~shade | (rng.random(len(x)) < 0.35)
    x, y, base = x[keep], y[keep], base[keep]
    path = coarse(land.route) if len(land.route) >= 2 else [(0.0, 12.0), (0.0, 12.1)]
    near = polyline_distance(x, y, path)                  # the whole route's band first: every shot has its grass
    order = np.argsort(near + 0.3 * np.maximum(base - y, 0.0), kind="stable")[:budget["grass"]]
    return _points(rng, x[order], y[order], *GRASS_HEIGHT)


def _shores(land, rng, boxes, walked, budget, trunks):
    """Rocks in the wood and on the lake's shore, pebbles at the waterline, reeds in the shallows (never on the
    stretch of shore facing where the action ends: the view of the water stays open)."""
    end = land.route[-1] if land.route else (0.0, 0.0)
    rocks_x, rocks_y, peb_x, peb_y, reed_x, reed_y = [], [], [], [], [], []
    for pool in land.pools:
        a = rng.uniform(0, 2 * math.pi, 60)
        r = 1.0 + rng.uniform(0.02, 0.09, 60)
        rocks_x.append(pool.cx + pool.rx * r * np.cos(a))
        rocks_y.append(pool.cy + pool.ry * r * np.sin(a))
        a = rng.uniform(0, 2 * math.pi, 1400)
        r = 1.0 + rng.uniform(0.004, 0.05, 1400) * (40.0 / max(pool.rx, pool.ry))
        peb_x.append(pool.cx + pool.rx * r * np.cos(a))
        peb_y.append(pool.cy + pool.ry * r * np.sin(a))
        centres = rng.uniform(0, 2 * math.pi, 14)
        a = (centres[rng.integers(0, 14, 900)] + rng.normal(0.0, 0.035, 900))
        r = 1.0 - rng.uniform(0.004, SHALLOW, 900)
        reed_x.append(pool.cx + pool.rx * r * np.cos(a))
        reed_y.append(pool.cy + pool.ry * r * np.sin(a))
    for x0, y0, x1, y1, density in land.woods:
        if density >= 0.3:
            a, b = clumps(rng, x0, y0, x1, y1, min(400, (x1 - x0) * (y1 - y0) / 600.0), spread=6.0, lone=0.6)
            rocks_x.append(a)
            rocks_y.append(b)
    out = {}
    for kind, xs, ys, wet_margin, gap, sizes in (
            ("rocks", rocks_x, rocks_y, 0.4, 1.8, (0.4, 2.0)), ("pebbles", peb_x, peb_y, 0.05, 0.35, (0.6, 1.6))):
        x, y = (np.concatenate(xs), np.concatenate(ys)) if xs else (np.zeros(0), np.zeros(0))
        keep = _usable(land, x, y, boxes, walked, wet_margin, 0.3 if kind == "rocks" else 0.0, 0.6)
        x, y = _nearest(land, x[keep], y[keep], budget[kind] * 2)
        kept = spaced(x, y, gap, taken=trunks.tolist() if kind == "rocks" else None)[:budget[kind]]
        out[kind] = _points(rng, x[kept], y[kept], *sizes, skew=1.6)
    x, y = (np.concatenate(reed_x), np.concatenate(reed_y)) if reed_x else (np.zeros(0), np.zeros(0))
    keep = (np.abs(x - end[0]) > OPEN_SHORE) & ~wet(land, x, y, -_shallow(land)) if len(x) else np.zeros(0, bool)
    x, y = _nearest(land, x[keep], y[keep], budget["reeds"] * 2)
    kept = spaced(x, y, 0.45)[:budget["reeds"]]
    out["reeds"] = _points(rng, x[kept], y[kept], *REED_HEIGHT)
    return out


def _shallow(land) -> float:
    """Metres from a lake's shore within which its water is shallow (reeds stand there, nothing else)."""
    return max((SHALLOW * max(p.rx, p.ry) for p in land.pools), default=1.5) + 0.2


def shallow(land, x: float, y: float) -> bool:
    """Whether a point in the water is in the shallow margin of a lake (where reeds may stand)."""
    return any(p.contains(x, y) and not p.contains(x, y, -_shallow(land)) for p in land.pools)


def flora(land, boxes, paths, seed: int, quality: str = "standard", engine: str = "cycles") -> dict:
    """Every plant and stone of the landscape (module docstring)."""
    budget = dict(BUDGET.get(quality, BUDGET["standard"]))
    if engine == "eevee":                       # EEVEE draws every triangle of every instance; Cycles instances
        budget.update({k: int(v * EEVEE.get(k, 1.0)) for k, v in budget.items()})
    route = coarse(land.route)
    walked = [coarse(path) for path in paths if path]
    walked = [path for path in walked if not (len(path) > 2 and path == route)]   # the route is kept clear anyway
    rng = _rng(seed, "flora")
    out, trunks = _trees(land, rng, boxes, walked, budget)
    out.update(_floor(land, rng, boxes, walked, budget, trunks))
    out["grass"] = _grass(land, rng, boxes, budget)
    out.update(_shores(land, rng, boxes, walked, budget, trunks))
    return {kind: _off_the_way(kind, points, route) for kind, points in out.items()}


def _off_the_way(kind: str, points: list, route: list) -> list:
    """The points whose body (REACH metres per unit of size round the point) keeps CLEAR metres off the route: a
    two-metre boulder stands farther from the path than a fern."""
    reach = REACH.get(kind, 0.0)
    if not reach or not points or len(route) < 2:
        return points
    rows = np.asarray(points, dtype=np.float64)
    keep = polyline_distance(rows[:, 0], rows[:, 1], route) >= CLEAR + reach * rows[:, 3]
    return [p for p, k in zip(points, keep.tolist()) if k]
