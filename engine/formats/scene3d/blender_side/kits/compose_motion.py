"""
Motion parameters (engine/formats/scene3d/motions.py) -> per-frame numbers (pure Python, no bpy): where the object's
centre is, which way it faces, how fast it goes, how far it has gone; and the angle of each moving part.

    track(motion, frames, fps, yaw0_deg) -> Track(positions, yaw, pitch, roll, speed, travelled, scale_z)
    part_angles(anim, track, fps) -> [radians per frame]       a tail's wag, a leg's swing, a wheel's spin
    foot_steps(track, fps, stride, phase) -> [(forward, up)]   a foot's place on a rig without a walk clip

Roaming (swim, fly) is a sum of slow sines per axis scaled to the region and pushed back inside it (a sphere, a
cylinder or a box), so a goldfish never leaves its bowl; the heading follows the velocity, smoothed, with a small
bank into the turns; a region with a "front" keeps the swimmer in the half nearer the camera (_to_front). Paths
are followed at the object's speed (a loop goes round, a line is crossed once); a sequence (run, then walk, then
stop and graze: engine sequence.py) goes along its path as far as its speed profile has taken it at each moment, and
keeps its heading while it stands.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

G = 9.81
FRONT_KEEP = 0.45            # the share of the depth (seen from the camera) a swimmer in a container still wanders
FRONT_SHIFT = 0.42           # how far forwards (of the region's half width) the middle of its wander moves


@dataclass
class Track:
    positions: list = field(default_factory=list)          # centre (x, y, z) per frame
    yaw: list | None = None                                # radians per frame, None: the object keeps its yaw
    pitch: list | None = None
    roll: list | None = None
    speed: list = field(default_factory=list)              # metres a second per frame
    travelled: list = field(default_factory=list)          # metres from the first frame
    scale_z: list | None = None                            # a candle flame's flicker
    moving: bool = False


def _inside(region: dict, p: tuple) -> tuple:
    """A point pushed back into the region (continuous, so a path stays smooth)."""
    x, y, z = p
    if region["shape"] == "box":
        lo, hi = region["min"], region["max"]
        return (min(hi[0], max(lo[0], x)), min(hi[1], max(lo[1], y)), min(hi[2], max(lo[2], z)))
    cx, cy = region["centre"][0], region["centre"][1]
    z = min(region["zmax"], max(region["zmin"], z))
    if region["shape"] == "sphere":
        cz = region["centre"][2]
        dx, dy, dz = x - cx, y - cy, z - cz
        reach = math.sqrt(max(0.0, region["radius"] ** 2 - dz * dz)) if abs(dz) < region["radius"] else 0.0
    else:
        dx, dy = x - cx, y - cy
        reach = region["radius"]
    flat = math.hypot(dx, dy)
    if flat > reach:
        k = reach / flat if flat > 1e-9 else 0.0
        x, y = cx + dx * k, cy + dy * k
    return (x, y, z)


def _half(region: dict) -> tuple[tuple, tuple]:
    """(centre, half extents) of the region, for the wander's amplitudes."""
    if region["shape"] == "box":
        lo, hi = region["min"], region["max"]
        return tuple((a + b) / 2 for a, b in zip(lo, hi)), tuple((b - a) / 2 for a, b in zip(lo, hi))
    centre = (region["centre"][0], region["centre"][1], (region["zmin"] + region["zmax"]) / 2)
    r = region["radius"] * (0.8 if region["shape"] == "sphere" else 0.9)
    return centre, (r, r, (region["zmax"] - region["zmin"]) / 2)


def _wander(motion: dict, frames: int, fps: float) -> list:
    region = motion["region"]
    centre, half = _half(region)
    phase = float(motion.get("phase", 0.0))
    speed = max(1e-4, float(motion.get("speed", 0.1)))
    reach = max(1e-4, (half[0] + half[1]) / 2)
    omega = speed / reach                                       # about one region crossing per reach/speed seconds
    weights = ((1.0, 1.0), (0.45, 2.3), (0.2, 3.7))
    out = []
    for f in range(frames):
        t = f / fps
        p = []
        for axis in range(3):
            value = 0.0
            for k, (amp, mult) in enumerate(weights):
                value += amp * math.sin(omega * mult * (0.8 + 0.17 * axis) * t + phase * (axis + 1.3) + k * 1.7)
            scale = (half[axis] / 1.65) * (0.35 if axis == 2 else 1.0)
            p.append(centre[axis] + value * scale)
        out.append(_inside(region, _to_front(region, centre, half, p)))
    return out


