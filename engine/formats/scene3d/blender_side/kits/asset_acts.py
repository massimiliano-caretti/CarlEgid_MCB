"""
A sequence of a rigged model's clips over time (runs inside Blender): "runs, slows to a walk, stops and grazes"
plays the Run clip, then Walk, then Idle, each on its own NLA track, cross-fading over the plan's blend time
(engine assets_quaternius.acts_for: each act's clip and rate, the rate that keeps the feet in step with the speed the
root moves at). Grazing and drinking add a pose on top (COMBINE): the neck and the head bent down until the mouth
reaches the ground, found from the rig's own rest bones (any quadruped with bones named neck and head), with a slow
nibble while it eats, faded in and out like the clips.

    play(rig, template, clip, frame_start, fps) -> int      tracks made
    head_down(rig, frame) -> {bone: (axis, angle)} | None   the bones that lower the head and how (graze.py, on the
                                                            pose at that frame and the mesh's own muzzle)
"""

from __future__ import annotations

import math

NIBBLE_S = 1.8                     # seconds of one nibble while it grazes
NIBBLE_DEG = 7.0                   # how far the head moves while it nibbles
CLEARANCE = 0.06                   # of the rig's height: the muzzle stops this far above the hooves' ground (in the
#                                    grass: a horse's muzzle 10 cm up, the grass round it 20-40 cm tall)


def _bpy():
    import bpy

    return bpy


def _strip(track, name: str, action, start: float, end: float, cycle: float, length: float):
    strip = track.strips.new(name, int(math.floor(start)), action)
    if getattr(strip, "action_slot", None) is None and len(action.slots):
        strip.action_slot = action.slots[0]
    strip.scale = max(1e-3, cycle / max(1.0, length))
    strip.repeat = max(0.1, (end - math.floor(start)) / max(1e-3, length * strip.scale))
    return strip


def play(rig, template: dict, clip: dict, frame_start: int, fps: float) -> int:
    """The acts' clips as cross-fading NLA tracks, then the grazing poses on top (module docstring)."""
    acts = clip.get("acts") or []
    blend = max(1.0, float(clip.get("blend", 0.6)) * fps)
    data = rig.animation_data or rig.animation_data_create()
    made = 0
    for i, act in enumerate(acts):
        action = template["actions"].get(str(act.get("name", "")).split("|")[-1].lower())
        if action is None:
            continue
        first, last = action.frame_range
        length = max(1.0, float(last - first))
        hz = float(act.get("hz") or 0.0)
        cycle = fps / hz if hz > 0 else length * fps / max(1.0, float(template.get("clip_fps") or fps))
        start = frame_start + float(act["t0"]) * fps - (blend / 2 if i else float(clip.get("phase") or 0.0) * cycle)
        end = frame_start + float(act["t1"]) * fps + (blend / 2 if i + 1 < len(acts) else 2 * cycle)
        track = data.nla_tracks.new()
        track.name = f"act {i + 1}"
        strip = _strip(track, action.name.split("|")[-1], action, start, end, cycle, length)
        strip.blend_type = "REPLACE"
        strip.extrapolation = "HOLD" if i == 0 else ("HOLD_FORWARD" if i + 1 == len(acts) else "NOTHING")
        if i:
            strip.blend_in = min(blend, 0.45 * (strip.frame_end - strip.frame_start))
        made += 1
    for pose in clip.get("poses") or []:
        made += _pose(rig, data, pose, frame_start, fps, blend * 1.6)
    return made


def head_down(rig, frame: int | None = None) -> dict | None:
    """
    {bone name: (local axis, angle radians)} that bring the muzzle down into the grass (graze.reach_down): the neck
    chain (a shoulders bone at the base of the neck, the neck, the head) turned about the body's side axis, the bend
    shared along it the most natural way that reaches, until the lowest of the head's vertices is CLEARANCE above the
    hooves (the mesh's lowest point), on the pose the rig has at `frame` (its idle clip while it eats; the rest pose
    without a frame); no joint past graze.JOINT_MAX (a short neck stops there).
    """
    from mathutils import Vector

    from .graze import reach_down

    bpy = _bpy()
    scene = bpy.context.scene
    keep = scene.frame_current
    if frame is not None:
        scene.frame_set(int(frame))
    bpy.context.view_layer.update()
    try:
        return _bend(rig, Vector, reach_down)
    finally:
        if frame is not None:
            scene.frame_set(keep)


