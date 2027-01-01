"""
Geometry helpers of the procedural quadruped (pure Python, no bpy): smooth centre paths, frames carried along them,
lofts of rounded sections with each vertex's place on the path (for the skin weights and the coat masks), spherical
caps (an iris, a pupil, an eyelid), and the bone frames.

    path(points, samples) -> [point]                       a Catmull-Rom curve through the points
    frames(points, up) -> [(tangent, up, side)]            parallel transport of `up` along the points
    loft(points, radii, up, ring, power) -> Loft           rounded sections (half width, half height) round a path
    cap(centre, frame, radius, ax, az, rings, segments)    a patch of a sphere round frame[0] (elliptic angles)
    frame_quat(direction, ref) -> quaternion               a bone's frame: Y along it, Z towards ref
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .motion_math import q_from_matrix, v_add, v_cross, v_dot, v_len, v_scale, v_sub, v_unit

Vec = tuple[float, float, float]


def lerp(a: Vec, b: Vec, t: float) -> Vec:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def smoothstep(e0: float, e1: float, x: float) -> float:
    if e0 == e1:
        return 1.0 if x >= e1 else 0.0
    t = max(0.0, min(1.0, (x - e0) / (e1 - e0)))
    return t * t * (3.0 - 2.0 * t)


def rotate(v: Vec, axis: Vec, angle: float) -> Vec:
    """v turned about a unit axis through the origin (Rodrigues)."""
    c, s = math.cos(angle), math.sin(angle)
    d = v_dot(axis, v)
    cr = v_cross(axis, v)
    return (v[0] * c + cr[0] * s + axis[0] * d * (1 - c), v[1] * c + cr[1] * s + axis[1] * d * (1 - c),
            v[2] * c + cr[2] * s + axis[2] * d * (1 - c))


def _catmull(p0, p1, p2, p3, t):
    t2, t3 = t * t, t * t * t
    return tuple(0.5 * (2 * p1[i] + (-p0[i] + p2[i]) * t + (2 * p0[i] - 5 * p1[i] + 4 * p2[i] - p3[i]) * t2
                        + (-p0[i] + 3 * p1[i] - 3 * p2[i] + p3[i]) * t3) for i in range(len(p1)))


def path(points: list, samples: int) -> list:
    """A Catmull-Rom curve through the points (any dimension: position, or position + radii), `samples` points."""
    if len(points) < 2:
        return list(points)
    ext = [tuple(2 * a - b for a, b in zip(points[0], points[1]))] + list(points) + \
          [tuple(2 * a - b for a, b in zip(points[-1], points[-2]))]
    spans = len(points) - 1
    out = []
    for k in range(samples):
        u = k / (samples - 1) * spans
        i = min(spans - 1, int(u))
        out.append(_catmull(ext[i], ext[i + 1], ext[i + 2], ext[i + 3], u - i))
    return out


def arc_lengths(points: list) -> list[float]:
    out, total = [0.0], 0.0
    for a, b in zip(points, points[1:]):
        total += math.dist(a[:3], b[:3])
        out.append(total)
    return out


def frames(points: list, up: Vec) -> list[tuple[Vec, Vec, Vec]]:
    """(tangent, up, side) at every point: the up vector carried along without twisting (side = tangent x up)."""
    n = len(points)
    out = []
    current = v_unit(up)
    for i in range(n):
        a, b = points[max(0, i - 1)], points[min(n - 1, i + 1)]
        tangent = v_unit(v_sub(b[:3], a[:3]))
        current = v_sub(current, v_scale(tangent, v_dot(current, tangent)))
        if v_len(current) < 1e-9:
            current = v_unit(v_cross(tangent, (0.0, 1.0, 0.0)))
        current = v_unit(current)
        out.append((tangent, current, v_unit(v_cross(tangent, current))))
    return out


@dataclass
class Loft:
    verts: list = field(default_factory=list)
    faces: list = field(default_factory=list)
    s: list = field(default_factory=list)              # arc length of each vertex's section along the path
    across: list = field(default_factory=list)         # (side, up) of each vertex on its section, -1..1
    stations: list = field(default_factory=list)       # (centre, tangent, up, side, half width, half height, s)


def _section(power: float, a: float) -> tuple[float, float]:
    c, s = math.cos(a), math.sin(a)
    n = 2.0 / power
    return math.copysign(abs(c) ** n, c), math.copysign(abs(s) ** n, s)


def loft(centres: list, radii: list, up: Vec, ring: int = 16, power: float = 2.3, cap_start: bool = True,
         cap_end: bool = True, flatten: list | None = None) -> Loft:
    """
    Sections round a path: radii [(half width, half height)] per point (half height along the carried `up`, half
    width along side). flatten: per point, how far the lower half of the section is pressed up (0: round, 0.6: a
    flat belly). The ends close on a pole one sixth of the last radius beyond the end. Faces wind outwards.
    """
    out = Loft()
    fr = frames(centres, up)
    s_of = arc_lengths(centres)
    rings = []
    for i, (centre, (hw, hh), (tangent, upv, side)) in enumerate(zip(centres, radii, fr)):
        flat = flatten[i] if flatten else 0.0
        ring_ids = []
        for k in range(ring):
            a = 2 * math.pi * k / ring
            cy, cz = _section(power, a)
            zz = cz * hh * (1.0 - flat if cz < 0 else 1.0)
            p = v_add(centre[:3], v_add(v_scale(side, cy * hw), v_scale(upv, zz)))
            ring_ids.append(len(out.verts))
            out.verts.append(p)
            out.s.append(s_of[i])
            out.across.append((cy, cz))
        rings.append(ring_ids)
        out.stations.append((centre[:3], tangent, upv, side, hw, hh, s_of[i]))
    for low, high in zip(rings, rings[1:]):
        for k in range(ring):
            k1 = (k + 1) % ring
            out.faces.append((low[k], high[k], high[k1], low[k1]))
    if cap_start:
        centre, tangent, _u, _s, hw, hh, s0 = out.stations[0]
        pole = len(out.verts)
        out.verts.append(v_sub(centre, v_scale(tangent, min(hw, hh) / 6)))
        out.s.append(s0)
        out.across.append((0.0, 0.0))
        for k in range(ring):
            out.faces.append((rings[0][(k + 1) % ring], pole, rings[0][k]))
    if cap_end:
        centre, tangent, _u, _s, hw, hh, s1 = out.stations[-1]
        pole = len(out.verts)
        out.verts.append(v_add(centre, v_scale(tangent, min(hw, hh) / 6)))
        out.s.append(s1)
        out.across.append((0.0, 0.0))
        for k in range(ring):
            out.faces.append((rings[-1][k], pole, rings[-1][(k + 1) % ring]))
    return out


def cap(centre: Vec, axes: tuple[Vec, Vec, Vec], radius: float, ax: float, az: float, rings: int = 5,
        segments: int = 16) -> tuple[list, list]:
    """
    A patch of the sphere of `radius` round axes[0] (the look direction), its rim at `ax` radians sideways (towards
    axes[1]) and `az` up (axes[2]): a round iris, a slit or a bar pupil, an eyelid. Faces wind outwards.
    """
    fwd, side, upv = axes
    verts = [v_add(centre, v_scale(fwd, radius))]
    faces = []
    tx, tz = math.tan(min(ax, 1.45)), math.tan(min(az, 1.45))
    for r in range(1, rings + 1):
        rho = r / rings
        for k in range(segments):
            phi = 2 * math.pi * k / segments
            across = v_add(v_scale(side, rho * tx * math.cos(phi)), v_scale(upv, rho * tz * math.sin(phi)))
            d = v_unit(v_add(fwd, across))
            verts.append(v_add(centre, v_scale(d, radius)))
    for k in range(segments):
        faces.append((0, 1 + k, 1 + (k + 1) % segments))
    for r in range(1, rings):
        a0, b0 = 1 + (r - 1) * segments, 1 + r * segments
        for k in range(segments):
            k1 = (k + 1) % segments
            faces.append((a0 + k, b0 + k, b0 + k1, a0 + k1))
    return verts, faces


def shell(centre: Vec, pole: Vec, radius: float, reach: float, rings: int = 7, segments: int = 18,
          thickness: float = 0.0) -> tuple[list, list]:
    """A spherical cap round `pole` from 0 to `reach` radians, closed by an inner copy `thickness` below it (an
    eyelid). Faces wind outwards."""
    pole = v_unit(pole)
    helper = (0.0, 0.0, 1.0) if abs(pole[2]) < 0.9 else (1.0, 0.0, 0.0)
    e1 = v_unit(v_cross(pole, helper))
    e2 = v_cross(pole, e1)
    verts, faces = [], []

    def layer(r):
        start = len(verts)
        verts.append(v_add(centre, v_scale(pole, r)))
        for i in range(1, rings + 1):
            theta = reach * i / rings
            for k in range(segments):
                phi = 2 * math.pi * k / segments
                d = v_add(v_scale(pole, math.cos(theta)), v_add(v_scale(e1, math.sin(theta) * math.cos(phi)),
                                                                 v_scale(e2, math.sin(theta) * math.sin(phi))))
                verts.append(v_add(centre, v_scale(d, r)))
        return start

    outer = layer(radius)
    inner = layer(radius - thickness) if thickness > 0 else None
    for base, flip in ((outer, False), (inner, True)):
        if base is None:
            continue
        for k in range(segments):
            tri = (base, base + 1 + k, base + 1 + (k + 1) % segments)
            faces.append(tri[::-1] if flip else tri)
        for i in range(1, rings):
            a0, b0 = base + 1 + (i - 1) * segments, base + 1 + i * segments
            for k in range(segments):
                k1 = (k + 1) % segments
                quad = (a0 + k, b0 + k, b0 + k1, a0 + k1)
                faces.append(quad[::-1] if flip else quad)
    if inner is not None:                                     # the rim joining the two layers
        a0, b0 = outer + 1 + (rings - 1) * segments, inner + 1 + (rings - 1) * segments
        for k in range(segments):
            k1 = (k + 1) % segments
            faces.append((a0 + k, a0 + k1, b0 + k1, b0 + k))
    return verts, faces


def frame_quat(direction: Vec, ref: Vec):
    """The rotation of a bone frame: Y along `direction`, Z towards `ref` (made square to Y), X = Y x Z."""
    y = v_unit(direction)
    z = v_sub(ref, v_scale(y, v_dot(ref, y)))
    if v_len(z) < 1e-9:
        z = v_sub((0.0, 0.0, 1.0), v_scale(y, y[2]))
        if v_len(z) < 1e-9:
            z = (1.0, 0.0, 0.0)
    z = v_unit(z)
    x = v_cross(y, z)
    rows = ((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2]))
    return q_from_matrix(rows)