def _to_front(region: dict, centre: tuple, half: tuple, p: list) -> tuple:
    """
    A wandering point moved into the part of the region nearer the camera when the region says where the camera is
    ("front": the unit (x, y) towards it, engine subject.py): the depth seen from the camera squeezed to FRONT_KEEP
    and pushed FRONT_SHIFT of the half width forwards, the motion across the view untouched. A goldfish then swims
    in front of its bowl's weed, never long behind it.
    """
    front = region.get("front")
    if not front:
        return tuple(p)
    tx, ty = front
    depth = (p[0] - centre[0]) * tx + (p[1] - centre[1]) * ty
    moved = FRONT_SHIFT * half[0] + FRONT_KEEP * depth - depth
    return (p[0] + moved * tx, p[1] + moved * ty, p[2])


def _along(path: list, s: float, loop: bool) -> tuple:
    lengths = [math.dist(a, b) for a, b in zip(path, path[1:])]
    total = sum(lengths) or 1e-9
    s = s % total if loop else max(0.0, s)
    for (a, b), seg in zip(zip(path, path[1:]), lengths):
        if seg > 0 and s <= seg:
            t = s / seg
            return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))
        s -= seg
    a, b = path[-2], path[-1]
    seg = max(math.dist(a, b), 1e-9)
    return tuple(b[i] + (b[i] - a[i]) / seg * s for i in range(3))


def _path_length(path: list) -> float:
    return sum(math.dist(a, b) for a, b in zip(path, path[1:]))


def _smooth(values: list, strength: float = 0.75, passes: int = 2) -> list:
    out = [list(v) for v in values]
    for _ in range(passes):
        for order in (range(1, len(out)), range(len(out) - 2, -1, -1)):
            step = 1 if order.step > 0 else -1
            for i in order:
                prev = out[i - step]
                out[i] = [strength * a + (1 - strength) * b for a, b in zip(prev, out[i])]
    return [tuple(v) for v in out]


def _headings(positions: list, fps: float, forward: float, start_yaw: float, bank: float = 0.0, pitch: float = 0.0):
    yaw, pit, roll, speed = [], [], [], []
    last = None
    n = len(positions)
    for i in range(n):
        a, b = positions[max(0, i - 2)], positions[min(n - 1, i + 2)]
        dt = max(1, min(n - 1, i + 2) - max(0, i - 2)) / fps
        vx, vy, vz = (b[0] - a[0]) / dt, (b[1] - a[1]) / dt, (b[2] - a[2]) / dt
        flat = math.hypot(vx, vy)
        speed.append(math.sqrt(vx * vx + vy * vy + vz * vz))
        heading = math.atan2(vy, vx) - forward if flat > 1e-5 else (last if last is not None else start_yaw)
        if last is not None:
            heading = last + ((heading - last + math.pi) % (2 * math.pi) - math.pi)
        yaw.append(heading)
        last = heading
        pit.append(-max(-0.45, min(0.45, math.atan2(vz, max(1e-4, flat)))) * pitch)
    yaw = [v[0] for v in _smooth([(v,) for v in yaw], 0.7, 2)]
    for i in range(n):
        turn = (yaw[min(n - 1, i + 1)] - yaw[max(0, i - 1)]) * fps / 2
        roll.append(max(-0.6, min(0.6, -turn * bank)))
    return yaw, pit, roll, speed


