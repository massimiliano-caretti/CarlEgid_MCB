"""
Gulls: a seeded flock of procedural low-poly gulls (about 1.3 m wingspan, white body, grey wings with black tips,
yellow beak) that glide and flap over the sea along the beach, near the action. Each wing is two parts (arm and hand)
so a flap bends like a bird's, not like a door; bursts of flapping alternate with glides; every bird banks into its
turns and has its own size, phase, height and wander. The meshes are shared by all the birds (linked duplicates);
every key is written in bulk (one fcurve per channel), so 40 birds cost well under a second.

params: {"count": 0..40, "speed_mps": 7.0, "direction": 1}
result: {"objects": [...], "birds": n}
"""

from __future__ import annotations

import math as _math

KIT = "gulls"
ORDER = 50

BODY_RINGS = [(-0.24, 0.0, 0.010), (-0.16, 0.035, 0.0), (-0.06, 0.058, 0.0), (0.04, 0.060, 0.005),
              (0.12, 0.044, 0.020), (0.17, 0.038, 0.040), (0.22, 0.034, 0.046), (0.255, 0.0, 0.042)]
SEGMENTS = 6


def _body_mesh():
    """Body (lathe along +Y, the bird's forward), tail wedge and beak, with material indices 0 white, 3 beak."""
    verts, faces, mats = [], [], []
    rings = []
    for y, radius, lift in BODY_RINGS:
        ring = []
        for k in range(SEGMENTS if radius > 0 else 1):
            angle = 2 * _math.pi * k / SEGMENTS
            ring.append(len(verts))
            verts.append((radius * 0.85 * _math.cos(angle), y, lift + radius * _math.sin(angle)))
        rings.append(ring)
    for a, b in zip(rings, rings[1:]):
        for k in range(SEGMENTS):
            if len(a) == 1:
                faces.append((a[0], b[(k + 1) % SEGMENTS], b[k]))
            elif len(b) == 1:
                faces.append((a[k], a[(k + 1) % SEGMENTS], b[0]))
            else:
                faces.append((a[k], a[(k + 1) % SEGMENTS], b[(k + 1) % SEGMENTS], b[k]))
            mats.append(0)
    base = len(verts)
    verts += [(-0.02, -0.15, 0.012), (0.02, -0.15, 0.012), (0.07, -0.31, 0.02), (-0.07, -0.31, 0.02)]
    faces.append((base, base + 1, base + 2, base + 3))
    mats.append(1)
    base = len(verts)
    verts += [(-0.012, 0.245, 0.04), (0.012, 0.245, 0.04), (0.0, 0.245, 0.026), (0.0, 0.31, 0.034)]
    faces += [(base, base + 1, base + 3), (base + 1, base + 2, base + 3), (base + 2, base, base + 3)]
    mats += [3, 3, 3]
    return verts, faces, mats


def _wing_mesh(side: int, outer: bool):
    """One wing part along +X (right, side 1) or -X (left): arm 0.30 m or hand 0.36 m; hand tip black (index 2)."""
    if not outer:
        span = [(0.0, 0.05, -0.11), (0.15, 0.055, -0.115), (0.30, 0.05, -0.10)]
    else:
        span = [(0.0, 0.05, -0.10), (0.14, 0.045, -0.085), (0.24, 0.032, -0.06), (0.36, 0.0, -0.012)]
    verts, faces, mats = [], [], []
    for x, lead, trail in span:
        verts += [(side * x, lead, 0.0), (side * x, trail, 0.0)]
    for i in range(len(span) - 1):
        a = 2 * i
        faces.append((a, a + 2, a + 3, a + 1) if side > 0 else (a, a + 1, a + 3, a + 2))
        mats.append(2 if outer and i == len(span) - 2 else 1)
    return verts, faces, mats


def _materials():
    from .. import nodes

    made = []
    for name, color, rough in (("Gull white", (0.82, 0.83, 0.84, 1), 0.65), ("Gull grey", (0.36, 0.39, 0.43, 1), 0.6),
                               ("Gull black", (0.03, 0.03, 0.035, 1), 0.55), ("Gull beak", (0.85, 0.62, 0.10, 1), 0.5)):
        mat, tree = nodes.material(name)
        bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled", Roughness=rough)
        bsdf.inputs["Base Color"].default_value = color
        nodes.link(tree, nodes.hazed(tree, bsdf.outputs[0]), nodes.output(tree).inputs["Surface"])
        made.append(mat)
    return made


def _mesh(name: str, parts, materials):
    import bpy

    verts, faces, mats = parts
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    for mat in materials:
        mesh.materials.append(mat)
    mesh.polygons.foreach_set("material_index", mats)
    mesh.update()
    return mesh


