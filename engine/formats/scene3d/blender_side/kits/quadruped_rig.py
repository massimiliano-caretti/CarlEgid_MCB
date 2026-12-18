"""
The procedural quadruped in Blender (runs inside Blender; bpy is imported inside the functions): the body of
quadruped_body.py as an armature with skinned meshes, and the motion of quadruped_motion.py keyed on its bones.

    rigged = place(ctx, item, cache, collection, root, engine)   the armature under the object's root, the parts
    animate(rigged, item, track, frames, fps, yaw0, seed) -> 1    every bone keyed, frame by frame

The objects kit calls them for an item with a "rig" ({"species", "color_asked"}): the root carries the place and the
heading along the track (no bank, no pitch: the legs carry the body), the armature everything else (gait with
planted feet, breathing, blinking, the jaw, ears and tail). Meshes are shared between identical animals; each object
has its own Armature modifier. The coat's material reads the per-vertex masks and the rest coordinates "coat_co", so
its pattern stays on the skin.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

STILL = 1e-5            # a bone whose keys never leave identity by more than this gets no curves


@dataclass
class Rigged:
    body: object
    armature: object
    children: list = field(default_factory=list)         # (part or None, object): the parts, then the armature


def _bpy():
    import bpy

    return bpy


def _body(item: dict):
    from .quadruped_body import build

    rig = item.get("rig") or {}
    variant = item.get("variant") if isinstance(item.get("variant"), dict) else None
    return build(str(rig.get("species") or item["key"]), tuple(item["size"]), tuple(item["color"]), variant,
                 bool(rig.get("color_asked")), uniform=True)


def _armature(body, name: str, collection, parent):
    bpy = _bpy()
    data = bpy.data.armatures.new(name)
    data.display_type = "STICK"
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    obj.parent = parent
    layer = bpy.context.view_layer
    previous = layer.objects.active
    layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    edit = data.edit_bones
    for b in body.bones:
        bone = edit.new(b.name)
        bone.head, bone.tail = b.head, b.tail
        bone.align_roll(b.ref)
        bone.use_deform = bool(b.deform)
    for b in body.bones:
        if b.parent:
            edit[b.name].parent = edit[b.parent]
            edit[b.name].use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")
    layer.objects.active = previous
    for pose_bone in obj.pose.bones:
        pose_bone.rotation_mode = "QUATERNION"
    return obj


def _mesh(name: str, part):
    bpy = _bpy()
    verts, faces = part.mesh
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    mesh.update()
    if part.smooth:
        mesh.shade_smooth()
    else:
        mesh.shade_flat()
    from .objects import write_attributes

    write_attributes(mesh, part.attrs)
    return mesh


def _skin(obj, part, armature) -> None:
    """Vertex groups from the part's weights (one call per distinct weight), the Armature modifier first."""
    for bone, weights in (part.weights or {}).items():
        group = obj.vertex_groups.new(name=bone)
        buckets: dict = {}
        for i, w in enumerate(weights):
            if w > 1e-4:
                buckets.setdefault(round(float(w), 3), []).append(i)
        for w, indices in buckets.items():
            group.add(indices, w, "REPLACE")
    modifier = obj.modifiers.new("Armature", "ARMATURE")
    modifier.object = armature
    modifier.use_vertex_groups = True


def place(ctx, item: dict, cache: dict, collection, root, engine: str) -> Rigged:
    import json

    from . import materials

    bpy = _bpy()
    body = _body(item)
    armature = _armature(body, f"{item['id']}.rig", collection, root)
    variant = item.get("variant") if isinstance(item.get("variant"), dict) else None
    asked = bool((item.get("rig") or {}).get("color_asked"))
    cache_key = ("rig", body.key, tuple(item["size"]), tuple(item["color"]),
                 json.dumps(variant, sort_keys=True) if variant else "", asked)
    if cache_key not in cache:
        made = []
        for part in body.parts:
            mesh = _mesh(f"{body.key}.{part.name}", part)
            mesh.materials.append(materials.get(part.material, part.color, part.shade, engine))
            made.append((part, mesh))
        cache[cache_key] = made
    rigged = Rigged(body=body, armature=armature)
    for part, mesh in cache[cache_key]:
        obj = bpy.data.objects.new(f"{item['id']}.{part.name}", mesh)
        collection.objects.link(obj)
        obj.parent = armature
        _skin(obj, part, armature)
        if part.subsurf > 0:
            sub = obj.modifiers.new("Subdivision", "SUBSURF")
            sub.levels = 0
            sub.render_levels = part.subsurf + (1 if getattr(ctx, "quality", "") == "high" else 0)
        rigged.children.append((part, obj))
    rigged.children.append((None, armature))
    return rigged


def _curves(bag, path: str, frames: list, rows: list, indices) -> None:
    from .motion_blender import _curve

    for axis in indices:
        _curve(bag, path, axis, frames, [r[axis] for r in rows], linear=True)


def animate(rigged: Rigged, item: dict, track, frames: list, fps: float, yaw0: float, seed: int) -> int:
    """The motion planned (quadruped_motion.animate) on the track's ground points and headings, keyed on the
    armature. Returns 1 (one animated object)."""
    from .motion_blender import new_action
    from .quadruped_motion import animate as plan

    n = len(frames)
    h = float(item["size"][2])
    origins = [(p[0], p[1], p[2] - h / 2) for p in track.positions]
    yaws = list(track.yaw) if track.yaw is not None else [yaw0] * n
    speeds = list(track.speed) if track.speed else [0.0] * n
    keys = plan(rigged.body, origins, yaws, speeds, fps, item.get("motion") or {}, seed)
    obj = rigged.armature
    action, slot, bag = new_action(f"{obj.name}.motion")
    data = obj.animation_data or obj.animation_data_create()
    data.action = action
    data.action_slot = slot
    at = [float(f) for f in frames]
    for bone, quats in keys.rotations.items():
        if all(abs(abs(q[0]) - 1.0) < STILL for q in quats):
            continue
        _curves(bag, f'pose.bones["{bone}"].rotation_quaternion', at, quats, range(4))
    _curves(bag, 'pose.bones["hips"].location', at, keys.hips_location, range(3))
    if keys.ribs_scale and "ribs" in keys.rotations:
        rows = [(s, 1.0, s) for s in keys.ribs_scale]
        _curves(bag, 'pose.bones["ribs"].scale', at, rows, (0, 2))
    obj["gait"] = ",".join(sorted(set(keys.gait)))
    obj["reach_misses"] = int(keys.reach_misses)
    return 1


def no_bank(track):
    """The track without its bank and pitch: an animal on legs keeps its body level, its legs follow the ground."""
    track.roll = None
    track.pitch = None
    return track


def frame_check(rigged: Rigged) -> float:
    """The largest angle (degrees) between a bone's rest frame in Blender and the one the motion computed with
    (quadruped_motion.Rig): 0 when the armature was built as planned (a test reads it)."""
    from .motion_math import q_from_matrix
    from .quadruped_motion import Rig

    rig = Rig(rigged.body)
    worst = 0.0
    for bone in rigged.armature.data.bones:
        m = bone.matrix_local
        q = q_from_matrix([[m[r][c] for c in range(3)] for r in range(3)])
        p = rig.rest_q[bone.name]
        dot = min(1.0, abs(sum(a * b for a, b in zip(q, p))))
        worst = max(worst, math.degrees(2 * math.acos(dot)))
    return worst