def track(motion: dict, frames: int, fps: float, yaw0_deg: float = 0.0) -> Track:
    kind = motion.get("kind", "idle")
    start = tuple(motion.get("start") or (0.0, 0.0, 0.0))
    forward = math.radians(float(motion.get("forward_deg", 0.0)))
    yaw0 = math.radians(yaw0_deg)
    phase = float(motion.get("phase", 0.0))
    out = Track()
    times = [f / fps for f in range(frames)]
    if kind in ("swim", "fly") and motion.get("region"):
        positions = _smooth(_wander(motion, frames, fps), 0.5, 1)
        positions = [_inside(motion["region"], p) for p in positions]
        out.yaw, out.pitch, out.roll, out.speed = _headings(positions, fps, forward, yaw0,
                                                            bank=0.25 if kind == "fly" else 0.08, pitch=1.0)
        out.positions, out.moving = positions, True
    elif kind in ("walk", "run", "drive", "ride", "path", "drift") and motion.get("path"):
        path = [tuple(p) for p in motion["path"]]
        loop = bool(motion.get("loop"))
        speed = float(motion.get("speed", 1.0))
        offset = (phase / (2 * math.pi)) * _path_length(path) if loop else 0.0
        if not loop:                                          # crossed once, centred on the clip
            spare = max(0.0, _path_length(path) - speed * times[-1]) if times else 0.0
            offset = spare / 2
        positions = [_along(path, offset + speed * t, loop) for t in times]
        if kind == "drift":
            amp, hz = float(motion.get("amp", 0.05)), float(motion.get("hz", 0.25))
            positions = [(x, y, z + amp * math.sin(2 * math.pi * hz * t + phase)) for (x, y, z), t in
                         zip(positions, times)]
        out.positions, out.moving = positions, kind != "drift" or speed > 0.05
        out.yaw, out.pitch, out.roll, out.speed = _headings(positions, fps, forward, yaw0, bank=0.02)
        if kind == "drift":
            out.yaw = None
        out.pitch = None
    elif kind == "sequence" and motion.get("path"):
        path = [tuple(p) for p in motion["path"]]
        points = [tuple(p) for p in motion.get("profile") or [(0.0, 0.0)]]
        loop = bool(motion.get("loop"))
        offset = (phase / (2 * math.pi)) * _path_length(path) if loop else 0.0
        positions = [_along(path, offset + gone(points, t), loop) for t in times]
        out.positions, out.moving = positions, bool(times) and gone(points, times[-1]) > 0.01
        out.yaw, out.pitch, out.roll, _speed = _headings(positions, fps, forward, yaw0, bank=0.02)
        out.speed = [speed_at(points, t) for t in times]      # the profile's own speed: the clips' rates match it
        out.pitch = None
    elif kind == "orbit":
        centre = motion.get("centre") or start
        radius = float(motion.get("radius", 1.0))
        rate = float(motion.get("speed", 1.0)) / max(1e-3, radius)
        angle0 = float(motion.get("angle", 0.0))
        positions = [(centre[0] + radius * math.cos(angle0 + rate * t), centre[1] + radius * math.sin(angle0 + rate * t),
                      centre[2]) for t in times]
        out.yaw, out.pitch, out.roll, out.speed = _headings(positions, fps, forward, yaw0, bank=0.2)
        out.positions, out.moving = positions, True
    elif kind == "rotate":
        rev = float(motion.get("rev_s", 0.2))
        out.positions = [start] * frames
        out.yaw = [yaw0 + 2 * math.pi * rev * t for t in times]
    elif kind == "bob":
        amp, hz = float(motion.get("amp", 0.02)), float(motion.get("hz", 0.45))
        out.positions = [(start[0], start[1], start[2] + amp * math.sin(2 * math.pi * hz * t + phase)) for t in times]
        out.roll = [0.04 * math.sin(2 * math.pi * hz * 0.7 * t + phase * 1.3) for t in times]
    elif kind == "sway":
        deg, hz = math.radians(float(motion.get("deg", 3.0))), float(motion.get("hz", 0.4))
        out.positions = [start] * frames
        out.roll = [deg * math.sin(2 * math.pi * hz * t + phase) for t in times]
        out.pitch = [deg * 0.6 * math.sin(2 * math.pi * hz * 0.73 * t + phase * 1.7) for t in times]
    elif kind == "fall":
        height = float(motion.get("height", 1.0))
        out.positions = [(start[0], start[1], start[2] + fall_height(height, t)) for t in times]
    else:
        out.positions = [start] * frames
    if not out.speed:
        out.speed = [0.0] * frames
    travelled, total = [], 0.0
    for i, p in enumerate(out.positions):
        if i:
            total += math.dist(out.positions[i - 1], p)
        travelled.append(total)
    out.travelled = travelled
    return out


def speed_at(points: list, t: float) -> float:
    """The speed of a sequence's profile at time t (linear between its (t, speed) points)."""
    if not points:
        return 0.0
    if t <= points[0][0]:
        return float(points[0][1])
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t <= t1:
            return float(v0 + (v1 - v0) * (t - t0) / (t1 - t0)) if t1 > t0 else float(v1)
    return float(points[-1][1])


