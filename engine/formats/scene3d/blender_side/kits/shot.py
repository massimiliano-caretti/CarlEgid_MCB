"""
Shot: the composer's camera (a composed scene with objects; the beach without objects keeps the camera kit).

It frames params["frame"] (what the layout says must be seen: the goldfish's bowl and the table top under it, a car,
the whole scene for a wide shot) with shot_math.plan_shot, follows params["subject"] (an object that travels) from the
objects kit's tracks, or the actors' focus when people are the subject, stays inside a room's walls and above the
ground outdoors, and sets the depth of field on what it looks at (framing.py: how close, a slow orbit, the subject
kept in frame on every frame, the aperture).

params: {"shot", "move", "subject": id | "", "frame": [x0, y0, z0, x1, y1, z1], "outdoor", "kind", "walls",
         "ceiling", "lens_mm", "size_m", "speed_mps", "actors": bool, "view": 1 | -1, "focus": box,
         "over_rim": {"centre", "rim", "radius", "depth"} (a small subject in an opaque container: seen from above),
         "elevation_deg": the camera's angle above the subject when the composer sets it (a landscape: near eye level,
         the horizon and the mountains in the picture),
         "hero": a landscape's follow shot (shot_follow.py: the hero's share of the frame over the shot, the eye
         height, the long lens, how far the camera may stand)}
result: {"objects": ["Camera", "Camera Target"], "shot", "move", "lens_mm", "subject"}
"""

from __future__ import annotations

KIT = "shot"
ORDER = 70


