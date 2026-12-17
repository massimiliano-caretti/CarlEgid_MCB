"""
A director's framing for the composer's camera (pure Python, no bpy; shot_math.plan_shot and the shot kit use it):
how much of the picture the subject fills, how far a slow orbit goes, that the subject stays in the frame on every
frame, and an aperture that keeps the subject sharp while what is behind it goes soft.

    project(cam, look, lens, point) -> (x, y, depth)       x, y in -1..1 at the frame's edges (16:9, 36 mm sensor)
    extent(cam, look, lens, box) -> float                  the box's farthest corner from the centre, in frame units
    fit_distance(box, direction, lens, fill) -> metres     the distance at which the box fills `fill` of the frame
    keep_in_frame(cams, looks, lens, box, limit) -> cams   each camera moved back along its view until the box fits
    orbit_span(seconds) -> degrees                         a slow arc: about 7 degrees a second, 14-60 degrees
    aperture(distance, depth, lens) -> f-stop              the depth of field about `depth` metres deep at `distance`
    rim_elevation(distance, radius, depth, above) -> deg   how high the camera stands to see into an opaque bowl
    subject_view(cam, look, lens, corners, blockers) -> (share, hidden)
                                                           how much of the picture the subject takes, how much of it
                                                           nearer things cover (the goldfish and its bowl's weed)

FILL is the share of the frame (its height, or its width when that binds) the framed box takes for each shot: a
wide shot leaves room round the subject, a tracking shot comes close. SUBJECT_FILL is the same for a small subject's
own box (the composer's "focus": the goldfish's bowl), framed alone.
"""

from __future__ import annotations

import math

SENSOR = 36.0                 # mm, the camera's sensor width (shot kit: sensor_width)
ASPECT = 16 / 9
SHARP = 0.5                   # the part of the subject's depth kept fully sharp; the rest of it falls off gently
COC = 0.03                    # mm, the circle of confusion of a 36 mm sensor
FILL = {"tracking": 0.80, "wide": 0.72, "low": 0.78, "orbit": 0.76, "aerial": 0.72}
# a small subject's own box (the goldfish's bowl): the camera comes close, what holds it may leave the frame
SUBJECT_FILL = {"tracking": 0.78, "wide": 0.66, "low": 0.76, "orbit": 0.74, "aerial": 0.62}
ORBIT_RATE = 7.0              # degrees a second
ORBIT_RANGE = (14.0, 60.0)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(_dot(v, v)) or 1e-9
    return (v[0] / n, v[1] / n, v[2] / n)


def basis(cam, look):
    """(forward, right, up) of a camera at cam looking at look, the horizon level."""
    forward = _unit(_sub(look, cam))
    right = _cross(forward, (0.0, 0.0, 1.0))
    if _dot(right, right) < 1e-12:                       # looking straight down or up
        right = (1.0, 0.0, 0.0)
    right = _unit(right)
    return forward, right, _cross(right, forward)


def half_tangents(lens: float) -> tuple[float, float]:
    """tan of half the horizontal and the vertical field of view."""
    half_w = SENSOR / 2 / lens
    return half_w, half_w / ASPECT


def project(cam, look, lens: float, point) -> tuple[float, float, float]:
    forward, right, up = basis(cam, look)
    v = _sub(point, cam)
    depth = _dot(v, forward)
    tan_w, tan_h = half_tangents(lens)
    if depth <= 1e-6:
        return math.inf, math.inf, depth
    return _dot(v, right) / depth / tan_w, _dot(v, up) / depth / tan_h, depth


def corners(box):
    x0, y0, z0, x1, y1, z1 = box
    return [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]


def extent(cam, look, lens: float, box) -> float:
    """How far the box reaches from the frame's centre: 1.0 touches the frame's edge, more is cut off."""
    worst = 0.0
    for point in corners(box):
        x, y, _depth = project(cam, look, lens, point)
        worst = max(worst, abs(x), abs(y))
    return worst


def centre(box):
    return ((box[0] + box[3]) / 2, (box[1] + box[4]) / 2, (box[2] + box[5]) / 2)


def fit_distance(box, direction, lens: float, fill: float) -> float:
    """The distance from the box's centre, along `direction` (from the subject towards the camera), at which the
    box fills `fill` of the frame (bisection on the exact projection of its corners)."""
    middle = centre(box)
    d = _unit(direction)
    near, far = 0.01, 10.0
    size = max(box[3] - box[0], box[4] - box[1], box[5] - box[2])
    far = max(far, 50.0 * size)
    for _ in range(60):
        mid = (near + far) / 2
        cam = (middle[0] + d[0] * mid, middle[1] + d[1] * mid, middle[2] + d[2] * mid)
        if extent(cam, middle, lens, box) > fill:
            near = mid
        else:
            far = mid
    return far


def keep_in_frame(cams: list, looks: list, lens: float, box, limit: float = 0.94) -> list:
    """Every camera whose view cuts the box (beyond `limit` of the frame) moved back along its line of sight until
    the whole box is in view; the others stay where they are."""
    out = []
    for cam, look in zip(cams, looks):
        if extent(cam, look, lens, box) <= limit:
            out.append(tuple(cam))
            continue
        back = _sub(cam, look)
        step, moved = 1.0, tuple(cam)
        for _ in range(40):
            step *= 1.08
            moved = tuple(look[k] + back[k] * step for k in range(3))
            if extent(moved, look, lens, box) <= limit:
                break
        out.append(moved)
    return out


