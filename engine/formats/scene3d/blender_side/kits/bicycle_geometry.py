"""
A road bike as numbers (pure Python): frame geometry sized to the rider, the parts as vertex/face lists, the
rider's fit (saddle height from the leg, torso lean from the arm reach) and the drivetrain maths.

Bike frame of reference: the bike goes towards -Y (like the characters), +Z up, X to the rider's left; the origin is
on the ground halfway between the two tyre contact points. Typical road geometry: 700x25c wheels (0.335 m radius),
73.5 deg seat tube, 73 deg head tube, 410 mm chainstays, 70 mm bottom-bracket drop, 172.5 mm cranks; stack and reach
scale with the rider's height.
"""

from __future__ import annotations

import math

from .motion_math import Vec, v_add, v_cross, v_len, v_scale, v_sub, v_unit

WHEEL_RADIUS = 0.335
CRANK = 0.1725
PEDAL_X = 0.105                       # pedal spindle centre from the bike's mid-plane
BAR_HALF_WIDTH = 0.21
CADENCE_RPM = 88.0

Mesh = tuple[list[Vec], list[tuple[int, ...]], list[int]]       # vertices, faces, material slot per face


def frame_points(height: float, saddle: float | None = None) -> dict[str, Vec]:
    """Key points of a frame for a rider `height` metres tall; `saddle` = bottom bracket to saddle top (metres)."""
    k = height / 1.75
    seat_dir = (0.0, math.cos(math.radians(73.5)), math.sin(math.radians(73.5)))      # up and back (+Y)
    head_dir = (0.0, -math.cos(math.radians(73.0)), -math.sin(math.radians(73.0)))    # down and forward
    bb = (0.0, 0.0, WHEEL_RADIUS - 0.07)
    rear = (0.0, math.sqrt(0.41 ** 2 - 0.07 ** 2), WHEEL_RADIUS)
    stack, reach = 0.555 * k, 0.385 * k
    head_top = (0.0, -reach, bb[2] + stack)
    head_bottom = v_add(head_top, v_scale(head_dir, 0.15 * k))
    t = (head_bottom[2] - WHEEL_RADIUS) / -head_dir[2]
    front = v_add(v_add(head_bottom, v_scale(head_dir, t)), (0.0, -0.045, 0.0))
    seat_len = 0.53 * k
    saddle = saddle if saddle is not None else 0.883 * 0.47 * height
    points = {"bb": bb, "rear": rear, "front": front, "head_top": head_top, "head_bottom": head_bottom,
              "seat_top": v_add(bb, v_scale(seat_dir, seat_len)), "saddle": v_add(bb, v_scale(seat_dir, saddle))}
    stem = v_add(head_top, (0.0, 0.0, 0.03))
    bar = v_add(stem, (0.0, -0.10 * k, 0.015))
    points["stem"], points["bar"] = stem, bar
    for side, x in (("l", BAR_HALF_WIDTH), ("r", -BAR_HALF_WIDTH)):
        points[f"hood_{side}"] = v_add(bar, (x, -0.075, -0.01))
    middle = (rear[1] + front[1]) / 2.0                     # put the origin halfway between the wheels, on the ground
    return {name: (p[0], p[1] - middle, p[2]) for name, p in points.items()}


def wheelbase(points: dict[str, Vec]) -> float:
    return points["rear"][1] - points["front"][1]