def build(ctx, params: dict) -> dict:
    import bpy

    from .. import nodes
    from .camera import Ground, _look_rotation, _subject_from_object
    from .framing import SHARP, aperture
    from .shot_math import blockers

    frames = list(range(ctx.frame_start, ctx.frame_end + 1))
    shot = str(params.get("shot") or "tracking")
    move = str(params.get("move") or "push_in")
    frame_box = list(params.get("frame") or [-1, -1, 0, 1, 1, 1.5])
    subject = None
    following = ""
    tracks = (ctx.results.get("objects") or {}).get("tracks") or {}
    if params.get("subject") and params["subject"] in tracks:
        subject = list(tracks[params["subject"]])
        following = params["subject"]
    elif params.get("actors") and (ctx.results.get("actors") or {}).get("focus") in bpy.data.objects:
        subject = _subject_from_object(ctx.results["actors"]["focus"], frames)
        following = "actors"
        bounds = (ctx.results.get("actors") or {}).get("bounds") or []
        if len(bounds) == 6 and not params.get("subject"):
            width = max(3.0, min(12.0, abs(bounds[4] - bounds[1]) + 2.0))
            p = subject[len(subject) // 2]
            frame_box = [p[0] - width / 2, p[1] - width / 2, 0.0, p[0] + width / 2, p[1] + width / 2, 2.0]
    floor = None
    if params.get("outdoor"):
        ground = Ground(extra_margin=0.0)
        floor = ground.height if ground.trees else None
    cams, looks, lens, lenses, focus, frame_box, move = plan_camera(params, len(frames), ctx.fps, subject,
                                                                    frame_box, floor)
    hidden = _hide_blockers(ctx, cams, looks, frame_box, following, blockers)
    data = bpy.data.cameras.new("Camera")
    data.lens = lens
    data.sensor_width = 36.0
    near = min(((c[0] - t[0]) ** 2 + (c[1] - t[1]) ** 2 + (c[2] - t[2]) ** 2) ** 0.5 for c, t in zip(cams, looks))
    data.clip_start = max(0.005, min(0.15, near * 0.05))
    data.clip_end = 30000.0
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
            quat.negate()
        quats.append(quat)
        previous = quat
    for axis in range(3):
        nodes.animate(camera, "location", axis, frames, [c[axis] for c in cams], interpolation="LINEAR")
        nodes.animate(target, "location", axis, frames, [p[axis] for p in looks], interpolation="LINEAR")
    for axis in range(4):
        nodes.animate(camera, "rotation_quaternion", axis, frames, [q[axis] for q in quats], interpolation="LINEAR")
    # depth of field on every shot but the preview: focused on what is framed, its middle half fully sharp and the
    # rest falling off gently, so the subject reads sharp and the room or the land behind it goes soft
    # (framing.aperture, framing.SHARP)
    sharp = params.get("focus") if subject is None and params.get("focus") else frame_box
    depth = max(sharp[3] - sharp[0], sharp[4] - sharp[1])
    data.dof.use_dof = ctx.quality != "preview"
    if lenses:                    # the follow shot's lens changes (a wide opening, then the long lens) and so does
        nodes.animate(data, "lens", 0, frames, lenses, interpolation="LINEAR")       # its focus: on the hero
        hero = params["hero"]
        depth = SHARP * 2.0 * max(float(hero.get("length", 1.0)), float(hero.get("height", 1.0)))
        if data.dof.use_dof:
            nodes.animate(data, "dof.focus_distance", 0, frames, focus, interpolation="LINEAR")
            i = len(focus) // 2
            data.dof.aperture_fstop = aperture(focus[i], depth, lenses[i])
            data.dof.aperture_blades = 7
    elif data.dof.use_dof:
        data.dof.focus_object = target
        data.dof.aperture_fstop = aperture(near_mid(cams, looks), SHARP * depth, lens)
        data.dof.aperture_blades = 7
    ctx.progress(f"shot: {shot}, {move}, {lens:.0f} mm, subject {following or 'the frame'}"
                 + (f", {len(hidden)} in the way hidden" if hidden else ""))
    return {"objects": [camera.name, target.name], "shot": shot, "move": move, "lens_mm": lens,
            "subject": following or "frame", "hidden": hidden}


def plan_camera(params: dict, frames: int, fps: float, subject: list | None, frame_box: list, floor=None):
    """
    The shot's camera on every frame, pure (no bpy; the engine's tests run it on planned scenes): (cams, looks, lens,
    lenses or None, focus distances or None, the box framed, the move). subject: the followed thing's centre on every
    frame (None: the frame box); floor(x, y): the ground's height (None: no ground).
    """
    from .shot_math import plan_shot

    shot = str(params.get("shot") or "tracking")
    move = str(params.get("move") or "push_in")
    if subject is not None and move not in ("follow", "static"):
        move = "follow"
    if subject is not None:
        width = max(frame_box[3] - frame_box[0], frame_box[4] - frame_box[1], frame_box[5] - frame_box[2])
        mid = subject[len(subject) // 2]
        frame_box = [mid[0] - width / 2, mid[1] - width / 2, mid[2] - width / 2, mid[0] + width / 2,
                     mid[1] + width / 2, mid[2] + width / 2]
    if subject is not None and params.get("hero") and len(subject) == frames:     # a landscape's follow shot
        from .shot_follow import plan_follow

        cams, looks, lenses, focus = plan_follow(subject, params["hero"], fps, int(params.get("view") or 1))
        if floor is not None:
            cams = [(x, y, max(z, floor(x, y) + 0.4)) for x, y, z in cams]
        return cams, looks, min(lenses), lenses, focus, frame_box, move
    cams, looks, lens = plan_shot(frame_box, frames, shot, move, float(params.get("lens_mm") or 40.0),
                                  subject=subject, walls=params.get("walls"),
                                  ceiling=float(params.get("ceiling") or 0), floor=floor,
                                  view=int(params.get("view") or 1), seconds=frames / fps,
                                  focus=params.get("focus") if subject is None else None,
                                  rim=params.get("over_rim") if subject is None else None,
                                  elevation_deg=params.get("elevation_deg"))
    return cams, looks, lens, None, None, frame_box, move


def near_mid(cams, looks) -> float:
    """The camera's distance to what it looks at, in the middle of the shot."""
    i = len(cams) // 2
    return sum((a - b) ** 2 for a, b in zip(cams[i], looks[i])) ** 0.5


def _hide_blockers(ctx, cams, looks, frame_box, following, blockers) -> list[str]:
    """Still objects between the camera and its subject leave the render (never the subject or what it frames)."""
    import bpy

    found = ctx.results.get("objects") or {}
    still = set(found.get("still") or [])
    boxes = {k: v for k, v in (found.get("boxes") or {}).items() if k in still}
    hidden = blockers(cams, looks, boxes, keep={following}, frame_box=frame_box)
    for name in hidden:
        root = bpy.data.objects.get(name)
        if root is None:
            continue
        for obj in [root] + list(root.children_recursive):
            obj.hide_render = True
            obj.hide_viewport = True
    return hidden
