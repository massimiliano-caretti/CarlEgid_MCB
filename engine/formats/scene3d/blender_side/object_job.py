"""
One object built by code the model wrote (TODO_LIST OBJ-1), run INSIDE Blender, in the task sandbox (network off,
only the job folder writable):

    blender --background --factory-startup --disable-autoexec --python object_job.py -- job.json

job.json: {"code": "code.py", "seed", "materials": [...], "output": "object.json", "preview": "preview.png" | "",
           "preview_px": 320, "samples": 24, "threads": 2, "size": [x, y, z] (the real size asked; else SIZE)}

1. the code is checked again (code_rules.py: the engine checked it already) and run in an empty scene with a
   reduced set of builtins, the part() helper (object_parts.py), imports limited to bpy / bmesh / mathutils / math / random, `random` and Blender's
   noise seeded and `rng` a random.Random(seed): the same code and seed make the same meshes;
2. the meshes it made (modifiers applied, world positions) are checked and fitted (object_mesh.finish: budget,
   manifold, axes, size, origin) and written to object.json (sorted keys, rounded numbers: the same bytes again);
3. the fitted object is rendered alone (Cycles on the CPU, a three-quarter view of its front +X) into preview.png:
   the picture the engine shows the vision model to read a fix off.

Progress lines as main.py's (`SCENE3D {json}`): start, built {"stats", "fixes", "problems"}, preview, done; an
"error" line {"kind": "rules" | "code" | "job", "message", "line"} then exit code 2. The code's own print() goes to
stderr with a prefix, so it can never forge a progress line.
"""

from __future__ import annotations

import builtins
import json
import math
import os
import random
import sys
import time
import traceback

PREFIX = "SCENE3D "
CODE_NAME = "object_code.py"            # the code's file name in tracebacks
MESH_TYPES = ("MESH", "CURVE", "SURFACE", "META", "FONT")
SAFE_BUILTINS = ("abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter", "float", "frozenset", "int",
                 "isinstance", "len", "list", "map", "max", "min", "pow", "range", "reversed", "round", "set",
                 "slice", "sorted", "str", "sum", "tuple", "zip", "Exception", "ValueError", "TypeError",
                 "IndexError", "KeyError", "ZeroDivisionError", "RuntimeError", "AttributeError", "True", "False",
                 "None", "__build_class__")