def flight(ctx, index: int, frames: list[int], speed: float, direction: int, centre_x: float) -> dict:
    """One bird's keys: positions, body angles and wing angles per frame (plain numbers, no bpy)."""
    rng = ctx.rng(f"gull-{index}")
    offset = (rng.uniform(-18.0, 18.0), rng.uniform(-34.0, -5.0), rng.uniform(2.5, 11.0))
    pace = speed * rng.uniform(0.82, 1.18) * direction
    wander = [(rng.uniform(1.5, 5.0), rng.uniform(0.08, 0.25), rng.uniform(0, 6.283)) for _ in range(3)]
    flap_hz, phase = rng.uniform(2.6, 3.4), rng.uniform(0, 6.283)
    burst_period, burst_phase = rng.uniform(3.0, 6.0), rng.uniform(0, 6.283)
    positions = []
    for frame in frames:
        t = (frame - frames[0]) / ctx.fps
        x = centre_x + offset[0] + pace * t + wander[0][0] * _math.sin(wander[0][1] * t * 6.283 + wander[0][2])
        y = offset[1] + wander[1][0] * _math.sin(wander[1][1] * t * 6.283 + wander[1][2])
        z = offset[2] + 0.4 * wander[2][0] * _math.sin(wander[2][1] * t * 6.283 + wander[2][2])
        positions.append((x, y, z))
    yaw, pitch, roll, arm, hand = [], [], [], [], []
    last_yaw = None
    for i, frame in enumerate(frames):
        a, b = positions[max(0, i - 1)], positions[min(len(positions) - 1, i + 1)]
        vx, vy, vz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        heading = _math.atan2(vy, vx) - _math.pi / 2
        if last_yaw is not None:                                    # unwrapped: no spin between two frames
            heading = last_yaw + ((heading - last_yaw + _math.pi) % (2 * _math.pi) - _math.pi)
        turn = 0.0 if last_yaw is None else heading - last_yaw
        last_yaw = heading
        yaw.append(heading)
        pitch.append(_math.atan2(vz, max(1e-3, _math.hypot(vx, vy))) * 0.8)
        roll.append(max(-0.7, min(0.7, -turn * ctx.fps * 0.35)))
        t = (frame - frames[0]) / ctx.fps
        burst = 0.5 + 0.5 * _math.sin(2 * _math.pi * t / burst_period + burst_phase)
        envelope = max(0.0, min(1.0, (burst - 0.35) / 0.3))            # flapping bursts, glides in between
        beat = _math.sin(2 * _math.pi * flap_hz * t + phase)
        arm.append(0.10 + envelope * 0.55 * beat)
        hand.append(-0.05 + envelope * 0.45 * _math.sin(2 * _math.pi * flap_hz * t + phase - 0.7))
    return {"positions": positions, "yaw": yaw, "pitch": pitch, "roll": roll, "arm": arm, "hand": hand,
            "scale": rng.uniform(0.88, 1.12)}


def build(ctx, params: dict) -> dict:
    import bpy

    from .. import nodes

    count = max(0, min(40, int(params.get("count", 8))))
    if count == 0:
        return {"objects": [], "birds": 0}
    direction = 1 if int(params.get("direction", 1)) >= 0 else -1
    speed = max(0.0, min(14.0, float(params.get("speed_mps", 7.0))))
    frames = list(range(ctx.frame_start, ctx.frame_end + 1))
    seconds = len(frames) / ctx.fps
    centre_x = -direction * speed * seconds / 2
    materials = _materials()
    body_mesh = _mesh("Gull body", _body_mesh(), materials)
    wing_meshes = {(side, outer): _mesh(f"Gull wing {side} {outer}", _wing_mesh(side, outer), materials)
                   for side in (1, -1) for outer in (False, True)}
    group = nodes.collection("Gulls")
    made = []
    for index in range(count):
        keys = flight(ctx, index, frames, speed, direction, centre_x)
        body = bpy.data.objects.new(f"Gull {index + 1}", body_mesh)
        group.objects.link(body)
        body.scale = (keys["scale"],) * 3
        body.rotation_mode = "XYZ"
        for axis in range(3):
            nodes.animate(body, "location", axis, frames, [p[axis] for p in keys["positions"]], "LINEAR")
        nodes.animate(body, "rotation_euler", 0, frames, keys["pitch"], "LINEAR")
        nodes.animate(body, "rotation_euler", 1, frames, keys["roll"], "LINEAR")
        nodes.animate(body, "rotation_euler", 2, frames, keys["yaw"], "LINEAR")
        made.append(body.name)
        for side in (1, -1):
            arm = bpy.data.objects.new(f"Gull {index + 1} arm {side}", wing_meshes[(side, False)])
            hand = bpy.data.objects.new(f"Gull {index + 1} hand {side}", wing_meshes[(side, True)])
            for part in (arm, hand):
                group.objects.link(part)
            arm.parent, arm.location = body, (side * 0.045, 0.02, 0.03)
            hand.parent, hand.location = arm, (side * 0.30, 0.0, 0.0)
            nodes.animate(arm, "rotation_euler", 1, frames, [-side * a for a in keys["arm"]], "LINEAR")
            nodes.animate(hand, "rotation_euler", 1, frames, [-side * h for h in keys["hand"]], "LINEAR")
            made += [arm.name, hand.name]
    ctx.progress(f"gulls: {count} birds")
    return {"objects": made, "birds": count}
