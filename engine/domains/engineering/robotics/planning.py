"""
Path planning for mobile robots, drones, mowers and vacuums.

  astar      shortest path on an occupancy grid (rows of text "." free / "#" occupied, or 0 / 1 lists, or a map read
             by formats.occupancy_map), 4- or 8-connected, with the robot radius inflating the obstacles; checked by an
             independent Dijkstra search of the same grid
  rrt        RRT path in a 2D rectangle among circle / rectangle obstacles (seeded, so repeatable), then shortcut
             smoothing; every segment checked for collisions
  coverage   boustrophedon (lawn-mower) lanes over a rectangle: survey flights, mowing, cleaning, inspection; local
             x / y waypoints and, with an origin latitude / longitude and a heading, geographic ones
  formation  positions of a swarm (line, grid, circle, V) with the minimum separation checked
"""

from __future__ import annotations

import heapq
import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics.units import q
from engine.domains.engineering.robotics import RoboticsError

MAX_CELLS = 4_000_000


def grid_from(rows: Sequence[Any]) -> np.ndarray:
    """Occupancy grid (True = blocked) from text rows or 0 / 1 lists."""
    if not rows:
        raise RoboticsError("grid: rows of '.' (free) and '#' (occupied), or lists of 0 / 1")
    if isinstance(rows[0], str):
        width = max(len(r) for r in rows)
        grid = np.array([[c not in ".0 " for c in r.ljust(width, "#")] for r in rows])
    else:
        grid = np.array([[bool(v) for v in r] for r in rows])
    if grid.size > MAX_CELLS:
        raise RoboticsError(f"grid too large ({grid.size} cells, at most {MAX_CELLS}): downsample the map")
    return grid


def inflate(grid: np.ndarray, cells: int) -> np.ndarray:
    """Obstacles grown by a disc of `cells` radius (the robot's footprint)."""
    if cells <= 0:
        return grid
    out = grid.copy()
    rows, cols = np.nonzero(grid)
    for dr in range(-cells, cells + 1):
        for dc in range(-cells, cells + 1):
            if dr * dr + dc * dc <= cells * cells:
                r, c = rows + dr, cols + dc
                keep = (r >= 0) & (r < grid.shape[0]) & (c >= 0) & (c < grid.shape[1])
                out[r[keep], c[keep]] = True
    return out


def _moves(diagonal: bool) -> list[tuple[int, int, float]]:
    steps = [(0, 1, 1.0), (1, 0, 1.0), (0, -1, 1.0), (-1, 0, 1.0)]
    if diagonal:
        steps += [(1, 1, math.sqrt(2)), (1, -1, math.sqrt(2)), (-1, 1, math.sqrt(2)), (-1, -1, math.sqrt(2))]
    return steps


def _search(grid: np.ndarray, start: tuple[int, int], goal: tuple[int, int], diagonal: bool,
            heuristic: bool) -> tuple[list[tuple[int, int]], float, int]:
    moves = _moves(diagonal)
    rows, cols = grid.shape

    def h(cell):
        if not heuristic:
            return 0.0
        dr, dc = abs(cell[0] - goal[0]), abs(cell[1] - goal[1])
        return (max(dr, dc) + (math.sqrt(2) - 1) * min(dr, dc)) if diagonal else dr + dc

    best = {start: 0.0}
    parent: dict[tuple[int, int], tuple[int, int]] = {}
    queue = [(h(start), 0.0, start)]
    expanded = 0
    while queue:
        _, cost, cell = heapq.heappop(queue)
        if cost > best.get(cell, math.inf):
            continue
        expanded += 1
        if cell == goal:
            path = [cell]
            while path[-1] in parent:
                path.append(parent[path[-1]])
            return path[::-1], cost, expanded
        for dr, dc, step in moves:
            nr, nc = cell[0] + dr, cell[1] + dc
            if not (0 <= nr < rows and 0 <= nc < cols) or grid[nr, nc]:
                continue
            if dr and dc and (grid[cell[0] + dr, cell[1]] or grid[cell[0], cell[1] + dc]):
                continue                                    # no corner cutting
            new = cost + step
            if new < best.get((nr, nc), math.inf):
                best[(nr, nc)] = new
                parent[(nr, nc)] = cell
                heapq.heappush(queue, (new + h((nr, nc)), new, (nr, nc)))
    return [], math.inf, expanded


