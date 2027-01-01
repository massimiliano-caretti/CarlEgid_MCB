"""
Camera: five shots that follow the subject smoothly and never go through the ground or the sea.

    wide      a high static camera on the land side, panning slowly with the subject (28 mm)
    tracking  a dolly beside the subject on the land side, a little behind it (50 mm, shallow focus on the subject)
    low       close and low, ahead of the subject, looking up (24 mm)
    orbit     a half circle around the subject over the clip (35 mm)
    aerial    a drone above and behind the subject, looking down (28 mm, deep focus)

The subject: ctx.results["actors"]["focus"] (an Empty following the group's centre) when follow = "actors" and the
actors kit made it; else a virtual subject moving along ctx.path("track") (or the shoreline, a few metres inland) at
`speed_mps`. Its path is sampled once per frame (heavy modifiers paused while sampling), smoothed forwards and
backwards (no lag, no jitter), and the camera keeps its clearance above the tagged ground (BVH ray casts, built once).

params: {"shot": "tracking", "follow": "actors|none", "direction": 1, "speed_mps": 4.5}
result: {"objects": ["Camera", "Camera Target"], "shot": "...", "lens_mm": 50, "subject": "actors|path"}
"""

from __future__ import annotations

import math as _math

KIT = "camera"
ORDER = 70

LENS = {"wide": 28.0, "tracking": 40.0, "low": 24.0, "orbit": 35.0, "aerial": 28.0}
FSTOP = {"wide": 11.0, "tracking": 4.0, "low": 3.5, "orbit": 5.6, "aerial": 16.0}
CLEARANCE = {"low": 0.3}


def smooth(points: list, passes: int = 2, strength: float = 0.82) -> list:
    """Zero-phase exponential smoothing (forwards then backwards, `passes` times) of a list of 3-tuples."""
    values = [list(p) for p in points]
    for _ in range(passes):
        for order in (range(1, len(values)), range(len(values) - 2, -1, -1)):
            step = -1 if order.step < 0 else 1
            for i in order:
                prev = values[i - step]
                values[i] = [strength * a + (1 - strength) * b for a, b in zip(prev, values[i])]
    return [tuple(v) for v in values]


def _along(path: list, distance: float) -> tuple:
    """The point `distance` metres along a polyline (clamped to its ends, extended linearly past them)."""
    total = 0.0
    for a, b in zip(path, path[1:]):
        seg = _math.dist(a, b)
        if seg > 0 and total + seg >= distance:
            t = (distance - total) / seg
            return tuple(a[k] + (b[k] - a[k]) * t for k in range(3))
        total += seg
    a, b = path[-2], path[-1]
    seg = max(_math.dist(a, b), 1e-6)
    t = (distance - total) / seg + 1.0
    return tuple(a[k] + (b[k] - a[k]) * t for k in range(3))


def _subject_from_path(ctx, params: dict, frames: list[int]) -> list[tuple]:
    if "track" in ctx.paths:
        path = ctx.path("track")
    else:
        path = [(x, y + 3.0, z + 1.0) for x, y, z in ctx.path("shoreline")]
    direction = 1 if int(params.get("direction", 1)) >= 0 else -1
    path = path if direction > 0 else list(reversed(path))
    speed = max(0.0, min(20.0, float(params.get("speed_mps", 4.5))))
    length = sum(_math.dist(a, b) for a, b in zip(path, path[1:]))
    start = max(0.0, length / 2 - speed * len(frames) / ctx.fps / 2)
    return [_along(path, start + speed * (f - frames[0]) / ctx.fps) for f in frames]


def _subject_from_object(name: str, frames: list[int]) -> list[tuple]:
    """World positions of an object at every frame, with the heavy modifiers paused (sampling stays fast)."""
    import bpy

    scene = bpy.context.scene
    paused = []
    for obj in scene.objects:
        for modifier in getattr(obj, "modifiers", []):
            if modifier.type in ("OCEAN", "NODES", "SUBSURF") and modifier.show_viewport:
                modifier.show_viewport = False
                paused.append(modifier)
    target = bpy.data.objects[name]
    found = []
    try:
        for frame in frames:
            scene.frame_set(frame)
            found.append(tuple(target.matrix_world.translation))
    finally:
        for modifier in paused:
            modifier.show_viewport = True
        scene.frame_set(frames[0])
    return found


