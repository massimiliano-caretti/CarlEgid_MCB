"""Polygon helpers: area, containment, simplicity, the built-in checked offsetter and shapely offsets."""

from __future__ import annotations

import math

Point = tuple[float, float]


# --------------------------------------------------------------------------- #
# Polygon helpers
# --------------------------------------------------------------------------- #

def _open(points: list[Point]) -> list[Point]:
    """A closed ring without its repeated last point and without consecutive duplicates."""
    ring = [points[0]]
    for p in points[1:]:
        if math.dist(p, ring[-1]) > 1e-9:
            ring.append(p)
    if len(ring) > 1 and math.dist(ring[0], ring[-1]) <= 1e-9:
        ring.pop()
    return ring


def area(ring: list[Point]) -> float:
    """Signed area (positive = counter-clockwise)."""
    return 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))


def contains(ring: list[Point], point: Point) -> bool:
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _segments_cross(p1, p2, p3, p4) -> bool:
    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = orient(p3, p4, p1), orient(p3, p4, p2)
    d3, d4 = orient(p1, p2, p3), orient(p1, p2, p4)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and 0 not in (d1, d2, d3, d4)


def is_simple(ring: list[Point]) -> bool:
    """No two non-adjacent edges cross (O(n^2) with a bounding-box prefilter; rings here are a few thousand points)."""
    n = len(ring)
    if n < 3:
        return False
    edges = [(ring[i], ring[(i + 1) % n]) for i in range(n)]
    boxes = [(min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])) for a, b in edges]
    order = sorted(range(n), key=lambda i: boxes[i][0])
    for k, i in enumerate(order):
        for j in order[k + 1:]:
            if boxes[j][0] > boxes[i][1]:
                break
            if abs(i - j) in (1, n - 1):
                continue
            if boxes[j][3] < boxes[i][2] or boxes[j][2] > boxes[i][3]:
                continue
            if _segments_cross(*edges[i], *edges[j]):
                return False
    return True


def _arc(centre: Point, start_angle: float, end_angle: float, radius: float, ccw: bool, step_deg: float = 10.0
         ) -> list[Point]:
    sweep = (end_angle - start_angle) % (2 * math.pi) if ccw else -((start_angle - end_angle) % (2 * math.pi))
    count = max(1, int(abs(math.degrees(sweep)) / step_deg))
    return [(centre[0] + radius * math.cos(start_angle + sweep * k / count),
             centre[1] + radius * math.sin(start_angle + sweep * k / count)) for k in range(1, count)]


def offset_builtin(ring: list[Point], distance: float) -> list[Point] | None:
    """
    The ring (counter-clockwise) offset by `distance` (> 0 outwards, < 0 inwards): edges shifted, round arcs on the
    opening corners, mitres on the closing ones. None when the result is not a valid offset (collapsed, crossing
    itself or flipped): the caller refuses it or stops there.
    """
    ring = _open(ring)
    if len(ring) < 3 or distance == 0:
        return ring if distance == 0 else None
    original = area(ring)
    if original < 0:
        ring = ring[::-1]
        original = -original
    n = len(ring)
    normals = []
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        length = math.dist(a, b)
        normals.append(((b[1] - a[1]) / length, -(b[0] - a[0]) / length))     # outward for a CCW ring
    result: list[Point] = []
    for i in range(n):
        p = ring[i]
        n_prev, n_next = normals[i - 1], normals[i]
        cross = n_prev[0] * n_next[1] - n_prev[1] * n_next[0]
        dot = n_prev[0] * n_next[0] + n_prev[1] * n_next[1]
        convex = cross > 0                                    # left turn of a CCW ring
        opening = (convex and distance > 0) or (not convex and distance < 0)
        a = (p[0] + n_prev[0] * distance, p[1] + n_prev[1] * distance)
        b = (p[0] + n_next[0] * distance, p[1] + n_next[1] * distance)
        if abs(cross) < 1e-12 and dot > 0:
            result.append(a)
        elif opening:
            result.append(a)
            start = math.atan2(n_prev[1] * math.copysign(1, distance), n_prev[0] * math.copysign(1, distance))
            end = math.atan2(n_next[1] * math.copysign(1, distance), n_next[0] * math.copysign(1, distance))
            result.extend(_arc(p, start, end, abs(distance), ccw=distance > 0))
            result.append(b)
        else:
            # mitre: intersection of the two shifted edges
            denominator = 1.0 + dot
            if denominator < 1e-9:
                return None
            factor = distance / denominator
            result.append((p[0] + (n_prev[0] + n_next[0]) * factor, p[1] + (n_prev[1] + n_next[1]) * factor))
    result = _open(result)
    if len(result) < 3:
        return None
    new_area = area(result)
    if new_area <= 0 or not is_simple(result):
        return None
    if (distance > 0 and new_area < original) or (distance < 0 and new_area > original):
        return None
    # every offset point must keep its distance from the original outline (a collapsed corner breaks this)
    for point in result[:: max(1, len(result) // 200)]:
        if _distance_to_ring(point, ring) < abs(distance) * 0.98:
            return None
    return result


def _distance_to_ring(point: Point, ring: list[Point]) -> float:
    best = math.inf
    px, py = point
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        dx, dy = x2 - x1, y2 - y1
        length = dx * dx + dy * dy
        t = 0.0 if length == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length))
        best = min(best, math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)))
    return best


def have_shapely() -> bool:
    try:
        import shapely  # noqa: F401
        return True
    except ImportError:
        return False


def offset_rings(outer: list[Point], holes: list[list[Point]], distance: float) -> list[list[Point]] | None:
    """
    Offset of a region (outer ring + holes) by `distance`: a list of rings (outer and hole boundaries of the result,
    possibly several pieces), [] when nothing is left, None when it cannot be done safely without shapely.
    """
    from engine.domains.engineering.fabrication import cam   # have_shapely read on the package (tests replace it)

    if cam.have_shapely():
        from shapely.geometry import Polygon

        shape = Polygon(outer, holes).buffer(distance, join_style=1, quad_segs=8)
        if shape.is_empty:
            return []
        polygons = list(getattr(shape, "geoms", [shape]))
        rings = []
        for polygon in polygons:
            rings.append([tuple(p) for p in polygon.exterior.coords])
            rings.extend([tuple(p) for p in interior.coords] for interior in polygon.interiors)
        return rings
    if holes:
        return None
    ring = offset_builtin(outer, distance)
    if ring is None:
        # inwards: a ring too small to hold the offset is simply cleared; anything else is unsafe
        if distance < 0 and _max_inscribed_estimate(outer) <= abs(distance):
            return []
        return None
    return [ring]


def _max_inscribed_estimate(ring: list[Point], grid: int = 48, margin: bool = True) -> float:
    """
    The radius of the largest circle inside the ring, sampled on a grid of points (plus one cell of margin, so the
    estimate never falls below the true value by more than a cell): an inset larger than it leaves nothing to cut.
    """
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    cell = max(width, height) / grid or 1.0
    best = 0.0
    for i in range(grid + 1):
        for j in range(grid + 1):
            point = (min(xs) + width * i / grid, min(ys) + height * j / grid)
            if contains(ring, point):
                best = max(best, _distance_to_ring(point, ring))
    return best + cell if margin else best


