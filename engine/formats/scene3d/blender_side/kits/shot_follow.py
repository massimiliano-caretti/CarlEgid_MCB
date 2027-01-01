"""
A landscape's follow shot (pure Python, no bpy; the shot kit uses it, the engine's tests check it): the camera keeps
pace beside the hero at eye height, the hero taking a planned share of the picture's height on every frame, the
place behind it in the rest of the picture.

    shares(subject, fps, plan) -> [share]                 the hero's share of the frame's height, frame by frame
    plan_follow(subject, plan, fps, view) -> (cams, looks, lenses, focus)
    hero_share(cam, look, lens, centre, height) -> share  what the picture gives the hero (the tests' measure)

plan (the composer's, compose_shot.LANDSCAPE): {"height", "length" (the hero's, metres), "open", "follow", "rest"
(shares), "open_s", "ease_s" (seconds), "eye_m" (the camera's height over the ground; "rest_eye_m" once the hero
has stopped), "lens_mm" (the long lens of the follow), "max_m" (how far from the hero the camera may stand: the land keeps that side open), "frame_y" (where the
hero's middle sits, -1 bottom to 1 top; "rest_frame_y" once it has stopped), "lead" (room ahead of it, in frame widths)}.

  - It opens wider (the `open` share for open_s seconds: the place first), then eases in over ease_s to the follow
    share; when the hero stops for good it eases out to the `rest` share (the place it reached), the camera rising to rest_eye_m (a slow crane: the water opens up behind it).
  - A long lens from further away (the mountains loom behind, the hero stands out); when the share wants the camera
    further than max_m the lens widens instead (a slow zoom, never through the trees).
  - The camera stands beside the hero and a little ahead, on the viewer's side, at eye_m over the ground under the
    hero, looking a little above it so the hero sits low in the frame with room ahead of it.
"""

from __future__ import annotations

import math

from .shot_math import ASPECT, SENSOR, headings, smooth

AHEAD = 0.35                         # the camera stands this share of its side distance ahead of the hero
STILL = 0.12                         # metres a second: slower than this the hero stands
LENS_RANGE = (16.0, 135.0)


def tan_v(lens: float) -> float:
    return SENSOR / 2 / lens / ASPECT


def lens_for(tangent: float) -> float:
    return SENSOR / 2 / ASPECT / max(1e-6, tangent)


def _ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def stops_at(subject: list, fps: float) -> int | None:
    """The frame from which the hero stands still to the end, None when it moves to the end."""
    n = len(subject)
    last = None
    for i in range(n - 1, 0, -1):
        if math.dist(subject[i][:2], subject[i - 1][:2]) * fps > STILL:
            last = i
            break
    if last is None:
        return 0
    return last + 1 if last + 1 < n - 1 else None


def resting(subject: list, fps: float, plan: dict) -> list[float]:
    """0 while the hero travels, easing to 1 once it has stopped for good (after the opening)."""
    open_f, ease_f = float(plan["open_s"]) * fps, max(1.0, float(plan["ease_s"]) * fps)
    stop = stops_at(subject, fps)
    if stop is None or stop <= open_f:
        return [0.0] * len(subject)
    return [_ease((i - stop) / ease_f) for i in range(len(subject))]


def shares(subject: list, fps: float, plan: dict) -> list[float]:
    """The hero's share of the frame's height on every frame (module docstring)."""
    open_f, ease_f = float(plan["open_s"]) * fps, max(1.0, float(plan["ease_s"]) * fps)
    rest = resting(subject, fps, plan)
    return [plan["open"] + (plan["follow"] - plan["open"]) * _ease((i - open_f) / ease_f)
            + (plan["rest"] - plan["follow"]) * r for i, r in enumerate(rest)]


def plan_follow(subject: list, plan: dict, fps: float, view: int = 1):
    """(cams, looks, lenses, focus distances) of the follow shot (module docstring)."""
    height = max(0.05, float(plan["height"]))
    lens0 = float(plan.get("lens_mm", 55.0))
    far = float(plan.get("max_m", 22.0))
    eye0 = float(plan.get("eye_m", 1.5))
    lead = float(plan.get("lead", 0.12))
    subject = smooth(subject, 10)
    heads = headings(subject)
    rest = resting(subject, fps, plan)
    cams, looks, lenses = [], [], []
    for i, share in enumerate(shares(subject, fps, plan)):
        # once it has stopped the camera rises a little (a slow crane: the water and the far shore open up)
        eye = eye0 + (float(plan.get("rest_eye_m", eye0)) - eye0) * rest[i]
        frame_y = float(plan.get("frame_y", -0.22)) + (float(plan.get("rest_frame_y", plan.get("frame_y", -0.22)))
                                                       - float(plan.get("frame_y", -0.22))) * rest[i]
        distance = height / (2 * share * tan_v(lens0))
        lens = lens0
        if distance > far:                                # no further than the open side: a wider lens instead
            distance = far
            lens = lens_for(height / (2 * share * distance))
        lens = max(LENS_RANGE[0], min(LENS_RANGE[1], lens))
        hx, hy = heads[i]
        side = (hy, -hx)
        if side[1] * view > 0:                            # on the viewer's side
            side = (-side[0], -side[1])
        flat = distance / math.hypot(1.0, AHEAD)
        p = subject[i]
        ground = p[2] - height / 2
        cam = (p[0] + side[0] * flat + hx * flat * AHEAD, p[1] + side[1] * flat + hy * flat * AHEAD, ground + eye)
        tv = tan_v(lens)
        th = tv * ASPECT
        # look above the hero (it sits low in the frame) and ahead of it (room to run into)
        look = (p[0] + hx * lead * 2 * th * distance, p[1] + hy * lead * 2 * th * distance,
                p[2] - frame_y * tv * distance)
        cams.append(cam)
        looks.append(look)
        lenses.append(lens)
    cams = smooth(cams, 4)
    lenses = [v[0] for v in smooth([(v,) for v in lenses], 4)]
    focus = [math.dist(c, s) for c, s in zip(cams, subject)]
    return cams, looks, [round(v, 3) for v in lenses], focus


def hero_share(cam, look, lens: float, centre, height: float) -> float:
    """The share of the frame's height the hero takes (its height seen at its distance along the view)."""
    from .framing import basis

    forward, _right, _up = basis(cam, look)
    depth = sum((c - k) * f for c, k, f in zip(centre, cam, forward))
    if depth <= 1e-6:
        return 0.0
    return height / (2 * depth * tan_v(lens))
