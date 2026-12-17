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