def _bend(rig, Vector, reach_down) -> dict | None:
    bones = rig.pose.bones
    neck = next((b for b in bones if "neck" in b.name.lower()), None)
    head = next((b for b in bones if b.name.lower() == "head"), None) or \
        next((b for b in bones if "head" in b.name.lower() and "end" not in b.name.lower()), None)
    if neck is None or head is None:
        return None
    up = (rig.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    forward = head.head - neck.head
    forward -= up * forward.dot(up)
    if forward.length < 1e-6:
        return None
    forward.normalize()
    side = forward.cross(up).normalized()
    heads = {head.name} | {b.name for b in head.children_recursive}
    points, lowest = _mesh_points(rig, heads)
    if not points:                                           # no skinned mesh: the head bones' own points
        points = [head.head, head.tail] + [p for b in head.children_recursive for p in (b.head, b.tail)]
        lowest = min(min(b.head.dot(up), b.tail.dot(up)) for b in bones)
    high = max(max(b.head.dot(up), b.tail.dot(up)) for b in bones)
    shoulders = neck.parent if neck.parent is not None and "should" in neck.parent.name.lower() else None
    joints = ([shoulders] if shoulders is not None else []) + [neck, head]
    shares, angle, _height = reach_down([tuple(p) for p in points], [tuple(b.head) for b in joints], tuple(side),
                                        tuple(up), lowest + CLEARANCE * (high - lowest), tuple(forward),
                                        _hooves_front(bones, joints, forward))
    out = {}
    for bone, share in zip(joints, shares):                  # about the side axis seen in each bone's posed frame
        local = (bone.matrix.to_3x3().inverted() @ side).normalized()
        out[bone.name] = (tuple(local), angle * share)
    return out


def _hooves_front(bones, chain: list, forward) -> float:
    """How far forward the body's own joints reach (the front legs and hooves; the neck chain and the tips of bones,
    which point anywhere, left out)."""
    skip = {b.name for b in chain} | {c.name for b in chain for c in b.children_recursive}
    return max((b.head.dot(forward) for b in bones if b.name not in skip and not b.name.lower().endswith("_end")),
               default=0.0)


def _mesh_points(rig, heads: set) -> tuple[list, float]:
    """The rig's skinned meshes as posed now, in the rig's frame: the vertices the head bones carry most, and the
    height (along the rig's up) of the lowest vertex of all (the hooves on the ground)."""
    from mathutils import Vector

    bpy = _bpy()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    inverse = rig.matrix_world.inverted()
    up = (inverse.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    points, lowest = [], math.inf
    for obj in rig.children_recursive:
        if obj.type != "MESH" or obj.find_armature() is not rig:
            continue
        groups = {g.index for g in obj.vertex_groups if g.name in heads}
        carried = [v.index for v in obj.data.vertices
                   if v.groups and max(v.groups, key=lambda g: g.weight).group in groups]
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        to_rig = inverse @ evaluated.matrix_world
        if len(mesh.vertices) == len(obj.data.vertices):
            for k in carried:
                points.append(to_rig @ mesh.vertices[k].co)
            lowest = min(lowest, min((to_rig @ v.co).dot(up) for v in mesh.vertices))
        evaluated.to_mesh_clear()
    return points, lowest


def _pose(rig, data, pose: dict, frame_start: int, fps: float, blend: float) -> int:
    """One grazing (or drinking) span: a COMBINE strip of the head-down pose with a slow nibble."""
    from mathutils import Quaternion, Vector

    bpy = _bpy()
    middle = frame_start + (float(pose["t0"]) + float(pose["t1"])) / 2 * fps
    bend = head_down(rig, int(round(middle)))                # on the pose it has while it eats (its idle clip)
    if not bend:
        return 0
    action = bpy.data.actions.new(f"{rig.name} {pose.get('pose', 'graze')}")
    slot = action.slots.new(id_type="OBJECT", name=rig.name)
    bag = action.layers.new("Layer").strips.new(type="KEYFRAME").channelbag(slot, ensure=True)
    cycle = max(2, int(round(NIBBLE_S * fps)))
    nibble = pose.get("pose") == "graze"
    head = list(bend)[-1]
    for name, (axis, angle) in bend.items():
        rig.pose.bones[name].rotation_mode = "QUATERNION"
        keys = []
        for frame in range(0, cycle + 1, max(1, cycle // 8)):
            # the nibble lifts the muzzle off the grass and lowers it back, never into the ground
            lift = 0.5 - 0.5 * math.cos(2 * math.pi * frame / cycle)
            extra = -math.copysign(math.radians(NIBBLE_DEG) * lift, angle) if nibble and name == head else 0.0
            keys.append((frame, Quaternion(Vector(axis), angle + extra)))
        for index in range(4):
            curve = bag.fcurves.new(f'pose.bones["{name}"].rotation_quaternion', index=index)
            curve.keyframe_points.add(len(keys))
            curve.keyframe_points.foreach_set("co", [v for f, q in keys for v in (float(f), q[index])])
            curve.update()
    track = data.nla_tracks.new()
    track.name = str(pose.get("pose", "graze"))
    start = frame_start + float(pose["t0"]) * fps
    end = frame_start + float(pose["t1"]) * fps + 2 * cycle
    strip = _strip(track, track.name, action, start, end, float(cycle), float(cycle))
    strip.action_slot = slot
    strip.blend_type = "COMBINE"
    strip.extrapolation = "NOTHING"
    strip.blend_in = min(blend, 0.4 * (strip.frame_end - strip.frame_start))
    return 1