class Ground:
    """Heights of the tagged ground objects under a point (one BVH per object, built once)."""

    def __init__(self, extra_margin: float):
        import bpy
        from mathutils.bvhtree import BVHTree

        from .. import nodes

        depsgraph = bpy.context.evaluated_depsgraph_get()
        self.trees = [BVHTree.FromObject(obj, depsgraph) for obj in bpy.context.scene.objects
                      if obj.get(nodes.GROUND_TAG) and obj.type == "MESH"]
        self.margin = extra_margin

    def height(self, x: float, y: float) -> float:
        from mathutils import Vector

        best = -1e9
        for tree in self.trees:
            hit = tree.ray_cast(Vector((x, y, 2000.0)), Vector((0.0, 0.0, -1.0)), 4000.0)
            if hit[0] is not None:
                best = max(best, hit[0].z)
        return best + (self.margin if best > -1e8 else 0.0)


def _side(velocity: tuple) -> tuple:
    """The horizontal unit vector perpendicular to the motion, towards the land (+Y)."""
    vx, vy = velocity[0], velocity[1]
    norm = _math.hypot(vx, vy) or 1.0
    sx, sy = -vy / norm, vx / norm
    return (sx, sy, 0.0) if sy >= 0 else (-sx, -sy, 0.0)


def _unit(v: tuple) -> tuple:
    norm = _math.sqrt(sum(c * c for c in v)) or 1.0
    return tuple(c / norm for c in v)


def group_size(bounds: list, subject: list) -> float:
    """
    How wide the group itself is (metres): the actors' bounds cover the whole shot, so the distance the group's centre
    travels is taken off (else a fast pack looked like a 50 m crowd and the camera stood 36 m away: measured).
    """
    if len(bounds) != 6 or not subject:
        return 4.0
    travel_x = abs(subject[-1][0] - subject[0][0])
    travel_y = abs(subject[-1][1] - subject[0][1])
    return max(2.0, abs(bounds[3] - bounds[0]) - travel_x, abs(bounds[4] - bounds[1]) - travel_y)