def tube(a: Vec, b: Vec, radius: float, segments: int = 8, slot: int = 0, mesh: Mesh | None = None) -> Mesh:
    """A capped cylinder from a to b, appended to mesh (a new one when None)."""
    verts, faces, slots = mesh if mesh is not None else ([], [], [])
    axis = v_unit(v_sub(b, a))
    helper = (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = v_unit(v_cross(axis, helper))
    w = v_cross(axis, u)
    base = len(verts)
    for end in (a, b):
        for i in range(segments):
            angle = 2.0 * math.pi * i / segments
            offset = v_add(v_scale(u, radius * math.cos(angle)), v_scale(w, radius * math.sin(angle)))
            verts.append(v_add(end, offset))
    for i in range(segments):
        j = (i + 1) % segments
        faces.append((base + i, base + j, base + segments + j, base + segments + i))
        slots.append(slot)
    faces.append(tuple(base + i for i in reversed(range(segments))))
    faces.append(tuple(base + segments + i for i in range(segments)))
    slots.extend([slot, slot])
    return verts, faces, slots


def torus(centre: Vec, major: float, minor: float, rings: int = 48, sides: int = 8, slot: int = 0,
          mesh: Mesh | None = None) -> Mesh:
    """A ring in the bike's YZ plane (a wheel's rim or tyre), axis along X."""
    verts, faces, slots = mesh if mesh is not None else ([], [], [])
    base = len(verts)
    for i in range(rings):
        a = 2.0 * math.pi * i / rings
        for j in range(sides):
            b = 2.0 * math.pi * j / sides
            r = major + minor * math.cos(b)
            verts.append((centre[0] + minor * math.sin(b), centre[1] + r * math.cos(a), centre[2] + r * math.sin(a)))
    for i in range(rings):
        for j in range(sides):
            i2, j2 = (i + 1) % rings, (j + 1) % sides
            faces.append((base + i * sides + j, base + i2 * sides + j, base + i2 * sides + j2, base + i * sides + j2))
            slots.append(slot)
    return verts, faces, slots


def box(centre: Vec, size: Vec, slot: int = 0, mesh: Mesh | None = None) -> Mesh:
    verts, faces, slots = mesh if mesh is not None else ([], [], [])
    base = len(verts)
    hx, hy, hz = size[0] / 2.0, size[1] / 2.0, size[2] / 2.0
    for dx, dy, dz in ((-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1),
                       (-1, 1, 1)):
        verts.append((centre[0] + dx * hx, centre[1] + dy * hy, centre[2] + dz * hz))
    for f in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        faces.append(tuple(base + i for i in f))
        slots.append(slot)
    return verts, faces, slots


def wheel_mesh(spokes: int = 24) -> Mesh:
    """A wheel at the origin, axis X: tyre (slot 0), rim (slot 1), hub and spokes (slot 2)."""
    mesh = torus((0.0, 0.0, 0.0), WHEEL_RADIUS - 0.013, 0.0125, rings=64, sides=8, slot=0)
    mesh = torus((0.0, 0.0, 0.0), 0.300, 0.011, rings=64, sides=6, slot=1, mesh=mesh)
    mesh = tube((-0.05, 0.0, 0.0), (0.05, 0.0, 0.0), 0.018, 10, slot=2, mesh=mesh)
    for i in range(spokes):
        angle = 2.0 * math.pi * (i + 0.5 * (i % 2)) / spokes
        side = 0.03 if i % 2 else -0.03
        rim = (0.0, 0.29 * math.cos(angle), 0.29 * math.sin(angle))
        hub = (side, 0.022 * math.cos(angle), 0.022 * math.sin(angle))
        mesh = tube(hub, rim, 0.0012, 3, slot=2, mesh=mesh)
    return mesh


def frame_mesh(p: dict[str, Vec]) -> Mesh:
    """Frame and fork (slot 0, paint), seat post, stem, bar and saddle (slot 1, black)."""
    mesh = tube(p["bb"], p["head_bottom"], 0.021, 10)
    mesh = tube(p["seat_top"], p["head_top"], 0.016, 10, mesh=mesh)
    mesh = tube(p["bb"], p["seat_top"], 0.016, 10, mesh=mesh)
    mesh = tube(p["head_bottom"], p["head_top"], 0.020, 10, mesh=mesh)
    for x in (0.062, -0.062):
        axle = v_add(p["rear"], (x, 0.0, 0.0))
        mesh = tube(v_add(p["bb"], (x * 0.45, 0.0, 0.0)), axle, 0.009, 6, mesh=mesh)
        mesh = tube(v_add(p["seat_top"], (x * 0.25, 0.01, -0.03)), axle, 0.008, 6, mesh=mesh)
        mesh = tube(v_add(p["head_bottom"], (x * 0.6, 0.0, 0.0)), v_add(p["front"], (x * 0.85, 0.0, 0.0)), 0.011, 6,
                    mesh=mesh)
    mesh = tube(p["seat_top"], p["saddle"], 0.0135, 8, slot=1, mesh=mesh)
    mesh = tube(p["head_top"], p["stem"], 0.016, 8, slot=1, mesh=mesh)
    mesh = tube(p["stem"], p["bar"], 0.016, 8, slot=1, mesh=mesh)
    bar = p["bar"]
    mesh = tube(v_add(bar, (BAR_HALF_WIDTH, 0, 0)), v_add(bar, (-BAR_HALF_WIDTH, 0, 0)), 0.0125, 8, slot=1, mesh=mesh)
    for x in (BAR_HALF_WIDTH, -BAR_HALF_WIDTH):
        bend = [v_add(bar, (x, dy, dz)) for dy, dz in ((0.0, 0.0), (-0.075, -0.01), (-0.105, -0.06),
                                                       (-0.075, -0.125), (-0.01, -0.135))]
        for a, b in zip(bend, bend[1:]):
            mesh = tube(a, b, 0.0125, 8, slot=1, mesh=mesh)
    s = p["saddle"]
    mesh = box(v_add(s, (0.0, 0.03, -0.012)), (0.14, 0.12, 0.03), slot=1, mesh=mesh)
    mesh = box(v_add(s, (0.0, -0.08, -0.014)), (0.045, 0.15, 0.022), slot=1, mesh=mesh)
    return mesh


def crank_mesh() -> Mesh:
    """Chainring and the two arms at the bottom bracket (origin), arms along +-Y... rotating about X."""
    mesh = torus((-0.05, 0.0, 0.0), 0.098, 0.004, rings=48, sides=5)
    mesh = tube((PEDAL_X - 0.02, 0.0, 0.0), (-PEDAL_X + 0.02, 0.0, 0.0), 0.012, 8, mesh=mesh)
    mesh = tube((PEDAL_X - 0.025, 0.0, 0.0), (PEDAL_X - 0.025, 0.0, -CRANK), 0.009, 6, mesh=mesh)
    mesh = tube((-PEDAL_X + 0.025, 0.0, 0.0), (-PEDAL_X + 0.025, 0.0, CRANK), 0.009, 6, mesh=mesh)
    return mesh


def pedal_mesh() -> Mesh:
    return box((0.0, 0.0, 0.0), (0.07, 0.09, 0.014))


def gear_ratio(speed: float, cadence_rpm: float = CADENCE_RPM) -> float:
    """Wheel turns per crank turn that give this cadence at this speed (a real road gear lies between 1.5 and 4.2)."""
    wheel_rps = speed / (2.0 * math.pi * WHEEL_RADIUS)
    return max(1.5, min(4.2, wheel_rps / (cadence_rpm / 60.0)))


def wheel_angle(distance: float) -> float:
    """Wheel rotation (radians, about +X) after rolling `distance` metres forward (-Y): no skidding."""
    return distance / WHEEL_RADIUS


def saddle_height(leg_upper: float, leg_lower: float, hip_from_saddle: Vec, ankle_from_pedal: Vec,
                  height: float, extension: float = 0.95) -> float:
    """Bottom bracket to saddle top such that, pedal at the bottom, hip to ankle = extension * leg length."""
    want = extension * (leg_upper + leg_lower)
    low, high = 0.45, 0.95
    for _ in range(40):
        mid = (low + high) / 2.0
        p = frame_points(height, mid)
        hip = v_add(p["saddle"], hip_from_saddle)
        ankle = v_add(v_add(p["bb"], (0.0, 0.0, -CRANK)), ankle_from_pedal)
        if v_len(v_sub(hip, ankle)) > want:
            high = mid
        else:
            low = mid
    return (low + high) / 2.0