def astar(grid: Sequence[Any] | np.ndarray, start: Sequence[int], goal: Sequence[int], diagonal: bool = True,
          resolution: Any = None, robot_radius: Any = None) -> dict:
    """A* on a grid; start / goal as [row, column]; resolution = metres per cell (lengths in metres when given)."""
    cells = grid if isinstance(grid, np.ndarray) else grid_from(grid)
    res = q(resolution, "length", "resolution") if resolution is not None else None
    if robot_radius is not None:
        if res is None:
            raise RoboticsError("robot_radius needs the resolution of the grid")
        cells = inflate(cells, int(math.ceil(q(robot_radius, "length", "robot_radius") / res)))
    s, g = (int(start[0]), int(start[1])), (int(goal[0]), int(goal[1]))
    for name, cell in (("start", s), ("goal", g)):
        if not (0 <= cell[0] < cells.shape[0] and 0 <= cell[1] < cells.shape[1]):
            raise RoboticsError(f"{name} {list(cell)} is outside the grid {list(cells.shape)}")
        if cells[cell]:
            raise RoboticsError(f"{name} {list(cell)} is on an obstacle (or too close to one for the robot radius)")
    path, cost, expanded = _search(cells, s, g, diagonal, heuristic=True)
    if not path:
        return {"found": False, "expanded_cells": expanded, "warning": "no path: the goal is not reachable"}
    _, check_cost, check_expanded = _search(cells, s, g, diagonal, heuristic=False)
    result = {"found": True, "length_cells": cost, "steps": len(path) - 1, "expanded_cells": expanded,
              "path": [list(c) for c in path], "_grid": cells,
              "check": {"method": "Dijkstra (no heuristic) on the same grid finds the same cost",
                        "dijkstra_expanded": check_expanded, "agrees": abs(check_cost - cost) < 1e-9}}
    if res is not None:
        result["length_m"] = cost * res
    return result


# --------------------------------------------------------------------------- #
# RRT
# --------------------------------------------------------------------------- #

def _obstacles(items: Sequence[dict]) -> list[tuple]:
    shapes = []
    for item in items or []:
        if "r" in item or "radius" in item:
            shapes.append(("circle", q(item["x"], "length", "x"), q(item["y"], "length", "y"),
                           q(item.get("r", item.get("radius")), "length", "r")))
        else:
            shapes.append(("rect", q(item["xmin"], "length", "xmin"), q(item["ymin"], "length", "ymin"),
                           q(item["xmax"], "length", "xmax"), q(item["ymax"], "length", "ymax")))
    return shapes


def _free(point: np.ndarray, shapes: list[tuple], clearance: float) -> bool:
    for shape in shapes:
        if shape[0] == "circle":
            if math.hypot(point[0] - shape[1], point[1] - shape[2]) <= shape[3] + clearance:
                return False
        elif (shape[1] - clearance <= point[0] <= shape[3] + clearance
              and shape[2] - clearance <= point[1] <= shape[4] + clearance):
            return False
    return True


def _segment_free(a: np.ndarray, b: np.ndarray, shapes: list[tuple], clearance: float, step: float) -> bool:
    count = max(2, int(math.ceil(np.linalg.norm(b - a) / step)) + 1)
    return all(_free(a + (b - a) * t, shapes, clearance) for t in np.linspace(0, 1, count))


