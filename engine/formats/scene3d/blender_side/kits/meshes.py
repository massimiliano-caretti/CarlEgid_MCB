"""
Mesh primitives as plain numbers (pure Python, no bpy): the object library's builders (lib_*.py) compose them into
parts, and the objects kit turns the parts into Blender meshes. Every function returns (vertices, faces) with faces
wound outwards; helpers move, scale and turn them.

    box(sx, sy, sz, centre)                     an axis-aligned box
    cylinder(r, h, base, segments, cap)          upright, from base[2] to base[2] + h
    lathe(profile, segments, base)               a surface of revolution: profile [(radius, z)] bottom to top
    sphere(r, centre, rings, segments)           a UV sphere; ellipsoid(rx, ry, rz, centre)
    tube(a, b, r)                                a capped cylinder between two points
    torus(R, r, centre)                          a ring lying flat
    prism(points2d, z0, z1)                      a 2D outline (counter-clockwise) extruded upwards
    merge(*meshes), moved(mesh, d), scaled(mesh, s), turned_z(mesh, deg), turned_x/y, bounds(mesh)
"""

from __future__ import annotations

import math

Vec = tuple[float, float, float]
Mesh = tuple[list[Vec], list[tuple[int, ...]]]


def box(sx: float, sy: float, sz: float, centre: Vec = (0.0, 0.0, 0.0)) -> Mesh:
    cx, cy, cz = centre
    hx, hy, hz = sx / 2, sy / 2, sz / 2
    verts = [(cx + x * hx, cy + y * hy, cz + z * hz) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return verts, faces


def lathe(profile, segments: int = 24, base: Vec = (0.0, 0.0, 0.0), cap_bottom: bool = True,
          cap_top: bool = True, sx: float = 1.0, sy: float = 1.0) -> Mesh:
    """A surface of revolution around Z: profile [(radius, z)] from bottom to top; radius 0 makes a pole."""
    bx, by, bz = base
    verts: list[Vec] = []
    rings: list[list[int]] = []
    for radius, z in profile:
        if radius <= 1e-9:
            rings.append([len(verts)])
            verts.append((bx, by, bz + z))
            continue
        ring = []
        for k in range(segments):
            a = 2 * math.pi * k / segments
            ring.append(len(verts))
            verts.append((bx + radius * sx * math.cos(a), by + radius * sy * math.sin(a), bz + z))
        rings.append(ring)
    faces: list[tuple[int, ...]] = []
    for low, high in zip(rings, rings[1:]):
        if len(low) == 1 and len(high) == 1:
            continue
        for k in range(segments):
            k1 = (k + 1) % segments
            if len(low) == 1:
                faces.append((low[0], high[k], high[k1])[::-1][::-1] if False else (low[0], high[k1], high[k])[::-1])
            elif len(high) == 1:
                faces.append((low[k], low[k1], high[0]))
            else:
                faces.append((low[k], low[k1], high[k1], high[k]))
    if cap_bottom and len(rings[0]) > 1:
        faces.append(tuple(reversed(rings[0])))
    if cap_top and len(rings[-1]) > 1:
        faces.append(tuple(rings[-1]))
    return verts, faces


def cylinder(radius: float, height: float, base: Vec = (0.0, 0.0, 0.0), segments: int = 20,
             cap: bool = True, top_radius: float | None = None) -> Mesh:
    top = radius if top_radius is None else top_radius
    return lathe([(radius, 0.0), (top, height)], segments, base, cap, cap)


def sphere(radius: float, centre: Vec = (0.0, 0.0, 0.0), rings: int = 10, segments: int = 16) -> Mesh:
    return ellipsoid(radius, radius, radius, centre, rings, segments)


def ellipsoid(rx: float, ry: float, rz: float, centre: Vec = (0.0, 0.0, 0.0), rings: int = 10,
              segments: int = 16) -> Mesh:
    cx, cy, cz = centre
    profile = [(math.sin(math.pi * i / rings), -math.cos(math.pi * i / rings)) for i in range(rings + 1)]
    profile[0], profile[-1] = (0.0, -1.0), (0.0, 1.0)
    verts, faces = lathe(profile, segments, (0.0, 0.0, 0.0), False, False)
    return [(cx + x * rx, cy + y * ry, cz + z * rz) for x, y, z in verts], faces


def torus(major: float, minor: float, centre: Vec = (0.0, 0.0, 0.0), segments: int = 24, sides: int = 10) -> Mesh:
    cx, cy, cz = centre
    verts, faces = [], []
    for i in range(segments):
        a = 2 * math.pi * i / segments
        for j in range(sides):
            b = 2 * math.pi * j / sides
            r = major + minor * math.cos(b)
            verts.append((cx + r * math.cos(a), cy + r * math.sin(a), cz + minor * math.sin(b)))
    for i in range(segments):
        for j in range(sides):
            a, b = i * sides + j, ((i + 1) % segments) * sides + j
            c, d = ((i + 1) % segments) * sides + (j + 1) % sides, i * sides + (j + 1) % sides
            faces.append((a, b, c, d))
    return verts, faces


def prism(points, z0: float, z1: float) -> Mesh:
    """A 2D outline [(x, y)] (counter-clockwise seen from above) extruded from z0 to z1, capped."""
    n = len(points)
    verts = [(x, y, z0) for x, y in points] + [(x, y, z1) for x, y in points]
    faces = [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    faces += [(k, (k + 1) % n, n + (k + 1) % n, n + k) for k in range(n)]
    return verts, faces


def side_prism(points, y0: float, y1: float) -> Mesh:
    """A profile [(x, z)] in the XZ plane (counter-clockwise seen from -Y) extruded from y0 to y1 (a car's side)."""
    verts, faces = prism(points, y0, y1)
    return [(x, z_as_y, y) for x, y, z_as_y in verts], [tuple(reversed(f)) for f in faces]


def tube(a: Vec, b: Vec, radius: float, segments: int = 10, radius_b: float | None = None) -> Mesh:
    """A capped cylinder from a to b."""
    axis = tuple(bb - aa for aa, bb in zip(a, b))
    length = math.sqrt(sum(c * c for c in axis)) or 1e-9
    w = tuple(c / length for c in axis)
    helper = (1.0, 0.0, 0.0) if abs(w[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(w, helper))
    v = _cross(w, u)
    rb = radius if radius_b is None else radius_b
    verts = []
    for end, r in ((a, radius), (b, rb)):
        for k in range(segments):
            t = 2 * math.pi * k / segments
            verts.append(tuple(end[i] + r * (math.cos(t) * u[i] + math.sin(t) * v[i]) for i in range(3)))
    faces = [tuple(range(segments - 1, -1, -1)), tuple(range(segments, 2 * segments))]
    faces += [(k, (k + 1) % segments, segments + (k + 1) % segments, segments + k) for k in range(segments)]
    return verts, faces


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(sum(c * c for c in v)) or 1e-9
    return tuple(c / n for c in v)


def merge(*meshes: Mesh) -> Mesh:
    verts: list[Vec] = []
    faces: list[tuple[int, ...]] = []
    for mv, mf in meshes:
        offset = len(verts)
        verts += list(mv)
        faces += [tuple(i + offset for i in f) for f in mf]
    return verts, faces


def moved(mesh: Mesh, d: Vec) -> Mesh:
    return [(x + d[0], y + d[1], z + d[2]) for x, y, z in mesh[0]], mesh[1]


def scaled(mesh: Mesh, s, about: Vec = (0.0, 0.0, 0.0)) -> Mesh:
    sx, sy, sz = (s, s, s) if isinstance(s, (int, float)) else s
    ax, ay, az = about
    return [(ax + (x - ax) * sx, ay + (y - ay) * sy, az + (z - az) * sz) for x, y, z in mesh[0]], mesh[1]


def turned_z(mesh: Mesh, degrees: float, about: Vec = (0.0, 0.0, 0.0)) -> Mesh:
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    ax, ay, _ = about
    return [(ax + (x - ax) * c - (y - ay) * s, ay + (x - ax) * s + (y - ay) * c, z) for x, y, z in mesh[0]], mesh[1]


def turned_x(mesh: Mesh, degrees: float, about: Vec = (0.0, 0.0, 0.0)) -> Mesh:
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    _, ay, az = about
    return [(x, ay + (y - ay) * c - (z - az) * s, az + (y - ay) * s + (z - az) * c) for x, y, z in mesh[0]], mesh[1]


def turned_y(mesh: Mesh, degrees: float, about: Vec = (0.0, 0.0, 0.0)) -> Mesh:
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    ax, _, az = about
    return [(ax + (x - ax) * c + (z - az) * s, y, az - (x - ax) * s + (z - az) * c) for x, y, z in mesh[0]], mesh[1]


def bounds(mesh: Mesh) -> tuple[Vec, Vec]:
    xs, ys, zs = zip(*mesh[0])
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def fit(mesh: Mesh, size: Vec) -> Mesh:
    """The mesh scaled and moved so its bounds are exactly size, bottom centre at the origin."""
    (x0, y0, z0), (x1, y1, z1) = bounds(mesh)
    sx = size[0] / max(1e-9, x1 - x0)
    sy = size[1] / max(1e-9, y1 - y0)
    sz = size[2] / max(1e-9, z1 - z0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return [((x - cx) * sx, (y - cy) * sy, (z - z0) * sz) for x, y, z in mesh[0]], mesh[1]
