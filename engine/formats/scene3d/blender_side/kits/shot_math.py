"""
The composer's camera as numbers (pure Python, no bpy): where the camera stands and what it looks at on every frame,
for any size of subject, from a goldfish bowl to a car on a road.

    plan_shot(frame_box, frames, shot, move, lens_mm, subject=None, walls=None, ceiling=0, floor=None, rim=None,
              elevation_deg=None) -> (cameras, targets, lens_mm)

The frame box (x0, y0, z0, x1, y1, z1) is what must stay in view; its bounding sphere and the lens give the distance.
`view` -1 puts the camera on the +Y side looking towards -Y (the beach: inland, facing the sea). Shots set the angle (tracking: a little above and to the side; wide: higher and further; low: from below; aerial: from
high up; orbit: going round). How close: framing.FILL (the framed box's share of the picture), checked on every
frame (framing.keep_in_frame). Moves: static, push_in (a slow dolly in), orbit (a slow arc, framing.orbit_span), pan (the camera
turns across the scene), follow (beside a moving subject, keeping pace). In a room the camera stays inside the walls
and under the ceiling; when that brings it closer, the lens widens so the subject still fits. A subject inside an
opaque container (`rim`: {"radius", "depth"}, a goldfish in a ceramic bowl) raises the camera until it sees over the
near rim (framing.rim_elevation).
"""

from __future__ import annotations

import math

from . import framing

SENSOR = 36.0
ASPECT = 16 / 9
SHOTS = {  # azimuth (deg, -90 = from -Y), elevation (deg), margin
    "tracking": (-102.0, 14.0, 1.15), "wide": (-100.0, 22.0, 1.35), "low": (-98.0, -6.0, 1.2),
    "aerial": (-110.0, 58.0, 1.3), "orbit": (-125.0, 18.0, 1.2),
}


def fov_v(lens: float) -> float:
    half_h = math.atan(SENSOR / 2 / lens)
    return 2 * math.atan(math.tan(half_h) / ASPECT)


def lens_for_fov_v(fov: float) -> float:
    half_h = math.atan(math.tan(fov / 2) * ASPECT)
    return SENSOR / 2 / math.tan(half_h)


def sphere_of(box) -> tuple[tuple, float]:
    x0, y0, z0, x1, y1, z1 = box
    centre = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
    radius = 0.5 * math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2 + (z1 - z0) ** 2)
    return centre, max(0.03, radius)


def fit_distance(box, elevation: float, lens: float, margin: float) -> float:
    """How far the camera stands so the box fills the frame: its projected height and width against the lens,
    tighter than the bounding sphere (a flat box seen from the side needs far less room than its sphere)."""
    x0, y0, z0, x1, y1, z1 = box
    e = math.radians(abs(elevation))
    wide, deep, tall = (x1 - x0) / 2, (y1 - y0) / 2, (z1 - z0) / 2
    half_v = tall * math.cos(e) + max(wide, deep) * math.sin(e)
    half_h = max(wide, deep)
    tan_v = math.tan(fov_v(lens) / 2)
    distance = max(half_v / tan_v, half_h / (tan_v * ASPECT)) * margin + max(wide, deep) * 0.5
    return max(0.12, distance)


def _offset(azimuth: float, elevation: float, distance: float) -> tuple:
    a, e = math.radians(azimuth), math.radians(elevation)
    return (math.cos(e) * math.cos(a) * distance, math.cos(e) * math.sin(a) * distance, math.sin(e) * distance)


def _ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def smooth(points: list, radius: int = 6) -> list:
    """A centred moving average whose window shrinks at the ends: steady motion is kept exactly (no lag, no
    overshoot at the first or last frame), only the jitter goes."""
    n = len(points)
    out = []
    for i in range(n):
        r = min(radius, i, n - 1 - i)
        window = points[i - r:i + r + 1]
        out.append(tuple(sum(p[k] for p in window) / len(window) for k in range(len(points[i]))))
    return out


def _heading(subject: list, i: int) -> tuple | None:
    a, b = subject[max(0, i - 6)], subject[min(len(subject) - 1, i + 6)]
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n > 1e-6 else None


def headings(subject: list) -> list[tuple]:
    """The subject's heading on every frame; where it stands still, the heading it last had (it stopped, it did not
    turn: the follow camera stays where it was), or the first it will have, else +X."""
    found = [_heading(subject, i) for i in range(len(subject))]
    first = next((h for h in found if h is not None), (1.0, 0.0))
    out, last = [], first
    for h in found:
        last = h if h is not None else last
        out.append(last)
    return out


