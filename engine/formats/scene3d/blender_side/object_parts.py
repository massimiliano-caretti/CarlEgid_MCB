"""
part(): the one helper the model's object code gets beside bpy and bmesh (TODO_LIST OBJ-1; runs inside Blender, bpy
imported inside the function). Measured 2026-12-18 with qwen3.5:4b: every attempt that called bpy.ops failed on the
API (an operator returns {'FINISHED'}, not the object); a single call that makes a named, placed, sized piece with
its material and colour leaves the model only the object itself to think about. Plain shapes for any object, no
object kind known here.

    part(shape, name, size, at=(0, 0, 0), turn=(0, 0, 0), material="plastic", color=(0.7, 0.7, 0.7), top=1.0,
         segments=24) -> the new object

shape     "box" | "cylinder" | "cone" | "sphere" | "torus"
size      (x, y, z): the piece's whole extent in metres before it is turned (a cylinder: two diameters and its
          height; a torus: two outer diameters and the tube's thickness)
at        its centre, metres; turn: degrees about X, Y, Z (applied in that order)
top       cylinder / cone: the top's radius as a share of the bottom's (0 = a point, 1 = straight)
"""

from __future__ import annotations

import math

SHAPES = ("box", "cylinder", "cone", "sphere", "torus")
MAX_SEGMENTS = 64


def _number(value, what: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"part(): {what} must be a number, got {value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"part(): {what} must be finite")
    return number


def _triple(value, what: str) -> tuple[float, float, float]:
    try:
        values = list(value)
    except TypeError:
        raise ValueError(f"part(): {what} must be three numbers (x, y, z), got {value!r}") from None
    if len(values) != 3:
        raise ValueError(f"part(): {what} must be three numbers (x, y, z), got {len(values)}")
    return tuple(_number(v, what) for v in values)


def part(shape: str, name: str, size, at=(0.0, 0.0, 0.0), turn=(0.0, 0.0, 0.0), material: str = "plastic",
         color=(0.7, 0.7, 0.7), top: float = 1.0, segments: int = 24):
    """One named piece (module docstring); ValueError with what is wrong, for the model to read."""
    import bmesh
    import bpy
    import mathutils

    shape = str(shape).lower().strip()
    if shape not in SHAPES:
        raise ValueError(f"part(): shape must be one of {', '.join(SHAPES)}, got {shape!r}")
    sx, sy, sz = (abs(v) for v in _triple(size, "size"))
    if min(sx, sy, sz) <= 0:
        raise ValueError("part(): every side of size must be above 0")
    segments = max(3, min(MAX_SEGMENTS, int(_number(segments, "segments"))))
    top = max(0.0, min(1.0, _number(top, "top")))
    mesh = bpy.data.meshes.new(str(name))
    bm = bmesh.new()
    if shape == "box":
        bmesh.ops.create_cube(bm, size=1.0)
        scale = (sx, sy, sz)
    elif shape in ("cylinder", "cone"):
        tip = 0.0 if shape == "cone" and top >= 1.0 else top
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments, radius1=0.5,
                              radius2=0.5 * tip, depth=1.0)
        scale = (sx, sy, sz)
    elif shape == "sphere":
        bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=max(4, segments // 2), radius=0.5)
        scale = (sx, sy, sz)
    else:                                            # torus: a ring in XY, tube thickness sz
        tube = sz / 2
        major = max(tube, (min(sx, sy) - sz) / 2)
        rings = max(6, segments // 2)
        verts = []
        for i in range(segments):
            a = 2 * math.pi * i / segments
            for j in range(rings):
                b = 2 * math.pi * j / rings
                r = major + tube * math.cos(b)
                verts.append(bm.verts.new((r * math.cos(a), r * math.sin(a), tube * math.sin(b))))
        for i in range(segments):
            for j in range(rings):
                a, b = i * rings + j, ((i + 1) % segments) * rings + j
                c, d = ((i + 1) % segments) * rings + (j + 1) % rings, i * rings + (j + 1) % rings
                bm.faces.new((verts[a], verts[b], verts[c], verts[d]))
        span = 2 * (major + tube)
        scale = (sx / span, sy / span, 1.0)
    bmesh.ops.scale(bm, vec=scale, verts=bm.verts)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(str(name), mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = mathutils.Euler([math.radians(v) for v in _triple(turn, "turn")], "XYZ")
    obj.location = _triple(at, "at")
    obj["material"] = str(material)
    obj["color"] = [max(0.0, min(1.0, v)) for v in _triple(color, "color")]
    if shape != "box":
        for polygon in mesh.polygons:
            polygon.use_smooth = True
    return obj
