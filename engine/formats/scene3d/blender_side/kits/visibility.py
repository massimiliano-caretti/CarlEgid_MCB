"""
Is the subject seen, large enough, and is the horizon where a landscape needs it? Pure Python (no bpy): the guard
(blender_side/guard.py) measures every frame of the real camera in Blender and applies what this module decides;
the engine's tests check the same functions without Blender.

A camera here is (position, forward unit vector, lens in mm), its horizon level (the shot kits never roll), the
sensor 36 mm wide fitted to the frame's width (the kits' own camera data).

    project(cam, forward, lens, point, aspect) -> (x, y, depth)       x, y in the frame (0..1, y up)
    box_view(cam, forward, lens, corners, aspect) -> View              the subject's box seen on one frame
    horizon_y(forward, lens, aspect) -> y                              where a level horizon crosses the frame
    wanted(shares, min_share) -> [share]                               what every frame's share must reach
    fix(cam, forward, lens, corners, want, horizon_max, floor_z, aspect) -> (cam, forward, lens, changes)
    sky_fix(cam, forward, lens, points, skyline, sky_share, ...) -> (cam, forward, lens, changes)
    correct(cams, boxes, min_share, horizon, sky, floor_z, aspect, skylines_of) -> the whole shot, or None
    verdict(views, min_share, seen) -> "" | why                        a subject that is not seen fails the job
    exposure_step(luma, used) -> stops                                 the subject's own pixels readable

The rules (docs/SCENE3D.md, "The subject is seen"):
  - the subject's box (the hero, its container when it is inside one, or the group of people) is in the frame on every
    frame; its share of the frame's height reaches the shot's minimum over the shot (the median) and at least FLOOR
    of it on every frame (an establishing opening may be wider than the rest); never more than TOO_BIG;
  - a camera that breaks a rule turns to the subject, then narrows its lens (LENS_RANGE), then comes closer on the
    line to the subject (never under the ground); a subject bigger than the frame widens the lens or steps back;
  - outdoors with a horizon, a level horizon stays at or under horizon_max of the frame's height (the sky and what
    stands against it in the picture): the camera tilts up while the subject stays in the frame, else it comes down
    towards the subject's height.
Live 2026-12-17: a wide follow shot of a horse in a forest stood 88 m away, 33 m up, looking down; the horse was 3.5 %
of the frame's height for 20 s and the mountains were only seen in the lake.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SENSOR = 36.0
ASPECT = 16 / 9
LENS_RANGE = (14.0, 135.0)
MARGIN = 0.03                   # of the frame: the subject's box keeps inside this border
LOW_EDGE = 0.08                 # a camera tilted up for the sky keeps the subject's feet this far over the bottom
SAFE = (0.12, 0.88)             # the subject's middle stays inside this part of the frame (x and y)
FLOOR = 0.5                     # every frame keeps at least this share of the minimum
TOO_BIG = 0.92                  # a subject taller than this share of the frame is cut: wider or further
IN_FRAME = 0.9                  # a frame where less of the subject's box is inside counts as "out of frame"
CLEAR = 0.4                     # metres: a camera that comes down stays this far over the ground
FAIL_OUT = 0.1                  # a job fails when the subject is out of the frame on more than this share of frames
FAIL_HIDDEN = 0.25              # ... or hidden (no ray from the camera reaches it) on more than this share of checks
SMOOTH = 8                      # frames: the corrections are smoothed over this radius (no jump between two frames)


@dataclass
class View:
    x0: float
    y0: float
    x1: float
    y1: float
    share: float                # the part of the frame's height the box takes (inside the frame)
    inside: float               # the part of the box's projected area inside the frame
    behind: bool                # some of it is behind the camera

    @property
    def centre(self) -> tuple[float, float]:
        return (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _unit(v):
    n = math.sqrt(_dot(v, v)) or 1.0
    return tuple(x / n for x in v)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def basis(forward):
    """(forward, right, up) of a level camera looking along forward."""
    forward = _unit(forward)
    right = _cross(forward, (0.0, 0.0, 1.0))
    if _dot(right, right) < 1e-12:
        right = (1.0, 0.0, 0.0)
    right = _unit(right)
    return forward, right, _cross(right, forward)


def tangents(lens: float, aspect: float = ASPECT) -> tuple[float, float]:
    """tan of half the horizontal and the vertical field of view."""
    half_w = SENSOR / 2 / max(1e-6, lens)
    return half_w, half_w / aspect


def project(cam, forward, lens: float, point, aspect: float = ASPECT) -> tuple[float, float, float]:
    f, r, u = basis(forward)
    d = _sub(point, cam)
    depth = _dot(d, f)
    tw, th = tangents(lens, aspect)
    if depth <= 1e-6:
        return 0.5, 0.5, depth
    return 0.5 + _dot(d, r) / depth / (2 * tw), 0.5 + _dot(d, u) / depth / (2 * th), depth


def corners(box) -> list[tuple[float, float, float]]:
    x0, y0, z0, x1, y1, z1 = box
    return [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]


def box_view(cam, forward, lens: float, points, aspect: float = ASPECT) -> View:
    seen = [project(cam, forward, lens, p, aspect) for p in points]
    behind = any(d <= 1e-6 for _x, _y, d in seen)
    front = [(x, y) for x, y, d in seen if d > 1e-6]
    if not front:
        return View(0.5, 0.5, 0.5, 0.5, 0.0, 0.0, True)
    xs, ys = [x for x, _y in front], [y for _x, y in front]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    cx0, cx1, cy0, cy1 = max(0.0, x0), min(1.0, x1), max(0.0, y0), min(1.0, y1)
    area = max(1e-9, (x1 - x0) * (y1 - y0))
    inside = max(0.0, cx1 - cx0) * max(0.0, cy1 - cy0) / area
    return View(x0, y0, x1, y1, max(0.0, cy1 - cy0), 0.0 if behind else min(1.0, inside), behind)


def horizon_y(forward, lens: float, aspect: float = ASPECT) -> float:
    """Where a level horizon crosses the frame (0 bottom, 1 top; above 1: out of the top, the sky not seen)."""
    f = _unit(forward)
    down = -math.asin(max(-1.0, min(1.0, f[2])))          # the camera's pitch below the horizon (radians)
    return 0.5 + math.tan(down) / (2 * tangents(lens, aspect)[1])


def wanted(shares: list[float], min_share: float) -> list[float]:
    """The share every frame must reach: the shot's own where it is large enough; all of it scaled up when its
    median is under the minimum (the shot's rhythm kept: an opening stays wider than the rest); never under
    FLOOR x the minimum on any frame; never over TOO_BIG."""
    if not shares or min_share <= 0:
        return list(shares)
    ordered = sorted(shares)
    median = ordered[len(ordered) // 2]
    gain = min_share / median if 0 < median < min_share else (1.0 if median > 0 else 0.0)
    out = []
    for share in shares:
        want = share * gain if gain else min_share
        out.append(min(TOO_BIG * 0.9, max(want, FLOOR * min_share, share if share <= TOO_BIG else 0.0)))
    return out


def _aim(cam, target):
    return _unit(_sub(target, cam))


def _centre(points):
    return tuple(sum(p[i] for p in points) / len(points) for i in range(3))


def fix(cam, forward, lens: float, points, want: float, horizon_max: float = 0.0, floor_z=None,
        aspect: float = ASPECT, need: float | None = None):
    """
    One frame's camera that keeps the rules (module docstring): (cam, forward, lens, changes), changes a set of
    "aimed", "zoomed", "closer", "wider", "further", "tilted", "lowered" (empty: the frame was fine as it was).
    floor_z(x, y) -> the ground's height under the camera (None: no ground); need: the least share the horizon's
    correction may leave (the shot's minimum; want when not given).
    """
    changes: set[str] = set()
    centre = _centre(points)
    view = box_view(cam, forward, lens, points, aspect)
    cx, cy = view.centre
    if view.inside < 0.98 or not (SAFE[0] <= cx <= SAFE[1] and SAFE[0] <= cy <= SAFE[1]):
        forward = _aim(cam, centre)
        changes.add("aimed")
        view = box_view(cam, forward, lens, points, aspect)
    if want > 0 and view.share < want * 0.98:
        aimed = _aim(cam, centre)                          # a longer lens on its middle: never cropped by the zoom
        if _dot(aimed, _unit(forward)) < 0.99996:
            forward = aimed
            changes.add("aimed")
            view = box_view(cam, forward, lens, points, aspect)
        new = max(LENS_RANGE[0], min(LENS_RANGE[1], lens * want / max(view.share, 1e-4)))
        if new > lens:
            lens = new
            changes.add("zoomed")
            view = box_view(cam, forward, lens, points, aspect)
        if view.share < want * 0.98:                       # the longest lens is not enough: come closer
            k = max(0.02, view.share / want)
            moved = tuple(c + (p - c) * k for c, p in zip(centre, cam))
            if floor_z is not None:
                ground = floor_z(moved[0], moved[1])
                if ground > -1e8:
                    moved = (moved[0], moved[1], max(moved[2], ground + CLEAR))
            cam = moved
            forward = _aim(cam, centre)
            changes.add("closer")
            view = box_view(cam, forward, lens, points, aspect)
    if view.inside < 0.98 and view.share <= TOO_BIG:      # cut at an edge: turned to its middle first
        forward = _aim(cam, centre)
        changes.add("aimed")
        view = box_view(cam, forward, lens, points, aspect)
    if view.share > TOO_BIG or view.inside < 0.98:
        new = max(LENS_RANGE[0], lens * min(1.0, 0.8 / max(view.share, 1e-4), view.inside))
        if new < lens:
            lens = new
            changes.add("wider")
            view = box_view(cam, forward, lens, points, aspect)
        if view.share > TOO_BIG or view.inside < 0.98:     # the widest lens is not enough: step back
            k = max(1.0, view.share / 0.8, 1.0 / max(0.2, view.inside))
            cam = tuple(c + (p - c) * k for c, p in zip(centre, cam))
            forward = _aim(cam, centre)
            changes.add("further")
    if horizon_max > 0 and horizon_y(forward, lens, aspect) > horizon_max:
        cam, forward, lens, done = _horizon(cam, forward, lens, points, horizon_max, floor_z, aspect,
                                            want if need is None else need)
        changes |= done
    return cam, forward, lens, changes


def _pitched(forward, pitch: float):
    """forward turned to `pitch` radians above the horizon, its heading kept."""
    heading = math.atan2(forward[1], forward[0])
    return (math.cos(pitch) * math.cos(heading), math.cos(pitch) * math.sin(heading), math.sin(pitch))


def raise_horizon(forward, lens: float, horizon_max: float, aspect: float = ASPECT):
    """A camera with nothing to keep in view (scenery) tilted up until the horizon is at horizon_max."""
    if horizon_y(forward, lens, aspect) <= horizon_max:
        return forward
    return _pitched(forward, -math.atan((horizon_max - 0.5) * 2 * tangents(lens, aspect)[1]))


def _fits(view: View) -> bool:
    return view.inside >= 0.98 and view.y0 >= LOW_EDGE and view.y1 <= 1.0 - MARGIN


def _limit(lens: float, horizon_max: float, aspect: float) -> float:
    """The most a camera with this lens may look down (radians) for the horizon to stay at horizon_max."""
    return math.atan((horizon_max - 0.5) * 2 * tangents(lens, aspect)[1])


def _horizon(cam, forward, lens, points, horizon_max, floor_z, aspect, want: float = 0.0):
    """
    The horizon at horizon_max, the subject kept whole: tilt up when the subject stays in the frame; else come down
    (the highest camera, nearest the shot asked, from which the tilted view holds the subject), with a longer lens
    when the lower view shows it smaller than `want`, stepping back too for a subject too tall for it. The subject
    wins: when nothing holds it, the camera stays as it was. (cam, forward, lens, changes)
    """
    centre = _centre(points)
    tilted = _pitched(forward, -_limit(lens, horizon_max, aspect))
    if _fits(box_view(cam, tilted, lens, points, aspect)):
        return cam, tilted, lens, {"tilted"}

    def view_from(here, focal):
        aimed = _aim(here, centre)
        limit = _limit(focal, horizon_max, aspect)
        if aimed[2] < -math.sin(limit):
            aimed = _pitched(aimed, -limit)
        return aimed, box_view(here, aimed, focal, points, aspect)

    for back in (1.0, 1.25, 1.6, 2.0, 2.6):                 # lower first; a subject too tall for it: step back too
        x, y = centre[0] + (cam[0] - centre[0]) * back, centre[1] + (cam[1] - centre[1]) * back
        lowest = min(min(p[2] for p in points), CLEAR)      # looking up at a thing in the air is fine
        if floor_z is not None:
            ground = floor_z(x, y)
            if ground > -1e8:
                lowest = ground + CLEAR
        top = cam[2] if back == 1.0 else max(cam[2], lowest)
        for k in range(1 if back == 1.0 else 0, 13):        # from the camera's height down to the lowest
            here = (x, y, top - (top - lowest) * k / 12)
            focal = lens
            aimed, view = view_from(here, focal)
            if view.share < 0.9 * want and view.share > 0:  # seen lower, it looks smaller: a longer lens
                focal = min(LENS_RANGE[1], lens * want / view.share)
                aimed, view = view_from(here, focal)
            if _fits(view) and horizon_y(aimed, focal, aspect) <= horizon_max + 1e-6 and view.share >= 0.9 * want:
                return here, aimed, focal, {"lowered"} | ({"further"} if back > 1.0 else set()) | \
                    ({"zoomed"} if focal > lens else set())
    return cam, forward, lens, set()


def top_elevation(forward, lens: float, aspect: float = ASPECT) -> float:
    """The angle above the horizon (radians) of the middle of the frame's top edge."""
    f, _r, u = basis(forward)
    th = tangents(lens, aspect)[1]
    top = _unit(tuple(a + b * th for a, b in zip(f, u)))
    return math.asin(max(-1.0, min(1.0, top[2])))


def _highest_pitch(cam, forward, lens, points, aspect, low: float, high: float) -> float:
    """The highest pitch in [low, high] (radians) that keeps the subject's box inside the frame above LOW_EDGE."""
    def fits(pitch):
        view = box_view(cam, _pitched(forward, pitch), lens, points, aspect)
        return view.inside >= 0.98 and view.y0 >= LOW_EDGE
    if fits(high):
        return high
    if not fits(low):
        return low
    for _ in range(14):
        mid = (low + high) / 2
        low, high = (mid, high) if fits(mid) else (low, mid)
    return low


def sky_fix(cam, forward, lens: float, points, skyline: float, sky_share: float, floor_share: float = 0.0,
            floor_z=None, aspect: float = ASPECT):
    """
    Outdoors the sky is seen over what stands on the land (mountains, a far wood): the frame's top must reach
    `sky_share` of its height above the skyline (radians above the horizon, measured in Blender along the view).
    The camera tilts up while the subject stays in the frame; if that is not enough it comes down towards the
    subject's middle (the far skyline sinks, the subject keeps its size), and only then the lens widens, never making
    the subject smaller than floor_share. (cam, forward, lens, changes); best effort, never a failure (a street's
    houses may leave no sky).
    """
    if top_elevation(forward, lens, aspect) >= skyline + sky_share * 2 * math.atan(tangents(lens, aspect)[1]):
        return cam, forward, lens, set()
    pitch = math.asin(max(-1.0, min(1.0, _unit(forward)[2])))
    lowest = cam[2]
    if points:
        lowest = _centre(points)[2]
        if floor_z is not None:
            ground = floor_z(cam[0], cam[1])
            lowest = max(lowest, ground + CLEAR) if ground > -1e8 else lowest
    heights = [cam[2] - (cam[2] - lowest) * k / 4 for k in range(5)] if lowest < cam[2] else [cam[2]]
    best = (cam, forward, lens, set())
    for k in range(12):
        new = lens * (0.92 ** k)
        if new < LENS_RANGE[0] or (k and points and box_view(cam, forward, new, points, aspect).share < floor_share):
            break
        th = tangents(new, aspect)[1]
        target = skyline + sky_share * 2 * math.atan(th)
        need = target - math.atan(th)                       # the pitch that puts the top edge at the target
        for z in heights:
            here = (cam[0], cam[1], z)
            if points:
                start = pitch if z == cam[2] else math.asin(_aim(here, _centre(points))[2])
                got = _highest_pitch(here, forward, new, points, aspect, min(start, need), max(start, need))
            else:
                got = max(pitch, need)
            turned = _pitched(forward, got)
            best = (here, turned, new, {"sky"} | ({"wider"} if k else set()) | ({"lowered"} if z < cam[2] else set()))
            if top_elevation(turned, new, aspect) >= target - 1e-4:
                return best
    return best


def correct(cams: list, boxes: list, min_share: float, horizon: float = 0.0, sky: float = 0.0, floor_z=None,
            aspect: float = ASPECT, skylines_of=None):
    """
    The whole shot's camera kept to the rules: cams [(position, forward, lens)] and the subject's box on every frame
    (None: nothing to keep in view on it). Each frame is fixed (fix, raise_horizon), then, with skylines_of(fixed
    cams) -> the skyline on every frame (measured in Blender), given the sky (sky_fix); the result is smoothed over
    SMOOTH frames. None when no frame needed a change, else (positions, look-at points, lenses, focus distances,
    {change: frames}).
    """
    from .shot_math import smooth

    views = [box_view(c[0], c[1], c[2], corners(b), aspect) if b else None for c, b in zip(cams, boxes)]
    shares = [v.share if v is not None else 0.0 for v in views]
    wants = wanted(shares, min_share) if min_share > 0 else [0.0] * len(cams)
    fixed, changes = [], {}
    for (cam, forward, lens), box, want in zip(cams, boxes, wants):
        if box is None:
            new = (cam, forward, lens, set())
            if horizon and horizon_y(forward, lens, aspect) > horizon:         # scenery only: the horizon rule
                new = (cam, raise_horizon(forward, lens, horizon, aspect), lens, {"tilted"})
        else:
            new = fix(cam, forward, lens, corners(box), want, horizon, floor_z, aspect, min(want, min_share))
        fixed.append(new)
    if sky > 0 and skylines_of is not None:
        lines = skylines_of([f[:3] for f in fixed])
        for i, (box, line) in enumerate(zip(boxes, lines)):
            cam, forward, lens, done = fixed[i]
            cam, forward, lens, more = sky_fix(cam, forward, lens, corners(box) if box else None, line, sky,
                                               FLOOR * min_share, floor_z, aspect)
            fixed[i] = (cam, forward, lens, done | more)
    for _cam, _forward, _lens, done in fixed:
        for name in done:
            changes[name] = changes.get(name, 0) + 1
    if not changes:
        return None
    centres = [tuple((b[i] + b[i + 3]) / 2 for i in range(3)) if b else None for b in boxes]
    distances = [math.dist(f[0], c) if c else 10.0 for f, c in zip(fixed, centres)]
    positions = smooth([f[0] for f in fixed], SMOOTH)
    looks = smooth([tuple(p + d * k for p, k in zip(f[0], f[1])) for f, d in zip(fixed, distances)], SMOOTH)
    lenses = [v[0] for v in smooth([(f[2],) for f in fixed], SMOOTH)]
    for i, box in enumerate(boxes):                         # smoothing must not lose a fast subject: fixed again
        if box is None:
            continue
        points = corners(box)
        forward = _unit(_sub(looks[i], positions[i]))
        view = box_view(positions[i], forward, lenses[i], points, aspect)
        if view.inside < 0.98 or view.share < 0.9 * wants[i] or \
                (horizon and horizon_y(forward, lenses[i], aspect) > horizon + 0.01):
            cam, forward, lens, _done = fix(positions[i], forward, lenses[i], points, wants[i], horizon, floor_z,
                                            aspect, min(wants[i], min_share))
            positions[i], lenses[i] = cam, lens
            looks[i] = tuple(p + distances[i] * k for p, k in zip(cam, forward))
    focus = [math.dist(c, centre) if centre else math.dist(c, look) for c, centre, look in zip(positions, centres, looks)]
    return positions, looks, lenses, focus, changes


def verdict(views: list[View], min_share: float, seen: list[bool] | None = None) -> str:
    """Why the subject is not seen well enough to deliver the video ("" when it is)."""
    if views:
        out = sum(1 for v in views if v.inside < IN_FRAME) / len(views)
        if out > FAIL_OUT:
            return f"the subject is out of the frame on {out:.0%} of the frames"
        small = sum(1 for v in views if v.share < FLOOR * min_share * 0.7) / len(views)
        if min_share > 0 and small > FAIL_OUT:
            return f"the subject is too small to see on {small:.0%} of the frames"
    if seen:
        hidden = sum(1 for s in seen if not s) / len(seen)
        if hidden > FAIL_HIDDEN:
            return f"the subject is hidden behind other things on {hidden:.0%} of the checked frames"
    return ""


# ---- light: the subject's own pixels on a small check render -------------------------------------------------------

LUMA_MIN = 0.16                 # display brightness (0..1) under which the subject is too dark to read
LUMA_TARGET = 0.26              # where the exposure brings it (a dark coat stays darker than a white one)
LUMA_MAX = 0.9                  # above this it is burnt out
LUMA_FLOOR = 0.07               # still under this after the corrections: the job fails, never a black shape
MAX_STOPS = 3.0                 # the guard never moves the exposure more than this, in all
DISPLAY_GAMMA = 2.2             # display brightness to light: a stop of light moves the display less than double


def exposure_step(luma: float, used: float = 0.0) -> float:
    """The exposure change (stops) that brings the subject's display brightness to LUMA_TARGET when it is under
    LUMA_MIN or over LUMA_MAX (0.0 otherwise), within MAX_STOPS in all."""
    if LUMA_MIN <= luma <= LUMA_MAX:
        return 0.0
    stops = DISPLAY_GAMMA * math.log2(LUMA_TARGET / max(luma, 0.005))
    room = MAX_STOPS - abs(used)
    return round(max(-room, min(room, stops)), 3) if room > 0 else 0.0