def emit(event: str, **fields) -> None:
    sys.stdout.write(PREFIX + json.dumps({"event": event, **fields}, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _package(name: str):
    """A sibling module of this package, imported by its folder's name (as main.py does)."""
    import importlib

    here = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(here)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    sys.dont_write_bytecode = True
    return importlib.import_module(f"{os.path.basename(here)}.{name}")


class CodeFailed(RuntimeError):
    def __init__(self, kind: str, message: str, line: int = 0):
        super().__init__(message)
        self.kind, self.line = kind, line


def _namespace(seed: int) -> dict:
    """What the code sees: a few builtins, the allowed imports only, a print that cannot forge progress lines."""
    rules = _package("code_rules")
    allowed = {name: getattr(builtins, name) for name in SAFE_BUILTINS if hasattr(builtins, name)}
    real_import = builtins.__import__

    def guarded_import(name, globals_=None, locals_=None, fromlist=(), level=0):
        if level or name.split(".")[0] not in rules.ALLOWED_IMPORTS:
            raise ImportError(f"import {name} is not allowed")
        return real_import(name, globals_, locals_, fromlist, level)

    def code_print(*values, **_ignored):
        sys.stderr.write("code: " + " ".join(str(v) for v in values)[:500] + "\n")

    allowed.update(__import__=guarded_import, print=code_print)
    return {"__builtins__": allowed, "__name__": "object_code", "part": _package("object_parts").part}


def _code_line(exc: BaseException) -> int:
    lines = [frame.lineno for frame in traceback.extract_tb(exc.__traceback__) if frame.filename == CODE_NAME]
    return lines[-1] if lines else int(getattr(exc, "lineno", 0) or 0)


def run_code(source: str, seed: int) -> tuple[float, float, float]:
    """The code checked and run in the current (empty) scene; its SIZE. CodeFailed with the reason."""
    import mathutils

    rules = _package("code_rules")
    problems = rules.check(source)
    if problems:
        raise CodeFailed("rules", "; ".join(problems)[:900])
    size = rules.declared_size(source)
    random.seed(seed)
    mathutils.noise.seed_set(seed % 2147483647)
    namespace = _namespace(seed)
    try:
        exec(compile(source, CODE_NAME, "exec"), namespace)          # noqa: S102 - checked, sandboxed, the point
        namespace["build"](random.Random(seed))
    except Exception as exc:                                        # the code's own failure, with its line
        raise CodeFailed("code", f"{type(exc).__name__}: {exc}"[:600], _code_line(exc)) from exc
    return size


def _colour(obj) -> list[float] | None:
    found = obj.get("color")
    if found is not None:
        try:
            return [float(v) for v in list(found)[:3]]
        except (TypeError, ValueError):
            return None
    slots = [slot.material for slot in obj.material_slots if slot.material is not None]
    return [float(v) for v in slots[0].diffuse_color[:3]] if slots else None


def collect() -> list[dict]:
    """Every visible mesh the code made (curves, text and metaballs as their meshes), in world space, by name."""
    import bpy

    graph = bpy.context.evaluated_depsgraph_get()
    parts = []
    for obj in sorted(bpy.data.objects, key=lambda o: o.name):
        if obj.type not in MESH_TYPES or obj.hide_render:
            continue
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.to_mesh()
        try:
            matrix = evaluated.matrix_world
            verts = [list(matrix @ v.co) for v in mesh.vertices]
            faces = [list(p.vertices) for p in mesh.polygons]
            smooth = bool(mesh.polygons) and sum(p.use_smooth for p in mesh.polygons) * 2 > len(mesh.polygons)
        finally:
            evaluated.to_mesh_clear()
        parts.append({"name": obj.name, "material": str(obj.get("material") or ""), "color": _colour(obj),
                      "smooth": smooth, "verts": verts, "faces": faces})
    return parts


def preview(result: dict, path: str, px: int, samples: int, threads: int) -> None:
    """The fitted object alone, three-quarter view of its front (+X), soft light, Cycles on the CPU."""
    import bpy
    import mathutils

    bpy.ops.wm.read_homefile(use_empty=True, use_factory_startup=True)
    scene = bpy.context.scene
    for part in result["parts"]:
        mesh = bpy.data.meshes.new(part["name"])
        mesh.from_pydata([tuple(v) for v in part["verts"]], [], [tuple(f) for f in part["faces"]])
        mesh.update()
        if part["smooth"]:
            mesh.shade_smooth()
        material = bpy.data.materials.new(part["name"])
        colour = part["color"] or [0.7, 0.7, 0.7]
        material.diffuse_color = (*colour, 1.0)
        bsdf = material.node_tree.nodes.get("Principled BSDF") if material.node_tree else None
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (*colour, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.5
            if part["material"] == "metal" and "Metallic" in bsdf.inputs:
                bsdf.inputs["Metallic"].default_value = 0.9
        mesh.materials.append(material)
        scene.collection.objects.link(bpy.data.objects.new(part["name"], mesh))
    sx, sy, sz = result["size"]
    radius = 0.5 * math.sqrt(sx * sx + sy * sy + sz * sz)
    centre = mathutils.Vector((0.0, 0.0, sz / 2))
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    camera.data.lens = 50.0
    scene.collection.objects.link(camera)
    azimuth, elevation = math.radians(-35.0), math.radians(22.0)
    distance = radius / math.sin(math.atan(18.0 / camera.data.lens)) * 1.1
    camera.location = centre + distance * mathutils.Vector((math.cos(elevation) * math.cos(azimuth),
                                                             math.cos(elevation) * math.sin(azimuth),
                                                             math.sin(elevation)))
    camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy, sun.data.angle = 3.0, math.radians(20.0)
    sun.rotation_euler = (math.radians(45.0), 0.0, math.radians(-60.0))
    scene.collection.objects.link(sun)
    world = bpy.data.worlds.new("world")
    world.color = (0.55, 0.58, 0.62)
    scene.world = world
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = int(samples)
    scene.cycles.seed = 0
    scene.cycles.use_denoising = False
    scene.render.threads_mode = "FIXED" if threads else "AUTO"
    scene.render.threads = max(1, int(threads or 1))
    scene.render.resolution_x = scene.render.resolution_y = int(px)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)


def main(argv: list[str]) -> int:
    began = time.perf_counter()
    try:
        import bpy

        path = argv[argv.index("--") + 1]
        job_dir = os.path.dirname(os.path.abspath(path))
        with open(path, encoding="utf-8") as handle:
            job = json.load(handle)
        with open(os.path.join(job_dir, job["code"]), encoding="utf-8") as handle:
            source = handle.read()
        emit("start", blender=bpy.app.version_string)
        bpy.ops.wm.read_homefile(use_empty=True, use_factory_startup=True)
        declared = run_code(source, int(job.get("seed") or 0))
        size = tuple(float(v) for v in job["size"]) if job.get("size") else declared
        result, problems = _package("object_mesh").finish(collect(), size, tuple(job.get("materials") or ()))
        emit("built", seconds=round(time.perf_counter() - began, 3), stats=result.get("stats") or {},
             fixes=result.get("fixes") or [], problems=problems)
        if problems:
            emit("error", kind="check", message="; ".join(problems)[:900])
            return 2
        with open(os.path.join(job_dir, job["output"]), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(result, sort_keys=True, separators=(",", ":")))
        if job.get("preview"):
            shot = time.perf_counter()
            preview(result, os.path.join(job_dir, job["preview"]), int(job.get("preview_px") or 320),
                    int(job.get("samples") or 24), int(job.get("threads") or 0))
            emit("preview", seconds=round(time.perf_counter() - shot, 3))
        emit("done", seconds=round(time.perf_counter() - began, 3))
        return 0
    except CodeFailed as exc:
        emit("error", kind=exc.kind, message=str(exc), line=exc.line)
        return 2
    except BaseException as exc:                      # the job's own failure: one clear line
        emit("error", kind="job", message=f"{type(exc).__name__}: {exc}"[:600], trace=traceback.format_exc()[-1200:])
        return 2


if __name__ == "__main__":
    code = main(sys.argv)
    sys.stdout.flush()
    os._exit(code)