def rrt(bounds: Sequence[Any], start: Sequence[Any], goal: Sequence[Any], obstacles: Sequence[dict] = (),
        step: Any = None, robot_radius: Any = 0, max_iterations: int = 5000, goal_bias: float = 0.1,
        seed: int = 0) -> dict:
    """RRT in bounds [xmin, ymin, xmax, ymax] among obstacles [{x, y, r} | {xmin, ymin, xmax, ymax}], smoothed."""
    xmin, ymin, xmax, ymax = (q(v, "length", n) for v, n in zip(bounds, ("xmin", "ymin", "xmax", "ymax")))
    a = np.array([q(start[0], "length", "start x"), q(start[1], "length", "start y")])
    b = np.array([q(goal[0], "length", "goal x"), q(goal[1], "length", "goal y")])
    shapes = _obstacles(obstacles)
    clearance = q(robot_radius, "length", "robot_radius")
    size = max(xmax - xmin, ymax - ymin)
    delta = q(step, "length", "step") if step is not None else size / 30
    check_step = min(delta, size) / 10
    for name, point in (("start", a), ("goal", b)):
        if not _free(point, shapes, clearance):
            raise RoboticsError(f"the {name} is inside an obstacle")
    rng = np.random.default_rng(int(seed))
    nodes, parents = [a], [-1]
    # the tree's points also kept in one array, so the nearest node is one vectorised search (a Python loop over
    # the nodes made the whole run quadratic: seconds for a few thousand iterations)
    tree = np.empty((int(max_iterations) + 2, 2))
    tree[0] = a
    reached = -1
    for iteration in range(int(max_iterations)):
        sample = b if rng.random() < goal_bias else np.array([rng.uniform(xmin, xmax), rng.uniform(ymin, ymax)])
        nearest = int(np.argmin(np.sum((tree[:len(nodes)] - sample) ** 2, axis=1)))
        direction = sample - nodes[nearest]
        length = float(np.linalg.norm(direction))
        if length < 1e-12:
            continue
        new = nodes[nearest] + direction / length * min(delta, length)
        if not _segment_free(nodes[nearest], new, shapes, clearance, check_step):
            continue
        tree[len(nodes)] = new
        nodes.append(new)
        parents.append(nearest)
        if np.linalg.norm(new - b) <= delta and _segment_free(new, b, shapes, clearance, check_step):
            nodes.append(b)
            parents.append(len(nodes) - 2)
            reached = len(nodes) - 1
            break
    if reached < 0:
        return {"found": False, "nodes": len(nodes), "warning": "no path found within max_iterations (try more "
                "iterations, a smaller step, or check that a passage wider than the robot exists)"}
    path = [reached]
    while parents[path[-1]] >= 0:
        path.append(parents[path[-1]])
    raw = [nodes[i] for i in reversed(path)]
    smooth = [raw[0]]
    i = 0
    while i < len(raw) - 1:                          # greedy shortcut: the farthest visible point
        j = len(raw) - 1
        while j > i + 1 and not _segment_free(raw[i], raw[j], shapes, clearance, check_step):
            j -= 1
        smooth.append(raw[j])
        i = j

    def length(points):
        return float(sum(np.linalg.norm(points[k + 1] - points[k]) for k in range(len(points) - 1)))
    collision_free = all(_segment_free(smooth[k], smooth[k + 1], shapes, clearance, check_step / 2)
                         for k in range(len(smooth) - 1))
    return {"found": True, "iterations": iteration + 1, "nodes": len(nodes), "raw_length_m": length(raw),
            "length_m": length(smooth), "straight_line_m": float(np.linalg.norm(b - a)),
            "waypoints_m": [p.tolist() for p in smooth], "_tree": (nodes, parents), "_shapes": shapes,
            "_bounds": (xmin, ymin, xmax, ymax),
            "note": "RRT paths are feasible, not optimal; the length is never below the straight line",
            "check": {"method": "every smoothed segment re-checked for collisions at half the step",
                      "agrees": collision_free and length(smooth) >= float(np.linalg.norm(b - a)) - 1e-9}}


# --------------------------------------------------------------------------- #
# Coverage and formations
# --------------------------------------------------------------------------- #