def place(shot: str, subject: list, frames: int, size: float = 4.0) -> tuple[list, list]:
    """
    (camera positions, look-at points) for every frame of a shot around the smoothed subject positions; `size`: how
    wide the subject is (a group of runners), the distances grow with it so the whole group stays in frame.
    """
    grow = max(1.0, min(4.0, size / 4.0))
    velocities = []
    for i in range(len(subject)):
        a, b = subject[max(0, i - 3)], subject[min(len(subject) - 1, i + 3)]
        velocities.append(tuple(b[k] - a[k] for k in range(3)))
    if all(abs(v[0]) + abs(v[1]) < 1e-4 for v in velocities):
        velocities = [(1.0, 0.0, 0.0)] * len(subject)
    velocities = smooth(velocities, passes=3, strength=0.9)
    middle = subject[len(subject) // 2]
    cams, looks = [], []
    for i, (target, velocity) in enumerate(zip(subject, velocities)):
        forward = _unit((velocity[0], velocity[1], 0.0))
        side = _side(velocity)
        t = i / max(1, frames - 1)
        if shot == "wide":
            mid_side = _side(velocities[len(velocities) // 2])
            cam = (middle[0] + mid_side[0] * 34.0 * grow, middle[1] + mid_side[1] * 34.0 * grow, 7.0 * grow)
            look = (target[0] * 0.6 + middle[0] * 0.4, target[1] * 0.6 + middle[1] * 0.4, target[2] + 0.4)
        elif shot == "low":
            cam = (target[0] + side[0] * 3.2 * grow + forward[0] * 3.0 * grow, target[1] + side[1] * 3.2 * grow
                   + forward[1] * 3.0 * grow, 0.35)
            look = (target[0], target[1], target[2] + 0.6)
        elif shot == "orbit":
            angle = _math.radians(-70.0 + 140.0 * t)
            ox = side[0] * _math.cos(angle) - side[1] * _math.sin(angle)
            oy = side[0] * _math.sin(angle) + side[1] * _math.cos(angle)
            cam = (target[0] + ox * 11.0 * grow, target[1] + oy * 11.0 * grow, 2.6 * grow)
            look = (target[0], target[1], target[2] + 0.3)
        elif shot == "aerial":
            cam = (target[0] - forward[0] * 16.0 * grow + side[0] * 9.0 * grow, target[1] - forward[1] * 16.0 * grow
                   + side[1] * 9.0 * grow, 21.0 * grow)
            look = (target[0] + forward[0] * 7.0, target[1] + forward[1] * 7.0, target[2])
        else:                                                                   # tracking
            cam = (target[0] + side[0] * 9.0 * grow - forward[0] * 3.0, target[1] + side[1] * 9.0 * grow
                   - forward[1] * 3.0, 1.7 + 0.4 * (grow - 1.0))
            look = (target[0] + forward[0] * 1.2, target[1] + forward[1] * 1.2, target[2] + 0.2)
        cams.append(cam)
        looks.append(look)
    return smooth(cams), smooth(looks, passes=2, strength=0.7)


def _look_rotation(cam: tuple, look: tuple):
    from mathutils import Vector

    return (Vector(look) - Vector(cam)).to_track_quat("-Z", "Y")


def build(ctx, params: dict) -> dict:
    import bpy

    from .. import nodes

    shot = str(params.get("shot", "tracking"))
    shot = shot if shot in LENS else "tracking"
    frames = list(range(ctx.frame_start, ctx.frame_end + 1))
    focus = (ctx.results.get("actors") or {}).get("focus")
    following = params.get("follow", "actors") == "actors" and focus and focus in bpy.data.objects
    subject = _subject_from_object(focus, frames) if following else _subject_from_path(ctx, params, frames)
    subject = smooth(subject, passes=1, strength=0.6)
    bounds = (ctx.results.get("actors") or {}).get("bounds") or []
    size = group_size(bounds, subject)
    cams, looks = place(shot, subject, len(frames), size)
    waves = float((ctx.results.get("ocean") or {}).get("wave_height_m", 0.5))
    ground = Ground(extra_margin=0.0)
    clearance = CLEARANCE.get(shot, 1.2)
    lifted = []
    for x, y, z in cams:
        floor = ground.height(x, y)
        floor += waves + 1.0 if y < 0 else clearance          # over the sea: above the highest wave
        lifted.append((x, y, max(z, floor)))
    cams = smooth(lifted, passes=1, strength=0.5)
    cams = [(x, y, max(z, ground.height(x, y) + (waves + 1.0 if y < 0 else clearance))) for x, y, z in cams]
    data = bpy.data.cameras.new("Camera")
    data.lens = float(params.get("lens_mm") or LENS[shot])
    data.sensor_width = 36.0
    data.clip_start, data.clip_end = 0.15, 30000.0
    camera = bpy.data.objects.new("Camera", data)
    target = bpy.data.objects.new("Camera Target", None)
    for obj in (camera, target):
        bpy.context.scene.collection.objects.link(obj)
    bpy.context.scene.camera = camera
    camera.rotation_mode = "QUATERNION"
    quats, previous = [], None
    for cam, look in zip(cams, looks):
        quat = _look_rotation(cam, look)
        if previous is not None and previous.dot(quat) < 0:
            quat.negate()                                              # continuous keys: no flip between frames
        quats.append(quat)
        previous = quat
    for axis in range(3):
        nodes.animate(camera, "location", axis, frames, [c[axis] for c in cams], interpolation="LINEAR")
        nodes.animate(target, "location", axis, frames, [p[axis] for p in subject], interpolation="LINEAR")
    for axis in range(4):
        nodes.animate(camera, "rotation_quaternion", axis, frames, [q[axis] for q in quats], interpolation="LINEAR")
    dof = ctx.quality != "preview" and shot in ("tracking", "low", "orbit")
    data.dof.use_dof = dof
    if dof:
        data.dof.focus_object = target
        data.dof.aperture_fstop = FSTOP[shot]
    ctx.progress(f"camera: {shot}, {data.lens:.0f} mm, subject {'actors' if following else 'path'}")
    return {"objects": [camera.name, target.name], "shot": shot, "lens_mm": data.lens,
            "subject": "actors" if following else "path"}
