"""
Watertight triangle meshes of the primitive shapes, in millimetres, centred on the origin (the centre of their
bounding box), Z up, normals pointing outwards (checked by the signed volume and flipped when needed).

  box(sx, sy, sz)                       8 vertices, 12 triangles
  revolve(profile, segments)            a profile of (radius, z) points turned around Z: points on the axis become
                                        single pole vertices, so the surface closes without slivers; an open
                                        profile is closed through the axis
  cylinder / cone / sphere / ellipsoid / capsule   revolve() of their profiles (ellipsoid: a scaled sphere)
  torus(major, minor)                   a closed circular profile turned around Z
  extrude(polygon, height)              a simple polygon (concave allowed, no holes) triangulated by ear clipping,
                                        a bottom and a top cap and the side walls
  wall(length, height, thickness, openings)   a wall with rectangular through-holes (doors, windows) built on the
                                        grid of the opening edges: one watertight mesh, no boolean operation
  roof(length, width, height, style)    gable (triangular prism) or hip (four slopes; a pyramid on a square base)
"""

from __future__ import annotations

import numpy as np

DEFAULT_SEGMENTS = 48


class ShapeError(ValueError):
    """The shape cannot be built from these values (the text says why)."""


def _outward(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    triangles = vertices[faces]
    signed = np.einsum("ij,ij->i", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])).sum()
    if signed < 0:
        faces = faces[:, ::-1].copy()
    return vertices, faces


def _centred(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    centre = (vertices.min(axis=0) + vertices.max(axis=0)) / 2
    return _outward(vertices - centre, faces)


def box(sx: float, sy: float, sz: float) -> tuple[np.ndarray, np.ndarray]:
    x, y, z = sx / 2, sy / 2, sz / 2
    vertices = np.array([[-x, -y, -z], [x, -y, -z], [x, y, -z], [-x, y, -z],
                         [-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z]], dtype=np.float64)
    faces = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                      [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]], dtype=np.int64)
    return _outward(vertices, faces)


def revolve(profile: list[tuple[float, float]], segments: int = DEFAULT_SEGMENTS, closed: bool = False
            ) -> tuple[np.ndarray, np.ndarray]:
    """
    Surface of revolution around Z. profile: (radius, z) points. closed=True: the profile is a loop that never touches
    the axis (torus). Otherwise its ends are joined to the axis (added when missing), so the solid is closed.
    """
    points = [(max(0.0, float(r)), float(z)) for r, z in profile]
    if len(points) < 2:
        raise ShapeError("a revolve profile needs at least 2 points")
    tiny = max(r for r, _ in points) * 1e-9          # cos(pi / 2) is 6e-17, not 0: such a point is on the axis
    points = [(0.0 if r <= tiny else r, z) for r, z in points]
    if len(points) < 2:
        raise ShapeError("a revolve profile needs at least 2 points")
    if not closed:
        if points[0][0] > 0:
            points.insert(0, (0.0, points[0][1]))
        if points[-1][0] > 0:
            points.append((0.0, points[-1][1]))
        inner = [p for p in points[1:-1] if p[0] > 0]
        if not inner:
            raise ShapeError("the revolve profile has no point away from the axis")
        points = [points[0]] + [p for p in points[1:-1] if p[0] > 0] + [points[-1]]
    segments = max(3, int(segments))
    angles = np.linspace(0, 2 * np.pi, segments, endpoint=False)
    cos, sin = np.cos(angles), np.sin(angles)
    vertices: list[np.ndarray] = []
    rings: list[list[int] | int] = []
    for radius, z in points:
        start = sum(len(v) for v in vertices)
        if radius == 0 and not closed:
            vertices.append(np.array([[0.0, 0.0, z]]))
            rings.append(start)
        else:
            vertices.append(np.stack([radius * cos, radius * sin, np.full(segments, z)], axis=1))
            rings.append(list(range(start, start + segments)))
    faces: list[list[int]] = []
    pairs = list(zip(rings, rings[1:])) + ([(rings[-1], rings[0])] if closed else [])
    for a, b in pairs:
        for i in range(segments):
            j = (i + 1) % segments
            if isinstance(a, int) and isinstance(b, int):
                continue
            if isinstance(a, int):
                faces.append([a, b[i], b[j]])
            elif isinstance(b, int):
                faces.append([a[i], b, a[j]])
            else:
                faces += [[a[i], b[i], b[j]], [a[i], b[j], a[j]]]
    return _centred(np.concatenate(vertices), np.array(faces, dtype=np.int64))