def gone(points: list, t: float) -> float:
    """The distance a sequence has travelled by time t: the exact integral of its linear speed profile (the engine's
    sequence.gone, which laid the path out at this length)."""
    total = 0.0
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t <= t0:
            break
        end = min(t, t1)
        if t1 > t0:
            total += (v0 + v0 + (v1 - v0) * (end - t0) / (t1 - t0)) / 2 * (end - t0)
    return total


def fall_height(height: float, t: float, restitution: float = 0.35) -> float:
    """Height above the resting place t seconds after being let go from `height` (two small bounces, then still)."""
    v = math.sqrt(2 * G * height)
    first = v / G
    if t < first:
        return max(0.0, height - 0.5 * G * t * t)
    t -= first
    for _ in range(3):
        v *= restitution
        hop = 2 * v / G
        if t < hop:
            return max(0.0, v * t - 0.5 * G * t * t)
        t -= hop
    return 0.0


def part_angles(anim: dict, track_: Track, fps: float) -> list:
    """The angle (radians) of an animated part on every frame of the track."""
    kind = anim.get("kind", "swing")
    frames = len(track_.positions)
    times = [f / fps for f in range(frames)]
    if kind == "spin":
        per_m = float(anim.get("per_m", 1.0))
        return [d * per_m * 2 * math.pi for d in track_.travelled]
    if kind == "turn":
        rate = math.radians(float(anim.get("deg", 6.0))) * float(anim.get("hz", 1.0))
        return [rate * t for t in times]
    if kind == "flicker":
        return [0.0] * frames
    amp = math.radians(float(anim.get("deg", 10.0)))
    hz = float(anim.get("hz", 1.0))
    phase = float(anim.get("phase", 0.0))
    stride = float(anim.get("stride", 0.0))
    busy = float(anim.get("busy", 1.0))
    when = anim.get("when", "always")
    angles, cycle = [], 0.0
    for i in range(frames):
        speed = track_.speed[i] if track_.speed else 0.0
        if when == "moving":
            level = min(1.0, speed / 0.05) if track_.moving else 0.0
            rate = speed / stride if stride and speed > 1e-3 else hz * level
            if not track_.moving:
                level, rate = 0.12, hz * 0.3                     # breathing-like idle
        else:
            level = 1.0
            rate = hz * (1.0 + (busy - 1.0) * min(1.0, speed / 0.1)) if track_.moving else hz * 0.6
        cycle += rate / fps
        angles.append(amp * level * math.sin(2 * math.pi * cycle + phase))
    return angles


def foot_steps(track_: Track, fps: float, stride: float, phase: float = 0.0, duty: float = 0.6,
               lift: float = 0.35) -> list:
    """
    (forward, up) metres of a foot from its rest place on every frame, for a rig whose feet are IK targets: back
    along the ground while it bears the body (`duty` of the cycle), then lifted and brought forward. A cycle covers
    `stride` metres of travel, so the foot moves back exactly as fast as the body goes forward and never slides; the
    step shrinks to nothing when the body stops. phase: the cycle's start (0-1; the diagonal pair is half a cycle on).
    """
    reach = max(0.0, stride) * duty / 2
    out, cycle = [], phase % 1.0
    for i in range(len(track_.positions)):
        speed = track_.speed[i] if track_.moving and track_.speed else 0.0
        if stride > 0:
            cycle += speed / stride / fps
        level = min(1.0, speed / 0.05)
        u = cycle % 1.0
        if u < duty:
            forward, up = reach * (1.0 - 2.0 * u / duty), 0.0
        else:
            s = (u - duty) / (1.0 - duty)
            forward, up = -reach + 2.0 * reach * (0.5 - 0.5 * math.cos(math.pi * s)), lift * reach * math.sin(math.pi * s)
        out.append((forward * level, up * level))
    return out


def flicker(frames: int, fps: float, phase: float = 0.0) -> list:
    """A candle flame's height factor per frame (a quick irregular flicker)."""
    return [1.0 + 0.08 * math.sin(2 * math.pi * 7.0 * f / fps + phase) + 0.05 * math.sin(2 * math.pi * 11.3 * f / fps)
            for f in range(frames)]
