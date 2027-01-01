"""
Entry point of a 3D scene job, run INSIDE Blender:

    blender --background --factory-startup --disable-autoexec --python main.py -- plan.json

The plan (engine/formats/scene3d/plan.py) names the kits and their params, the frames, the render settings and the
outputs. main.py puts its parent folder on sys.path, imports blender_side as a package, discovers the kits, runs them
in run_order with one SceneContext, renders the frames into <job>/frames/ and writes the optional GLB / .blend.

Progress: one line per event on stdout, `SCENE3D {json}` (engine/formats/scene3d/runner.py reads them):
    {"event": "start", "blender": "5.3.1", "kits": [...]}
    {"event": "note", "text": "..."}                       a kit's ctx.progress line
    {"event": "step", "kit": "beach", "index": 1, "of": 6, "seconds": 0.41}
    {"event": "built", "seconds": 2.3, "engine": "BLENDER_EEVEE", "device": "GPU"}
    {"event": "frame", "frame": 12, "done": 12, "of": 192, "seconds": 0.62}
    {"event": "export", "format": "glb", "path": "...", "seconds": 1.2}
    {"event": "dropped", "format": "blend", "reason": "..."}   the .blend not saved: its AI mark could not be set
    {"event": "done", "seconds": 121.4, "rendered": 180, "skipped": 12}
    {"event": "error", "message": "..."}                     then exit code 2

Resume: frames already on disk are never rendered again (render.use_overwrite False): a rerun of the same plan (same
plan hash, same job folder) renders only the missing frames. A frame is written to a temporary name and renamed when
complete, so a job stopped mid-write never leaves a broken frame that a resume would keep.

Extensions: --factory-startup ignores the user's preferences but still sees the user's extension repositories
(~/.config/blender/<version>/extensions); a kit that needs one declares EXTENSIONS = ("bl_ext.user_default.mpfb",)
and main.py enables it with bpy.ops.preferences.addon_enable before the kit runs (the preferences are never saved).
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback

PREFIX = "SCENE3D "


def emit(event: str, **fields) -> None:
    """One progress line, flushed at once (the engine reads it while Blender works)."""
    sys.stdout.write(PREFIX + json.dumps({"event": event, **fields}, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _plan_path(argv: list[str]) -> str:
    if "--" not in argv or argv.index("--") + 1 >= len(argv):
        raise SystemExit("usage: blender --background --python main.py -- plan.json")
    return argv[argv.index("--") + 1]


def _import_package():
    """blender_side as a package (relative imports of the kits work), from main.py's parent folder."""
    here = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(here)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    sys.dont_write_bytecode = True                       # the code folder is read-only in the sandbox
    import importlib

    # by name: the package exists only on this sys.path, inside Blender (not a third-party import of the engine)
    return importlib.import_module(f"{os.path.basename(here)}.kit_api")