def _arc(radius: float, centre_z: float, start: float, stop: float, steps: int) -> list[tuple[float, float]]:
    angles = np.linspace(start, stop, steps)
    return [(radius * np.cos(a), centre_z + radius * np.sin(a)) for a in angles]


def cylinder(radius: float, height: float, segments: int = DEFAULT_SEGMENTS):
    return revolve([(0, -height / 2), (radius, -height / 2), (radius, height / 2), (0, height / 2)], segments)


def cone(radius: float, height: float, radius_top: float = 0.0, segments: int = DEFAULT_SEGMENTS):
    profile = [(0, -height / 2), (radius, -height / 2)]
    profile += [(radius_top, height / 2), (0, height / 2)] if radius_top > 0 else [(0, height / 2)]
    return revolve(profile, segments)


def sphere(radius: float, segments: int = DEFAULT_SEGMENTS):
    rings = max(4, segments // 2)
    return revolve(_arc(radius, 0.0, -np.pi / 2, np.pi / 2, rings + 1), segments)


def ellipsoid(sx: float, sy: float, sz: float, segments: int = DEFAULT_SEGMENTS):
    vertices, faces = sphere(1.0, segments)
    return _outward(vertices * np.array([sx / 2, sy / 2, sz / 2]), faces)


def capsule(radius: float, height: float, segments: int = DEFAULT_SEGMENTS):
    """height: the total length, caps included (at least 2 x radius)."""
    straight = max(0.0, height - 2 * radius) / 2
    steps = max(3, segments // 4)
    profile = _arc(radius, -straight, -np.pi / 2, 0, steps + 1)
    profile += _arc(radius, straight, 0, np.pi / 2, steps + 1)[0 if straight > 0 else 1:]
    return revolve(profile, segments)


def torus(major: float, minor: float, segments: int = DEFAULT_SEGMENTS):
    if minor >= major:
        raise ShapeError("torus: the tube radius must be smaller than the ring radius")
    steps = max(8, segments // 2)
    angles = np.linspace(0, 2 * np.pi, steps, endpoint=False)
    profile = [(major + minor * np.cos(a), minor * np.sin(a)) for a in angles]
    return revolve(profile, segments, closed=True)


def _polygon_area(points: np.ndarray) -> float:
    x, y = points[:, 0], points[:, 1]
    return float(0.5 * (np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def triangulate_polygon(points: np.ndarray) -> list[tuple[int, int, int]]:
    """Ear clipping of a simple counter-clockwise polygon (indices into points)."""
    remaining = list(range(len(points)))
    triangles = []

    def is_convex(a, b, c) -> bool:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 1e-12

    def inside(p, a, b, c) -> bool:
        d1 = (p[0] - b[0]) * (a[1] - b[1]) - (a[0] - b[0]) * (p[1] - b[1])
        d2 = (p[0] - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (p[1] - c[1])
        d3 = (p[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (p[1] - a[1])
        negative = d1 < 0 or d2 < 0 or d3 < 0
        positive = d1 > 0 or d2 > 0 or d3 > 0
        return not (negative and positive)

    guard = 0
    while len(remaining) > 3 and guard < 10 * len(points) ** 2:
        guard += 1
        count = len(remaining)
        for k in range(count):
            i, j, l = remaining[(k - 1) % count], remaining[k], remaining[(k + 1) % count]
            a, b, c = points[i], points[j], points[l]
            if not is_convex(a, b, c):
                continue
            if any(inside(points[m], a, b, c) for m in remaining if m not in (i, j, l)):
                continue
            triangles.append((i, j, l))
            remaining.pop(k)
            break
        else:
            raise ShapeError("extrude: the polygon is not simple (its sides cross)")
    if len(remaining) == 3:
        triangles.append(tuple(remaining))
    return triangles


def extrude(polygon: list[tuple[float, float]], height: float):
    points = np.array(polygon, dtype=np.float64).reshape(-1, 2)
    if len(points) > 1 and np.allclose(points[0], points[-1]):
        points = points[:-1]
    if len(points) < 3:
        raise ShapeError("extrude: the polygon needs at least 3 points")
    area = _polygon_area(points)
    if abs(area) < 1e-12:
        raise ShapeError("extrude: the polygon has no area")
    if area < 0:
        points = points[::-1].copy()
    caps = triangulate_polygon(points)
    count = len(points)
    bottom = np.column_stack([points, np.full(count, -height / 2)])
    top = np.column_stack([points, np.full(count, height / 2)])
    vertices = np.concatenate([bottom, top])
    faces = [[c, b, a] for a, b, c in caps] + [[a + count, b + count, c + count] for a, b, c in caps]
    for i in range(count):
        j = (i + 1) % count
        faces += [[i, j, j + count], [i, j + count, i + count]]
    return _centred(vertices, np.array(faces, dtype=np.int64))


# --------------------------------------------------------------------------- #
# Architecture: walls with openings, roofs
# --------------------------------------------------------------------------- #

def wall(length: float, height: float, thickness: float,
         openings: list[tuple[float, float, float, float]] = ()) -> tuple[np.ndarray, np.ndarray]:
    """
    A wall along X (length), Y (thickness), Z (height) with rectangular through-holes, without any boolean operation.

    openings: (offset, bottom, width, height) in the wall's own face, offset from the -X end and bottom from the base.
    The face is cut into the grid of all the opening edges; the cells outside every opening are solid. The front and
    back faces are two triangles per solid cell, and a side quad closes every cell edge that borders an opening or the
    outside. All the cells share the grid vertices, so the result is ONE watertight, consistently oriented mesh (a
    door down to the base makes a notch; an opening through the whole height splits the wall into two closed pieces).
    The openings must not overlap or touch each other (two openings meeting at a corner would leave an edge shared by
    four faces). The frame is the full wall: centred on the origin even when an opening reaches an end.
    """
    rects = [(float(o), float(b), float(o) + float(w), float(b) + float(h)) for o, b, w, h in openings]
    for x0, z0, x1, z1 in rects:
        if not (x1 > x0 and z1 > z0):
            raise ShapeError("wall: an opening needs a positive width and height")
        if x0 < -1e-9 or z0 < -1e-9 or x1 > length + 1e-9 or z1 > height + 1e-9:
            raise ShapeError(f"wall: the opening at offset {x0:g}, bottom {z0:g} ({x1 - x0:g} x {z1 - z0:g}) does not "
                             f"fit inside the wall ({length:g} long, {height:g} high)")
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                raise ShapeError("wall: two openings overlap or touch; leave some wall between them")
    xs = sorted({0.0, float(length), *(max(r[0], 0.0) for r in rects), *(min(r[2], length) for r in rects)})
    zs = sorted({0.0, float(height), *(max(r[1], 0.0) for r in rects), *(min(r[3], height) for r in rects)})
    columns, rows = len(xs) - 1, len(zs) - 1

    def solid(i: int, j: int) -> bool:
        if not (0 <= i < columns and 0 <= j < rows):
            return False
        cx, cz = (xs[i] + xs[i + 1]) / 2, (zs[j] + zs[j + 1]) / 2
        return not any(x0 < cx < x1 and z0 < cz < z1 for x0, z0, x1, z1 in rects)

    half_t = thickness / 2
    index: dict[tuple[int, int, int], int] = {}
    points: list[tuple[float, float, float]] = []

    def vertex(i: int, j: int, side: int) -> int:        # side 0 = front (-Y), 1 = back (+Y)
        key = (i, j, side)
        if key not in index:
            index[key] = len(points)
            points.append((xs[i] - length / 2, -half_t if side == 0 else half_t, zs[j] - height / 2))
        return index[key]

    faces: list[list[int]] = []
    for i in range(columns):
        for j in range(rows):
            if not solid(i, j):
                continue
            a, b, c, d = vertex(i, j, 0), vertex(i + 1, j, 0), vertex(i + 1, j + 1, 0), vertex(i, j + 1, 0)
            faces += [[a, b, c], [a, c, d]]                  # front: normal -Y
            a, b, c, d = vertex(i, j, 1), vertex(i + 1, j, 1), vertex(i + 1, j + 1, 1), vertex(i, j + 1, 1)
            faces += [[a, c, b], [a, d, c]]                  # back: normal +Y
            # The four cell edges (grid corner from, grid corner to, the neighbour beyond it, outward direction x/z)
            edges = (((i, j), (i + 1, j), (i, j - 1), (0.0, -1.0)), ((i + 1, j), (i + 1, j + 1), (i + 1, j), (1.0, 0.0)),
                     ((i + 1, j + 1), (i, j + 1), (i, j + 1), (0.0, 1.0)), ((i, j + 1), (i, j), (i - 1, j), (-1.0, 0.0)))
            for (pi, pj), (qi, qj), (ni, nj), (dx, dz) in edges:
                if solid(ni, nj):
                    continue
                p0, q0, q1, p1 = vertex(pi, pj, 0), vertex(qi, qj, 0), vertex(qi, qj, 1), vertex(pi, pj, 1)
                quad = [[p0, q1, q0], [p0, p1, q1]]
                normal = np.cross(np.subtract(points[q1], points[p0]), np.subtract(points[q0], points[p0]))
                if normal[0] * dx + normal[2] * dz < 0:
                    quad = [tri[::-1] for tri in quad]
                faces += quad
    if not faces:
        raise ShapeError("wall: the openings leave no wall")
    return np.array(points, dtype=np.float64), np.array(faces, dtype=np.int64)


def _convex_solid(points: list[tuple[float, float, float]], polygons: list[list[int]]) -> tuple[np.ndarray, np.ndarray]:
    """A convex polyhedron from its faces (vertex loops in any direction): each face turned outwards, fan-triangulated."""
    vertices = np.array(points, dtype=np.float64)
    centre = vertices.mean(axis=0)
    faces: list[list[int]] = []
    for loop in polygons:
        corners = vertices[loop]
        normal = np.cross(corners[1] - corners[0], corners[2] - corners[0])
        if np.dot(normal, corners.mean(axis=0) - centre) < 0:
            loop = loop[::-1]
        faces += [[loop[0], loop[k], loop[k + 1]] for k in range(1, len(loop) - 1)]
    return _centred(vertices, np.array(faces, dtype=np.int64))


ROOF_STYLES = ("gable", "hip")


def roof(length: float, width: float, height: float, style: str = "gable") -> tuple[np.ndarray, np.ndarray]:
    """
    A solid roof on a length (X) x width (Y) base, height to the ridge (Z), centred like the other shapes.
      gable  a triangular prism: the ridge runs along X over the whole length, two slopes and two triangular gables
      hip    four slopes: the ridge along the longer side, shortened by the shorter side (a square base: a pyramid)
    """
    x, y = length / 2, width / 2
    base = [(-x, -y, 0.0), (x, -y, 0.0), (x, y, 0.0), (-x, y, 0.0)]
    if style == "gable":
        points = base + [(-x, 0.0, height), (x, 0.0, height)]
        return _convex_solid(points, [[0, 1, 2, 3], [0, 1, 5, 4], [3, 2, 5, 4], [0, 3, 4], [1, 2, 5]])
    if style != "hip":
        raise ShapeError(f"roof: unknown style {style!r} (use {' or '.join(ROOF_STYLES)})")
    ridge = abs(length - width) / 2
    if ridge <= 1e-9 * max(length, width):
        return _convex_solid(base + [(0.0, 0.0, height)], [[0, 1, 2, 3], [0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
    if length >= width:
        top = [(-ridge, 0.0, height), (ridge, 0.0, height)]            # 4 = the -X end of the ridge, 5 = the +X end
        polygons = [[0, 1, 2, 3], [0, 1, 5, 4], [3, 2, 5, 4], [0, 3, 4], [1, 2, 5]]
    else:
        top = [(0.0, -ridge, height), (0.0, ridge, height)]            # 4 = the -Y end, 5 = the +Y end
        polygons = [[0, 1, 2, 3], [1, 2, 5, 4], [0, 3, 5, 4], [0, 1, 4], [3, 2, 5]]
    return _convex_solid(base + top, polygons)
