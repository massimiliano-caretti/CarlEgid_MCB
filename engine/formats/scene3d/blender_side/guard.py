"""
The subject is seen (runs inside Blender, after every kit and before the first frame; main.py calls check()).

The plan's "guard" (engine/formats/scene3d/subject_guard.py) says what the video is about and the shot's rules:
    {"watch": [object ids] | ["actors"], "inside": id (the hero within a watched container), "label": "horse",
     "min_share": 0.2, "horizon": 0.78 (0: no horizon rule), "light": true}

1. Framing, on every frame of the real camera (whatever kit keyed it): the subject's box (the evaluated meshes, so a
   posed or deformed model counts as it is drawn) projected into the frame (kits/visibility.py). A frame that breaks
   a rule gets its camera corrected (turned, a longer lens, closer, or wider; outdoors the horizon kept in the
   frame); the corrections are smoothed over time and keyed back on the camera, then every frame is measured again.
2. Hidden: rays from the camera through the subject's box on a sample of frames reach it, or pass through glass and
   water first; a ray that meets something else first does not count.
3. Light: two or three small check renders (about 320 pixels wide) on frames where the subject is seen; its own
   pixels (where the rays met it) must be readable: the exposure is corrected (visibility.exposure_step) and checked
   again; still too dark, the job fails.
A subject out of the frame, too small or hidden on too many frames, or too dark after the corrections fails the
job with the reason (NotSeen): a video where the subject is not seen is never delivered.

check(plan, ctx, emit) -> report: {"subject", "frames", "share", "in_frame", "seen", "corrected", "exposure",
    "luma", "objects": {id: {"in_frame", "seen", "share"}}, "seconds"}
"""

from __future__ import annotations

import math
import os
import time

RAY_GRID = 5                     # rays per side through the subject's box on a checked frame
CHECKS = 24                      # frames checked for hiding things
LIGHT_FRAMES = 3                 # small renders for the light
CHECK_WIDTH = 320                # pixels: the check renders' width
OBJECT_FRAMES = 5                # frames each object of the scene is looked for (the answer's facts)


class NotSeen(RuntimeError):
    """The subject could not be kept in view (out of the frame, too small, hidden or too dark)."""


def _vis():
    import importlib

    return importlib.import_module(f"{__package__}.kits.visibility")


def _meshes(names) -> list:
    import bpy

    out, seen = [], set()
    for name in names:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        for item in [obj] + list(obj.children_recursive):
            if item.type == "MESH" and not item.hide_render and item.name not in seen:
                seen.add(item.name)
                out.append(item)
    return out


def subject_objects(guard: dict, ctx) -> list:
    """The watched meshes: the objects kit's roots by id, or the people of the actors kit."""
    watch = list(guard.get("watch") or [])
    if watch == ["actors"]:
        return _meshes((ctx.results.get("actors") or {}).get("objects") or [])
    return _meshes(watch)


def _box(meshes, depsgraph):
    from mathutils import Vector

    lo, hi = [1e18] * 3, [-1e18] * 3
    for obj in meshes:
        ev = obj.evaluated_get(depsgraph)
        matrix = ev.matrix_world
        for corner in ev.bound_box:
            p = matrix @ Vector(corner)
            for i in range(3):
                lo[i], hi[i] = min(lo[i], p[i]), max(hi[i], p[i])
    return None if lo[0] > hi[0] else (*lo, *hi)