def plan_shot(frame_box, frames: int, shot: str = "tracking", move: str = "push_in", lens_mm: float = 40.0,
              subject: list | None = None, walls=None, ceiling: float = 0.0, floor=None, view: int = 1,
              seconds: float = 0.0, focus=None, rim: dict | None = None, elevation_deg: float | None = None):
    azimuth, elevation, margin = SHOTS.get(shot, SHOTS["tracking"])
    if elevation_deg is not None:                         # the composer's own angle (a landscape: near eye level)
        elevation = float(elevation_deg)
    if view < 0:                                          # the camera on the +Y side, looking towards -Y
        azimuth += 180.0
    lens = float(lens_mm)
    follow = move == "follow" and subject and len(subject) == frames
    if focus and not follow:                              # a small subject: the camera comes close on it
        frame_box = list(focus)
        fill = framing.SUBJECT_FILL.get(shot, 0.7)
    else:
        fill = framing.FILL.get(shot, 0.78)
    centre, radius = sphere_of(frame_box)
    if follow:
        distance = fit_distance(frame_box, elevation, lens, margin)
    else:                                                 # the framed box fills its share of the picture (framing)
        distance = framing.fit_distance(frame_box, _offset(azimuth, elevation, 1.0), lens, fill)
        for _ in range(3 if rim else 0):                  # high enough to see into an opaque bowl (framing)
            need = framing.rim_elevation(distance * (1.12 if move == "push_in" else 1.0), rim["radius"],
                                         rim["depth"], float(rim.get("rim", centre[2])) - centre[2])
            if need <= elevation + 0.01:
                break
            elevation = need
            distance = framing.fit_distance(frame_box, _offset(azimuth, elevation, 1.0), lens, fill)
    arc = framing.orbit_span(seconds or frames / 24.0)
    cams, looks = [], []
    if follow:
        subject = smooth(subject, 10)
        heads = headings(subject)
    for i in range(frames):
        t = i / max(1, frames - 1)
        az, d = azimuth, distance
        target = centre
        if move == "push_in":                             # a slow dolly in, from a little wider to a little closer
            d = distance * (1.12 - 0.2 * _ease(t))
        elif move == "orbit":                             # a slow arc about the subject (framing.orbit_span)
            az = azimuth - arc / 2 + arc * _ease(t)
        elif move == "pan":
            span = radius * 0.6
            target = (centre[0] - span + 2 * span * _ease(t), centre[1], centre[2])
        if follow:
            hx, hy = heads[i]
            side = (hy, -hx)                              # perpendicular to the motion...
            if side[1] * view > 0:                        # ...on the viewer's side, a little ahead
                side = (-side[0], -side[1])
            p = subject[i]
            target = (p[0] + hx * radius * 0.4, p[1] + hy * radius * 0.4, p[2] + radius * 0.2)
            lift = math.sin(math.radians(elevation)) * d
            flat = math.cos(math.radians(elevation)) * d
            cam = (p[0] + side[0] * flat + hx * flat * 0.35, p[1] + side[1] * flat + hy * flat * 0.35, p[2] + lift)
        else:
            off = _offset(az, elevation, d)
            cam = (centre[0] + off[0], centre[1] + off[1], centre[2] + off[2])
        cams.append(cam)
        looks.append(target)
    cams = smooth(cams, 4)
    if not follow:                                        # the framed box stays whole on every frame
        cams = framing.keep_in_frame(cams, looks, lens, frame_box)
    framed = list(cams)
    if walls:
        x0, y0, x1, y1 = walls
        top = (ceiling or 1e9) - 0.12
        clamped = []
        for x, y, z in cams:
            clamped.append((min(x1 - 0.15, max(x0 + 0.15, x)), min(y1 - 0.15, max(y0 + 0.15, y)),
                            min(top, max(0.15, z))))
        cams = clamped
    if floor is not None:
        cams = [(x, y, max(z, floor(x, y) + 0.25)) for x, y, z in cams]
    # the lens widens when walls (or the floor) brought the camera closer than the framing wanted
    nearest = min(math.dist(c, l) for c, l in zip(cams, looks))
    wanted = min(distance * (0.92 if move == "push_in" else 1.0), distance)
    if not follow:
        wanted = min(math.dist(c, l) for c, l in zip(framed, looks))
    if nearest < wanted * 0.98:
        needed = 2 * math.atan(math.tan(fov_v(lens) / 2) * wanted / max(1e-6, nearest))
        lens = max(12.0, lens_for_fov_v(min(math.radians(150), needed)))
    return cams, looks, round(lens, 2)


def _segment_hits_box(a, b, box) -> bool:
    """Whether the segment a-b crosses the box (slab test)."""
    t0, t1 = 0.0, 1.0
    for axis in range(3):
        lo, hi = box[axis], box[axis + 3]
        d = b[axis] - a[axis]
        if abs(d) < 1e-9:
            if a[axis] < lo or a[axis] > hi:
                return False
            continue
        u0, u1 = (lo - a[axis]) / d, (hi - a[axis]) / d
        if u0 > u1:
            u0, u1 = u1, u0
        t0, t1 = max(t0, u0), min(t1, u1)
        if t0 > t1:
            return False
    return True


def blockers(cams: list, looks: list, boxes: dict, keep=(), frame_box=None, share: float = 0.05) -> list[str]:
    """The still objects standing between the camera and what it looks at (a palm in front of the dog) for more
    than `share` of the shot: the shot kit hides them. Those in `keep` and those touching the frame box stay."""
    if not cams:
        return []
    step = max(1, len(cams) // 48)
    samples = [(cams[i], looks[i]) for i in range(0, len(cams), step)]
    found = []
    for name, box in boxes.items():
        if name in keep:
            continue
        if frame_box is not None and all(box[k] <= frame_box[k + 3] and frame_box[k] <= box[k + 3] for k in range(3)):
            continue
        hits = 0
        for cam, look in samples:
            end = tuple(c + 0.85 * (t - c) for c, t in zip(cam, look))
            if _segment_hits_box(cam, end, box):
                hits += 1
        if hits > share * len(samples):
            found.append(name)
    return sorted(found)