def coverage(width: Any, height: Any, swath: Any, overlap: float = 0.0, speed: Any = None, turn_time: Any = 0,
             origin: Sequence[float] | None = None, heading: float = 0.0) -> dict:
    """
    Lawn-mower lanes over a width x height rectangle (lanes parallel to the height); swath = covered width of one
    pass (mower deck, vacuum brush, camera footprint), overlap 0-0.9. origin [lat, lon] = the first corner, heading
    = direction of the height side in degrees from north (clockwise): geographic waypoints too.
    """
    w, h = q(width, "length", "width"), q(height, "length", "height")
    s = q(swath, "length", "swath")
    if not 0 <= overlap < 0.95 or s <= 0 or w <= 0 or h <= 0:
        raise RoboticsError("positive sizes, overlap in [0, 0.95)")
    spacing = s * (1 - overlap)
    lanes = max(1, int(math.ceil(max(w - s, 0) / spacing - 1e-9)) + 1)
    xs = [min(s / 2 + i * spacing, w - s / 2) if w > s else w / 2 for i in range(lanes)]
    waypoints = []
    for i, x in enumerate(xs):
        ys = (0.0, h) if i % 2 == 0 else (h, 0.0)
        waypoints += [[x, ys[0]], [x, ys[1]]]
    path = float(sum(math.dist(waypoints[k], waypoints[k + 1]) for k in range(len(waypoints) - 1)))
    result = {"lanes": lanes, "lane_spacing_m": spacing, "path_length_m": path, "area_m2": w * h,
              "waypoints_m": waypoints, "_waypoints": waypoints,
              "check": {"method": "the lanes cover the width: first and last edge reach 0 and the width",
                        "agrees": xs[0] - s / 2 <= 1e-9 and xs[-1] + s / 2 >= w - 1e-9 and
                        all(xs[k + 1] - xs[k] <= s + 1e-9 for k in range(len(xs) - 1))}}
    if speed is not None:
        v = q(speed, "velocity", "speed")
        total = path / v + (lanes - 1) * q(turn_time, "time", "turn_time")
        result["time_s"] = total
        result["time_min"] = total / 60
    if origin is not None:
        from engine.domains.humanities.geography.coords import direct

        lat0, lon0 = float(origin[0]), float(origin[1])
        geo = []
        for x, y in waypoints:
            distance = math.hypot(x, y)
            if distance < 1e-9:
                geo.append([lat0, lon0])
                continue
            bearing = (float(heading) + math.degrees(math.atan2(x, y))) % 360
            point = direct(lat0, lon0, bearing, distance)
            geo.append([point["lat"], point["lon"]])
        result["waypoints_latlon"] = geo
    return result


def formation(shape: str, count: int, spacing: Any, center: Sequence[Any] = (0, 0), altitude: Any = None) -> dict:
    """Positions of `count` robots in a line, grid, circle or V (spacing = distance between neighbours)."""
    n = int(count)
    d = q(spacing, "length", "spacing")
    if n < 1 or n > 1000 or d <= 0:
        raise RoboticsError("1 to 1000 robots, positive spacing")
    cx, cy = q(center[0], "length", "center x"), q(center[1], "length", "center y")
    kind = shape.lower()
    if kind == "line":
        points = [[(i - (n - 1) / 2) * d, 0.0] for i in range(n)]
    elif kind == "grid":
        side = int(math.ceil(math.sqrt(n)))
        points = [[(i % side - (side - 1) / 2) * d, (i // side - (side - 1) / 2) * d] for i in range(n)]
    elif kind == "circle":
        radius = d / (2 * math.sin(math.pi / n)) if n > 1 else 0.0
        points = [[radius * math.cos(2 * math.pi * i / n), radius * math.sin(2 * math.pi * i / n)] for i in range(n)]
    elif kind in ("v", "vee", "wedge"):
        points = [[0.0, 0.0]]
        for i in range(1, n):
            k = (i + 1) // 2
            side = 1 if i % 2 else -1
            points.append([-k * d * math.cos(math.radians(30)), side * k * d * math.sin(math.radians(30))])
    else:
        raise RoboticsError("shape: line, grid, circle, v")
    points = [[x + cx, y + cy] for x, y in points]
    if altitude is not None:
        z = q(altitude, "length", "altitude")
        points = [p + [z] for p in points]
    pts = np.array(points)
    if n > 1:
        distances = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
        minimum = float(distances[np.triu_indices(n, 1)].min())
    else:
        minimum = math.inf
    return {"positions_m": points, "minimum_separation_m": minimum if math.isfinite(minimum) else "single robot",
            "check": {"method": "minimum pairwise distance >= spacing", "agrees": minimum >= d * (1 - 1e-9)},
            "note": "add the GNSS / localisation error of each robot to the spacing before flying or driving"}