def _camera_at(camera):
    from mathutils import Vector

    matrix = camera.matrix_world
    forward = (matrix.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    return tuple(matrix.translation), tuple(forward), float(camera.data.lens)


def _aspect(scene) -> float:
    r = scene.render
    return (r.resolution_x * r.pixel_aspect_x) / max(1, r.resolution_y * r.pixel_aspect_y)


def _measure(scene, camera, meshes, frames):
    """(cams, boxes) on every frame: the camera (position, forward, lens) and the subject's box."""
    import bpy

    cams, boxes = [], []
    for frame in frames:
        scene.frame_set(frame)
        cams.append(_camera_at(camera))
        boxes.append(_box(meshes, bpy.context.evaluated_depsgraph_get()) if meshes else None)
    return cams, boxes


def _ground():
    try:
        from .kits.camera import Ground

        ground = Ground(extra_margin=0.0)
        return ground.height if ground.trees else None
    except Exception:                                     # no tagged ground (a room, space): no floor rule
        return None


def _clear_curves(id_block, paths) -> None:
    data = id_block.animation_data
    if data is None or data.action is None:
        return
    for layer in data.action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(data.action_slot) if data.action_slot else None
            if bag is None:
                continue
            for curve in [c for c in bag.fcurves if c.data_path in paths]:
                bag.fcurves.remove(curve)


def _rekey(camera, frames, cams, looks, lenses, focus) -> None:
    """The corrected camera keyed on every frame (location, rotation, lens; the focus when it is keyed)."""
    from mathutils import Vector

    from . import nodes

    for constraint in list(camera.constraints):          # the keys below are the whole camera
        camera.constraints.remove(constraint)
    _clear_curves(camera, ("location", "rotation_quaternion", "rotation_euler"))
    camera.rotation_mode = "QUATERNION"
    quats, previous = [], None
    for cam, look in zip(cams, looks):
        quat = (Vector(look) - Vector(cam)).to_track_quat("-Z", "Y")
        if previous is not None and previous.dot(quat) < 0:
            quat.negate()
        quats.append(quat)
        previous = quat
    for axis in range(3):
        nodes.animate(camera, "location", axis, frames, [c[axis] for c in cams], interpolation="LINEAR")
    for axis in range(4):
        nodes.animate(camera, "rotation_quaternion", axis, frames, [q[axis] for q in quats], interpolation="LINEAR")
    _clear_curves(camera.data, ("lens", "dof.focus_distance"))
    nodes.animate(camera.data, "lens", 0, frames, lenses, interpolation="LINEAR")
    if camera.data.dof.use_dof and camera.data.dof.focus_object is None:
        nodes.animate(camera.data, "dof.focus_distance", 0, frames, focus, interpolation="LINEAR")


def _frame(scene, camera, meshes, guard: dict, ctx, emit) -> tuple[list, list, list]:
    """Rule 1 (module docstring): the camera corrected where it must be; (cams, boxes, changes) after it."""
    vis = _vis()
    frames = list(range(ctx.frame_start, ctx.frame_end + 1))
    aspect = _aspect(scene)
    cams, boxes = _measure(scene, camera, meshes, frames)
    min_share = float(guard.get("min_share") or 0.0) if meshes else 0.0
    horizon, sky = float(guard.get("horizon") or 0.0), float(guard.get("sky") or 0.0)
    floor = _ground() if horizon or meshes else None
    done = vis.correct(cams, boxes, min_share, horizon, sky, floor, aspect,
                       skylines_of=lambda fixed: _skylines(scene, fixed, aspect))
    if done is None:
        return cams, boxes, []
    new_cams, looks, lenses, focus, changes = done
    _rekey(camera, frames, new_cams, looks, lenses, focus)
    cams, boxes = _measure(scene, camera, meshes, frames)
    said = ", ".join(f"{name} on {count} frames" for name, count in sorted(changes.items()))
    emit("note", text=f"guard: camera corrected ({said})"[:300])
    return cams, boxes, sorted(changes)


def _escapes(scene, depsgraph, origin, heading: float, elevation: float) -> bool:
    from mathutils import Vector

    d = Vector((math.cos(elevation) * math.cos(heading), math.cos(elevation) * math.sin(heading), math.sin(elevation)))
    return not scene.ray_cast(depsgraph, Vector(origin), d, distance=1e5)[0]


def _skyline(scene, depsgraph, cam, forward, lens, aspect) -> float:
    """The skyline's angle above the horizon (radians) seen from the camera across the middle of its view: the
    median of three headings, each the lowest angle whose ray meets nothing (a bisection)."""
    vis = _vis()
    heading = math.atan2(forward[1], forward[0])
    half = math.atan(vis.tangents(lens, aspect)[0]) * 0.6
    found = []
    for turn in (-half, 0.0, half):
        low, high = math.radians(-15.0), math.radians(75.0)
        if _escapes(scene, depsgraph, cam, heading + turn, low):
            found.append(low)
            continue
        if not _escapes(scene, depsgraph, cam, heading + turn, high):
            found.append(high)
            continue
        for _ in range(10):
            mid = (low + high) / 2
            low, high = (low, mid) if _escapes(scene, depsgraph, cam, heading + turn, mid) else (mid, high)
        found.append(high)
    return sorted(found)[1]


def _skylines(scene, cams, aspect) -> list[float]:
    """The skyline on every frame, measured on a sample and interpolated (the land does not move)."""
    import bpy

    depsgraph = bpy.context.evaluated_depsgraph_get()
    picks = _sample(len(cams), CHECKS)
    measured = {i: _skyline(scene, depsgraph, *cams[i], aspect) for i in picks}
    out = []
    for i in range(len(cams)):
        before = max((p for p in picks if p <= i), default=picks[0])
        after = min((p for p in picks if p >= i), default=picks[-1])
        t = 0.0 if after == before else (i - before) / (after - before)
        out.append(measured[before] + (measured[after] - measured[before]) * t)
    return out


def _clear_material(obj) -> bool:
    """Light passes through it (glass, water): a ray that meets it goes on."""
    for slot in obj.material_slots:
        material = slot.material
        if material is None:
            continue
        name = material.name.lower()
        if name.startswith(("glass", "water")) or "glass" in name or "water" in name:
            return True
        tree = material.node_tree
        for node in (tree.nodes if tree else ()):
            if node.type == "BSDF_PRINCIPLED":
                weight = node.inputs.get("Transmission Weight")
                if weight is not None and not weight.is_linked and weight.default_value >= 0.5:
                    return True
    return False


def _rays(scene, camera, frame, box, targets: set, aspect: float, clear: dict) -> list[tuple[float, float]]:
    """The frame positions (x, y in 0..1) where rays from the camera through the box's projection meet the subject."""
    import bpy
    from mathutils import Vector

    vis = _vis()
    scene.frame_set(frame)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    cam, forward, lens = _camera_at(camera)
    view = vis.box_view(cam, forward, lens, vis.corners(box), aspect)
    f, r, u = vis.basis(forward)
    tw, th = vis.tangents(lens, aspect)
    x0, x1 = max(0.0, view.x0), min(1.0, view.x1)
    y0, y1 = max(0.0, view.y0), min(1.0, view.y1)
    if x1 <= x0 or y1 <= y0:
        return []
    hits = []
    for i in range(RAY_GRID):
        for j in range(RAY_GRID):
            x = x0 + (x1 - x0) * (i + 0.5) / RAY_GRID
            y = y0 + (y1 - y0) * (j + 0.5) / RAY_GRID
            d = Vector(f) + Vector(r) * ((x - 0.5) * 2 * tw) + Vector(u) * ((y - 0.5) * 2 * th)
            d.normalize()
            origin = Vector(cam)
            for _ in range(5):
                ok, location, _normal, _index, obj, _matrix = scene.ray_cast(depsgraph, origin, d, distance=1e5)
                if not ok or obj is None:
                    break
                name = obj.original.name if hasattr(obj, "original") else obj.name
                if name in targets:
                    hits.append((x, y))
                    break
                if name not in clear:
                    source = bpy.data.objects.get(name)
                    clear[name] = bool(source is not None and _clear_material(source))
                if not clear[name]:
                    break
                origin = location + d * 1e-3
    return hits


def _sample(n: int, count: int) -> list[int]:
    if n <= count:
        return list(range(n))
    return sorted({round(i * (n - 1) / (count - 1)) for i in range(count)})


def _hidden(scene, camera, meshes, boxes, frames, aspect, clear) -> tuple[list[bool], dict]:
    """Rule 2 on a sample of frames: seen or not on each, and where the rays met it. boxes: the subject's box on
    every frame, None to measure it here."""
    import bpy

    targets = {m.name for m in meshes}
    seen, hits = [], {}
    for i in _sample(len(frames), CHECKS):
        if boxes is None:
            scene.frame_set(frames[i])
            box = _box(meshes, bpy.context.evaluated_depsgraph_get())
        else:
            box = boxes[i]
        if box is None:
            continue
        found = _rays(scene, camera, frames[i], box, targets, aspect, clear)
        seen.append(bool(found))
        if found:
            hits[frames[i]] = found
    return seen, hits


def _objects(scene, camera, ctx, frames, aspect, clear) -> dict:
    """Every object of the objects kit (and the people): how much of the shot it is in the frame and seen."""
    import bpy

    vis = _vis()
    ids = list(((ctx.results.get("objects") or {}).get("tracks") or {}).keys())
    groups = {i: _meshes([i]) for i in ids}
    if (ctx.results.get("actors") or {}).get("objects"):
        groups["people"] = _meshes(ctx.results["actors"]["objects"])
    out = {}
    picks = _sample(len(frames), OBJECT_FRAMES)
    for name, meshes in groups.items():
        if not meshes:
            out[name] = {"in_frame": 0.0, "seen": 0.0, "share": 0.0}
            continue
        inside = seen = 0
        shares = []
        for i in picks:
            scene.frame_set(frames[i])
            box = _box(meshes, bpy.context.evaluated_depsgraph_get())
            cam, forward, lens = _camera_at(camera)
            view = vis.box_view(cam, forward, lens, vis.corners(box), aspect)
            shares.append(view.share)
            if view.inside >= 0.5:
                inside += 1
                if _rays(scene, camera, frames[i], box, {m.name for m in meshes}, aspect, clear):
                    seen += 1
        out[name] = {"in_frame": round(inside / len(picks), 2), "seen": round(seen / len(picks), 2),
                     "share": round(sorted(shares)[len(shares) // 2], 3)}
    return out


def _luma(path: str, points) -> tuple[float, float]:
    """(the subject's display brightness at its points, the frame's median) of a rendered check image."""
    import bpy
    import numpy as np

    image = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = image.size
        pixels = np.empty(w * h * image.channels, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        rgb = pixels.reshape(h, w, image.channels)[:, :, :3]
        luma = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        frame = float(np.median(luma))
        values = []
        for x, y in points:
            cx, cy = min(w - 1, int(x * w)), min(h - 1, int(y * h))       # rows from the bottom, as y
            values.append(float(luma[max(0, cy - 1):cy + 2, max(0, cx - 1):cx + 2].mean()))
        return (float(np.median(values)) if values else frame), frame
    finally:
        bpy.data.images.remove(image)


def _render_check(scene, ctx, frame: int) -> str:
    import bpy

    folder = os.path.join(ctx.job_dir, "guard")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"check_{frame:04d}.png")
    scene.frame_set(frame)
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return path


def _light(scene, ctx, hits: dict, frames: list, emit) -> tuple[float, float, float]:
    """Rule 3: (exposure change in stops, the subject's brightness after it, the frame's)."""
    vis = _vis()
    render = scene.render
    saved = (render.resolution_percentage, render.use_motion_blur, render.filepath, render.image_settings.file_format,
             scene.cycles.samples if render.engine == "CYCLES" else scene.eevee.taa_render_samples)
    render.resolution_percentage = max(5, min(saved[0], round(100 * CHECK_WIDTH / max(1, render.resolution_x))))
    render.use_motion_blur = False
    render.image_settings.file_format = "PNG"
    if render.engine == "CYCLES":
        scene.cycles.samples = min(saved[4], 8)
    else:
        scene.eevee.taa_render_samples = min(saved[4], 8)
    picks = sorted(hits) if hits else [frames[i] for i in _sample(len(frames), LIGHT_FRAMES)]
    picks = [picks[i] for i in _sample(len(picks), LIGHT_FRAMES)]
    used = 0.0
    try:
        measured = {f: _luma(_render_check(scene, ctx, f), hits.get(f, ())) for f in picks}
        darkest = min(measured, key=lambda f: measured[f][0])
        subject, frame = measured[darkest]
        for _ in range(2):
            step = vis.exposure_step(subject, used)
            if not step:
                break
            scene.view_settings.exposure += step
            used += step
            subject, frame = _luma(_render_check(scene, ctx, darkest), hits.get(darkest, ()))
    finally:
        render.resolution_percentage, render.use_motion_blur, render.filepath = saved[0], saved[1], saved[2]
        render.image_settings.file_format = saved[3]
        if render.engine == "CYCLES":
            scene.cycles.samples = saved[4]
        else:
            scene.eevee.taa_render_samples = saved[4]
    if used:
        emit("note", text=f"guard: exposure {used:+.2f} stops (the subject's brightness now {subject:.2f})")
    return used, subject, frame


def check(plan: dict, ctx, emit) -> dict:
    """The guard (module docstring); raises NotSeen when the subject cannot be seen."""
    import bpy

    began = time.perf_counter()
    guard = dict(plan.get("guard") or {})
    scene = bpy.context.scene
    camera = scene.camera
    if not guard or camera is None:
        return {}
    vis = _vis()
    frames = list(range(ctx.frame_start, ctx.frame_end + 1))
    aspect = _aspect(scene)
    meshes = subject_objects(guard, ctx)
    if guard.get("watch") and not meshes:
        raise NotSeen(f"the subject ({guard.get('label') or ', '.join(guard['watch'])}) was not built in the scene")
    cams, boxes, corrected = _frame(scene, camera, meshes, guard, ctx, emit)
    clear: dict = {}
    report = {"subject": guard.get("label") or "", "frames": len(frames), "corrected": corrected}
    hits: dict = {}
    if meshes:
        views = [vis.box_view(c[0], c[1], c[2], vis.corners(b), aspect) for c, b in zip(cams, boxes) if b]
        seen, hits = _hidden(scene, camera, meshes, boxes, frames, aspect, clear)
        why = vis.verdict(views, float(guard.get("min_share") or 0.0), seen)
        inner = _meshes([guard["inside"]]) if guard.get("inside") else []
        if inner and not why:                              # the hero inside its container is seen through it
            seen_inner, inner_hits = _hidden(scene, camera, inner, None, frames, aspect, clear)
            hits = inner_hits or hits                      # its own pixels for the light
            report["inside_seen"] = round(sum(seen_inner) / max(1, len(seen_inner)), 3)
            why = vis.verdict([], 0.0, seen_inner)
            if why:
                why = f"{why} (inside its container)"
        shares = sorted(v.share for v in views)
        report.update(share={"median": round(shares[len(shares) // 2], 3), "min": round(shares[0], 3)},
                      in_frame=round(sum(1 for v in views if v.inside >= vis.IN_FRAME) / max(1, len(views)), 3),
                      seen=round(sum(seen) / max(1, len(seen)), 3))
        if why:
            raise NotSeen(f"{guard.get('label') or 'the subject'}: {why} (after the camera's corrections)")
    if guard.get("light", True) and not plan.get("build_only"):
        used, subject, frame = _light(scene, ctx, hits, frames, emit)
        report.update(exposure=round(used, 2), luma={"subject": round(subject, 3), "frame": round(frame, 3)})
        if meshes and hits and subject < vis.LUMA_FLOOR:
            raise NotSeen(f"{guard.get('label') or 'the subject'} is too dark to see even {used:+.1f} stops brighter "
                          f"(brightness {subject:.2f})")
    report["objects"] = _objects(scene, camera, ctx, frames, aspect, clear)
    scene.frame_set(ctx.frame_start)
    report["seconds"] = round(time.perf_counter() - began, 2)
    return report
