"""
A sequence of a rigged model's clips over time (runs inside Blender): "runs, slows to a walk, stops and grazes"
plays the Run clip, then Walk, then Idle, each on its own NLA track, cross-fading over the plan's blend time
(engine assets_quaternius.acts_for: each act's clip and rate, the rate that keeps the feet in step with the speed the
root moves at). Grazing and drinking add a pose on top (COMBINE): the neck and the head bent down until the mouth
reaches the ground, found from the rig's own rest bones (any quadruped with bones named neck and head), with a slow
nibble while it eats, faded in and out like the clips.

    play(rig, template, clip, frame_start, fps) -> int      tracks made
    head_down(rig) -> {bone: (axis, share)} | None          the bones that lower the head and how (rest maths)
"""

from __future__ import annotations

import math

NIBBLE_S = 1.8                     # seconds of one nibble while it grazes
NIBBLE_DEG = 7.0                   # how far the head moves while it nibbles
CLEARANCE = 0.04                   # of the rig's height: the mouth stops this far above the ground
HEAD_TILT = 0.35                   # of the neck's bend, added to the head (the muzzle points down)
NECK_DOWN = 62.0                   # degrees below level the neck may point at most (a grazing horse's)
SHOULDER_SHARE = 0.2               # of the bend taken by a shoulders bone above the neck (the base of the neck)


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


def head_down(rig) -> dict | None:
    """
    {bone name: (local axis, angle radians)} that bring the head down to the ground, from the rest pose: the neck
    (and a shoulders bone above it) turned about the body's side axis until the mouth (the head bone's tip) is
    CLEARANCE above the lowest bone, solved by bisection on the rigid chain, never past NECK_DOWN degrees below level
    (a short neck stops there, its mouth in the grass); the head tilted a little more.
    """
    from mathutils import Matrix, Vector

    _bpy().context.view_layer.update()                      # the rig's world matrix as placed (its up axis)
    bones = rig.data.bones
    neck = next((b for b in bones if "neck" in b.name.lower()), None)
    head = next((b for b in bones if b.name.lower() == "head"), None) or \
        next((b for b in bones if "head" in b.name.lower() and "end" not in b.name.lower()), None)
    if neck is None or head is None:
        return None
    up = (rig.matrix_world.inverted().to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    low = min(b.head_local.dot(up) for b in bones)
    high = max(max(b.head_local.dot(up), b.tail_local.dot(up)) for b in bones)
    forward = head.head_local - neck.head_local
    forward -= up * forward.dot(up)
    if forward.length < 1e-6:
        return None
    forward.normalize()
    tips = [head.head_local, head.tail_local] + [p for b in head.children_recursive for p in (b.head_local,
                                                                                               b.tail_local)]
    mouth = max(tips, key=lambda p: p.dot(forward)).copy()   # the muzzle: the head's furthest point forwards
    side = forward.cross(up).normalized()
    shoulders = neck.parent if neck.parent is not None and "should" in neck.parent.name.lower() else None
    target = low + CLEARANCE * (high - low)

    def mouth_at(angle: float) -> float:
        point = mouth.copy()
        if shoulders is not None:
            turn = Matrix.Rotation(angle * SHOULDER_SHARE, 3, side)
            point = shoulders.head_local + turn @ (point - shoulders.head_local)
            pivot = shoulders.head_local + turn @ (neck.head_local - shoulders.head_local)
            rest = 1.0 - SHOULDER_SHARE
        else:
            pivot, rest = neck.head_local, 1.0
        point = pivot + Matrix.Rotation(angle * rest, 3, side) @ (point - pivot)
        return point.dot(up)

    sign = 1.0 if mouth_at(0.2) < mouth_at(-0.2) else -1.0
    reach = mouth - neck.head_local                         # the neck never bends past NECK_DOWN below level
    lo, hi = 0.0, max(0.0, math.atan2(reach.dot(up), reach.dot(forward)) + math.radians(NECK_DOWN))
    if mouth_at(sign * hi) > target:                        # a short neck: as low as a neck goes, the muzzle down
        angle = hi
    else:
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if mouth_at(sign * mid) > target else (lo, mid)
        angle = (lo + hi) / 2
    angle *= sign
    out = {}
    shares = ([(shoulders, SHOULDER_SHARE), (neck, 1.0 - SHOULDER_SHARE)] if shoulders is not None
              else [(neck, 1.0)]) + [(head, HEAD_TILT)]
    for bone, share in shares:
        local = (bone.matrix_local.to_3x3().inverted() @ side).normalized()
        out[bone.name] = (tuple(local), angle * share)
    return out


def _pose(rig, data, pose: dict, frame_start: int, fps: float, blend: float) -> int:
    """One grazing (or drinking) span: a COMBINE strip of the head-down pose with a slow nibble."""
    from mathutils import Quaternion, Vector

    bpy = _bpy()
    bend = head_down(rig)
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
            extra = math.radians(NIBBLE_DEG) * math.sin(2 * math.pi * frame / cycle) if nibble and name == head else 0.0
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