def orbit_span(seconds: float) -> float:
    """The arc (degrees) of a slow orbit over the shot: gentle for a short clip, never a spin."""
    low, high = ORBIT_RANGE
    return max(low, min(high, ORBIT_RATE * max(0.0, seconds)))


def aperture(distance: float, depth: float, lens: float, low: float = 2.0, high: float = 16.0) -> float:
    """
    The f-stop whose depth of field is about `depth` metres at `distance` metres with a `lens` mm lens (thin lens,
    far from the hyperfocal distance: total depth = 2 N c d^2 / f^2), kept between low and high. A small subject
    seen close gets a narrow field (the room behind it goes soft); a landscape gets the widest aperture's field,
    which at tens of metres is already everything.
    """
    f = lens / 1000.0
    c = COC / 1000.0
    d = max(distance, 2 * f)
    n = depth * f * f / (2 * c * d * d)
    return round(max(low, min(high, n)), 2)

RIM_MARGIN = 4.0              # degrees above the elevation that just grazes the rim
RIM_HIGHEST = 70.0


def over_rim(cam, rim_centre, radius: float, depth: float) -> bool:
    """Whether a camera sees, over the near rim of an opening of this radius (rim_centre: its middle, at the rim's
    height), the point `depth` below the rim on the opening's axis."""
    dx, dy = cam[0] - rim_centre[0], cam[1] - rim_centre[1]
    flat = math.hypot(dx, dy)
    if flat <= radius:                                      # right above the opening
        return True
    height = cam[2] - rim_centre[2]
    return height * radius >= depth * (flat - radius)       # the sight line passes the near rim above it


def rim_elevation(distance: float, radius: float, depth: float, above: float = 0.0,
                  margin: float = RIM_MARGIN) -> float:
    """
    The camera's elevation (degrees, about the point it circles at `distance`, the rim `above` that point) at which a
    small subject `depth` below the rim of an opaque container (a goldfish in a ceramic bowl) is seen over the near
    rim, plus a margin; at most RIM_HIGHEST. A low camera sees only the bowl's side: the subject was invisible on
    every frame.
    """
    if depth <= 0 or radius <= 0:
        return 0.0
    low, high = 0.0, RIM_HIGHEST
    for _ in range(50):
        mid = (low + high) / 2
        e = math.radians(mid)
        cam = (distance * math.cos(e), 0.0, distance * math.sin(e) - above)
        if over_rim(cam, (0.0, 0.0, 0.0), radius, depth):
            high = mid
        else:
            low = mid
    return min(RIM_HIGHEST, high + margin)


# ---- what the picture shows of the subject ------------------------------------------------------------------------

FRAME = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]


def box_corners(centre, size, yaw: float = 0.0) -> list:
    """The 8 corners of a box of this size about its centre, turned by yaw (radians) about Z (a fish's heading)."""
    c, s = math.cos(yaw), math.sin(yaw)
    out = []
    for x in (-size[0] / 2, size[0] / 2):
        for y in (-size[1] / 2, size[1] / 2):
            for z in (-size[2] / 2, size[2] / 2):
                out.append((centre[0] + c * x - s * y, centre[1] + s * x + c * y, centre[2] + z))
    return out


def hull(points: list) -> list:
    """The convex hull (counter-clockwise) of 2D points (monotone chain)."""
    points = sorted(set(points))
    if len(points) < 3:
        return points

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in points:
        while len(lower) >= 2 and turn(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper) >= 2 and turn(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def area(polygon: list) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1]))) / 2


def clip(polygon: list, window: list) -> list:
    """The part of a polygon inside a convex counter-clockwise window (Sutherland-Hodgman)."""
    out = list(polygon)
    for a, b in zip(window, window[1:] + window[:1]):
        if not out:
            break
        given, out = out, []

        def inside(p):
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0

        def cross(p, q):
            dx, dy = q[0] - p[0], q[1] - p[1]
            ex, ey = b[0] - a[0], b[1] - a[1]
            den = dx * ey - dy * ex
            t = ((a[0] - p[0]) * ey - (a[1] - p[1]) * ex) / den if abs(den) > 1e-12 else 0.0
            return (p[0] + t * dx, p[1] + t * dy)

        for p, q in zip(given, given[1:] + given[:1]):
            if inside(q):
                if not inside(p):
                    out.append(cross(p, q))
                out.append(q)
            elif inside(p):
                out.append(cross(p, q))
    return out


def _outline(cam, look, lens: float, points: list) -> tuple[list, float]:
    """The projected outline of points (in frame units) and their mean depth; ([], depth) when behind the camera."""
    projected = [project(cam, look, lens, p) for p in points]
    depth = sum(p[2] for p in projected) / len(projected)
    if any(p[2] <= 1e-6 for p in projected):
        return [], depth
    return hull([(p[0], p[1]) for p in projected]), depth


def subject_view(cam, look, lens: float, corners: list, blockers: list) -> tuple[float, float]:
    """
    (share, hidden): the share of the picture the subject's box (its corners) takes inside the frame, and the share
    of that the blockers (lists of corners) cover where they stand nearer the camera than the subject's middle (a
    weed in front of the fish; one behind it hides nothing). The blockers are taken as solid: an upper bound.
    """
    outline, depth = _outline(cam, look, lens, corners)
    seen = clip(outline, FRAME) if outline else []
    whole = area(seen)
    if whole <= 0:
        return 0.0, 1.0
    covered = 0.0
    for blocker in blockers:
        shape, near = _outline(cam, look, lens, blocker)
        if shape and near < depth:
            covered += area(clip(seen, shape))
    return whole / area(FRAME), min(1.0, covered / whole)