def _empty_scene(plan: dict) -> None:
    """The factory scene emptied (no cube, light, camera), frame range, resolution and fps from the plan."""
    import bpy

    bpy.ops.wm.read_homefile(use_empty=True, use_factory_startup=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = int(plan["frame_start"]), int(plan["frame_end"])
    scene.render.fps = int(plan["fps"])
    scene.render.resolution_x, scene.render.resolution_y = (int(v) for v in plan["resolution"])
    scene.render.resolution_percentage = int((plan.get("render") or {}).get("scale") or 100)    # scaled up on encode
    scene.unit_settings.system = "METRIC"


def _enable_extensions(names) -> None:
    import bpy

    for name in names:
        if name in bpy.context.preferences.addons:
            continue
        result = bpy.ops.preferences.addon_enable(module=name)
        if "FINISHED" not in result:
            raise RuntimeError(f"the Blender extension {name} could not be enabled")


def build(plan: dict, kit_api) -> tuple[object, dict]:
    """Every kit of the plan, in order, with one SceneContext; returns (ctx, timings)."""
    registry = kit_api.discover()
    steps = kit_api.run_order(list(plan["steps"]), registry)
    _package("missing").reset()
    job_dir = os.path.dirname(os.path.abspath(plan["_path"]))
    ctx = kit_api.SceneContext(
        seed=int(plan["seed"]), fps=int(plan["fps"]), frame_start=int(plan["frame_start"]),
        frame_end=int(plan["frame_end"]), resolution=tuple(int(v) for v in plan["resolution"]),
        quality=str(plan["quality"]), job_dir=job_dir, assets_dir=os.path.expanduser(str(plan.get("assets_dir") or "")),
        progress=lambda text: emit("note", text=str(text)[:300]))
    ctx.results["_render"] = dict(plan.get("render") or {})          # the look kit reads the engine choice
    emit("start", blender=_blender_version(), kits=[step["kit"] for step in steps])
    timings = {}
    for index, step in enumerate(steps, 1):
        module = registry[step["kit"]]
        _enable_extensions(getattr(module, "EXTENSIONS", ()) or ())
        began = time.perf_counter()
        result = module.build(ctx, dict(step.get("params") or {})) or {}
        seconds = round(time.perf_counter() - began, 3)
        ctx.results[step["kit"]] = result
        timings[step["kit"]] = seconds
        emit("step", kit=step["kit"], index=index, of=len(steps), seconds=seconds,
             objects=len(result.get("objects") or []))
    return ctx, timings


def _package(name: str):
    """A module of this package (blender_side.<name>), imported by its folder's name."""
    import importlib

    return importlib.import_module(f"{os.path.basename(os.path.dirname(os.path.abspath(__file__)))}.{name}")


def _blender_version() -> str:
    import bpy

    return bpy.app.version_string


def render_frames(plan: dict, ctx, look=None, pacing=None) -> dict:
    """
    The missing frames rendered into <job>/frames/frame_####.png, one progress line per frame. With plan["pace"]
    (engine/formats/scene3d/pacing.py) the first frames are a probe: Blender says so and waits for the engine's plan
    (control.json), then renders in chunks of a few seconds and reads a newer plan between two (samples, render
    scale, denoiser, engine, on twos: look.pace applies it). On twos, the frame after each rendered one is left to
    the encoder (the previous frame repeated).
    """
    import bpy

    if pacing is None:
        import importlib

        pacing = importlib.import_module(f"{os.path.basename(os.path.dirname(os.path.abspath(__file__)))}.pacing")
    scene = bpy.context.scene
    frames_dir = os.path.join(ctx.job_dir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    total = ctx.frames
    present = {f for f in range(ctx.frame_start, ctx.frame_end + 1)
               if os.path.isfile(os.path.join(frames_dir, f"frame_{f:04d}.png"))}
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = int((plan.get("render") or {}).get("png_compression", 15))
    scene.render.use_overwrite = False
    scene.render.use_placeholder = False
    scene.render.use_file_extension = True
    pace = dict(plan.get("pace") or {})
    queue = [f for f in range(ctx.frame_start, ctx.frame_end + 1) if f not in present]
    state = {"done": len(present), "rendered": 0, "last": time.perf_counter(), "ctl": 0, "first": True,
             "step": max(1, int((plan.get("render") or {}).get("step") or 1)), "skip": {}, "chunk": [], "pace": 0.0}
    if not queue:
        return {"rendered": 0, "skipped": len(present)}
    # Each frame written to a temporary name, renamed whole: a stop mid-write leaves no broken frame_####.png
    scene.render.filepath = os.path.join(frames_dir, "part_####")

    # The handler only renames and reports: loading an image here (to check it) crashed Blender 5.3 during an
    # animation render (segfault, measured), so the engine checks the frames (render.black_frame)
    def written(scene_, *args) -> None:
        frame = scene_.frame_current
        part = os.path.join(frames_dir, f"part_{frame:04d}.png")
        if os.path.isfile(part):
            os.replace(part, os.path.join(frames_dir, f"frame_{frame:04d}.png"))
        now = time.perf_counter()
        seconds = now - state["last"]
        state["done"] += 1 + len(state["skip"].get(frame, ()))
        state["rendered"] += 1
        chunk = state["chunk"]
        left = len(chunk) - chunk.index(frame) - 1 if frame in chunk else 0
        left += -(-len(queue) // state["step"])
        emit("frame", frame=frame, done=state["done"], of=total, seconds=round(seconds, 3), ctl=state["ctl"],
             first=state["first"], left=left)
        if not state["first"]:
            state["pace"] = seconds
        state["first"] = False
        state["last"] = now

    def render(rendered: list[int], skipped: list[int]) -> None:
        state["chunk"] = rendered
        state["skip"] = {f: [s for s in skipped if rendered[i] < s < (rendered[i + 1] if i + 1 < len(rendered)
                                                                      else s + 1)]
                         for i, f in enumerate(rendered)}
        scene.frame_start, scene.frame_end, scene.frame_step = rendered[0], rendered[-1], state["step"]
        state["last"] = time.perf_counter()
        bpy.ops.render.render(animation=True)

    def follow(control: dict | None) -> None:
        if not control:
            return
        engine = scene.render.engine
        if look is not None:
            look.pace(scene, ctx.quality, control, dict(ctx.results.get("_render") or {}))
        state["ctl"] = int(control.get("seq") or state["ctl"])
        state["step"] = max(1, int(control.get("step") or state["step"]))
        state["first"] = state["first"] or scene.render.engine != engine        # a new engine compiles again

    bpy.app.handlers.render_write.append(written)
    try:
        probe = int(pace.get("probe") or 0)
        if probe and len(queue) > probe:
            rendered, skipped = pacing.next_chunk(queue, state["step"], probe)
            del queue[:len(rendered) + len(skipped)]
            render(rendered, skipped)
            emit("probe", frames=len(rendered), done=state["done"])
            control = pacing.wait_control(ctx.job_dir, 0, float(pace.get("wait_s") or 5.0))
            if control and control.get("redo"):                  # another size or engine: the probe made again
                for frame in rendered:
                    path = os.path.join(frames_dir, f"frame_{frame:04d}.png")
                    if os.path.isfile(path):
                        os.remove(path)
                state["done"] -= len(rendered) + len(skipped)
                queue[:0] = sorted(rendered + skipped)
            follow(control)
        while queue:
            if pace:
                follow(pacing.read_control(ctx.job_dir, state["ctl"]))
            size = pacing.chunk_size(state["pace"], float(pace.get("chunk_s") or 8.0)) if pace and state["pace"] \
                else (pacing.NO_LIMIT if not pace else 4)
            rendered, skipped = pacing.next_chunk(queue, state["step"], size)
            del queue[:len(rendered) + len(skipped)]
            render(rendered, skipped)
    finally:
        bpy.app.handlers.render_write.remove(written)
        scene.frame_start, scene.frame_end, scene.frame_step = ctx.frame_start, ctx.frame_end, 1
    return {"rendered": state["rendered"], "skipped": len(present)}


def _mark_refused(bpy_data, route: str) -> str:
    """Sets the AI mark; "" when it holds, else why it does not (any failure: an unmarked .blend is never saved)."""
    try:
        _package("ai_mark_blend").mark(bpy_data, route, _blender_version())
    except Exception as exc:
        return " ".join(str(exc).split())[:200] or type(exc).__name__
    return ""


def export(plan: dict, ctx) -> None:
    """
    The optional GLB (animated, Y up) and .blend copies of the scene, into the job folder. The .blend is marked as
    AI-generated inside this run, right before it is saved (blender_side/ai_mark_blend.py: a .blend has no byte
    writer afterwards). A mark that cannot be set drops the .blend alone ("dropped", which the tool reports): never an
    unmarked file, and the video and the GLB are still made. Only plan["ai_mark"] false (the owner's own scene, his
    switch off: engine/storage/ai_mark.py) saves it without.
    """
    import bpy

    outputs = plan.get("outputs") or {}
    if outputs.get("blend"):
        began = time.perf_counter()
        path = os.path.join(ctx.job_dir, "scene.blend")
        route = str(plan.get("route") or "library")
        marked = bool(plan.get("ai_mark", True))
        refused = _mark_refused(bpy.data, route) if marked else ""
        if refused:
            emit("dropped", format="blend", reason=refused)
        else:
            bpy.ops.wm.save_as_mainfile(filepath=path, compress=True, relative_remap=True, copy=True)
            emit("export", format="blend", path=path, seconds=round(time.perf_counter() - began, 3),
                 route=route, ai_mark=marked)
    if outputs.get("glb"):
        began = time.perf_counter()
        path = os.path.join(ctx.job_dir, "scene.glb")
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", export_apply=True, export_animations=True,
                                  export_cameras=True, export_lights=True, export_yup=True)
        emit("export", format="glb", path=path, seconds=round(time.perf_counter() - began, 3))


def main(argv: list[str]) -> int:
    began = time.perf_counter()
    try:
        path = _plan_path(argv)
        with open(path, encoding="utf-8") as handle:
            plan = json.load(handle)
        plan["_path"] = path
        kit_api = _import_package()
        _empty_scene(plan)
        _enable_extensions(plan.get("extensions") or ())
        ctx, timings = build(plan, kit_api)
        look = ctx.results.get("look") or {}
        emit("built", seconds=round(time.perf_counter() - began, 3), kits=timings,
             engine=look.get("engine", ""), device=look.get("device", ""), missing=_package("missing").taken())
        guard = _package("guard")
        try:                                          # the subject seen, large and lit enough, or no video
            seen = guard.check(plan, ctx, emit)
        except guard.NotSeen as exc:
            emit("error", kind="not_seen", message=f"the camera could not keep the subject in view: {exc}"[:600])
            return 2
        if seen:
            emit("seen", **seen)
        if plan.get("build_only"):
            export(plan, ctx)
            emit("done", seconds=round(time.perf_counter() - began, 3), rendered=0, skipped=0)
            return 0
        export(plan, ctx)
        counts = render_frames(plan, ctx, kit_api.discover().get("look"))
        emit("done", seconds=round(time.perf_counter() - began, 3), **counts)
        return 0
    except SystemExit:
        raise
    except BaseException as exc:                      # every failure reaches the engine as one clear line
        emit("error", message=f"{type(exc).__name__}: {exc}"[:600], trace=traceback.format_exc()[-1500:])
        return 2


if __name__ == "__main__":
    code = main(sys.argv)
    sys.stdout.flush()
    os._exit(code)                                     # Blender's own exit code would be 0 even after an error
