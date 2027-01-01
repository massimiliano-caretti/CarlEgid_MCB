"""
Writing motion into Blender (runs inside Blender; bpy is imported inside the functions).

  - a gait loop (motion_retarget.Cycle) becomes ONE action per body and pace (Blender 5 layered action, one slot),
    shared by every person of that body: keys on rotation_quaternion of the bones and the pelvis location, the
    closing key equal to the first, a Cycles modifier so the auto handles are cyclic (a seamless loop);
  - each person plays it through its own NLA strip whose time is animated ("strip_time" keys, cyclic): the gait
    advances by speed / loop speed every frame, so a person who slows down to follow another also steps slower and
    the planted feet stay planted; a phase offset and the personal pace desynchronise the crowd;
  - the person's object moves along its motion_crowd.Track: location and yaw keys every frame, a small side lean
    (roll about the contact line, so the feet do not move) in step with the gait.
"""

from __future__ import annotations

import math

from .motion_math import q_continuous
from .motion_retarget import Cycle, TargetRest, to_basis

STILL = 1e-4                         # a bone whose keys never leave identity by more than this gets no curves


def _channelbag(action, slot):
    layer = action.layers[0] if action.layers else action.layers.new("Layer")
    strip = layer.strips[0] if layer.strips else layer.strips.new(type="KEYFRAME")
    return strip.channelbag(slot, ensure=True)


def new_action(name: str):
    """(action, slot, channelbag) of a fresh layered action for an object."""
    import bpy
    action = bpy.data.actions.new(name)
    slot = action.slots.new(id_type="OBJECT", name=name[:50])
    return action, slot, _channelbag(action, slot)


def _curve(bag, path: str, index: int, frames: list[float], values: list[float], cyclic: bool = False,
           linear: bool = False):
    curve = bag.fcurves.new(path, index=index)
    points = curve.keyframe_points
    points.add(len(frames))
    co = [0.0] * (2 * len(frames))
    co[0::2], co[1::2] = frames, values
    points.foreach_set("co", co)
    if linear:
        points.foreach_set("interpolation", [1] * len(frames))      # 1 = LINEAR in the enum's order
    if cyclic:
        curve.modifiers.new("CYCLES")
    curve.update()
    return curve


def cycle_action(name: str, target: TargetRest, cycle: Cycle, fps: float):
    """(action, slot, loop length in frames) of a gait loop: rotation keys of every moving bone, pelvis location."""
    keys, locations = to_basis(target, cycle)
    action, slot, bag = new_action(name)
    length = cycle.duration * fps
    count = cycle.samples
    frames = [length * j / count for j in range(count)] + [length]
    for bone, quats in keys.items():
        quats = q_continuous(quats + [quats[0]])
        if all(abs(q[0]) > 1.0 - STILL for q in quats):
            continue
        path = f'pose.bones["{bone}"].rotation_quaternion'
        for axis in range(4):
            _curve(bag, path, axis, frames, [q[axis] for q in quats], cyclic=True)
    if "pelvis" in keys:
        locs = locations + [locations[0]]
        for axis in range(3):
            _curve(bag, 'pose.bones["pelvis"].location', axis, frames, [p[axis] for p in locs], cyclic=True)
    action.use_fake_user = False
    return action, slot, length


def gait_times(speeds: list[float], loop_speed: float, loop_frames: float, phase: float, fps: float) -> list[float]:
    """The action frame to show at every scene frame: starts at phase * loop, advances by speed / loop_speed."""
    times, t = [], phase * loop_frames
    for i, v in enumerate(speeds):
        if i:
            t += (0.5 * (v + speeds[i - 1]) / loop_speed) if loop_speed > 0 else 1.0
        times.append(t)
    return times


def play(rig, action, slot, loop_frames: float, frame_start: int, times: list[float]) -> None:
    """Put the gait on the rig as an NLA strip with animated, cyclic time (keys = `times`, one per frame)."""
    data = rig.animation_data or rig.animation_data_create()
    track = data.nla_tracks.new()
    track.name = "gait"
    strip = track.strips.new("gait", frame_start, action)
    if getattr(strip, "action_slot", None) is None or strip.action_slot != slot:
        strip.action_slot = slot
    strip.repeat = max(1.0, math.ceil(len(times) / max(loop_frames, 1.0)) + 1.0)
    strip.extrapolation = "HOLD"
    strip.use_animated_time = True
    strip.use_animated_time_cyclic = True
    curve = strip.fcurves.find("strip_time")
    points = curve.keyframe_points
    if len(points):
        points.clear()
    points.add(len(times))
    co = [0.0] * (2 * len(times))
    co[0::2] = [float(frame_start + i) for i in range(len(times))]
    co[1::2] = times
    points.foreach_set("co", co)
    points.foreach_set("interpolation", [1] * len(times))
    curve.update()


def key_motion(obj, frame_start: int, positions, yaws, rolls=None, name: str = "") -> None:
    """Location and rotation (roll about the forward axis, then yaw) keys of an object, one per frame."""
    action, slot, bag = new_action(name or f"{obj.name}.path")
    data = obj.animation_data or obj.animation_data_create()
    data.action = action
    data.action_slot = slot
    frames = [float(frame_start + i) for i in range(len(positions))]
    for axis in range(3):
        _curve(bag, "location", axis, frames, [p[axis] for p in positions], linear=True)
    _curve(bag, "rotation_euler", 2, frames, list(yaws), linear=True)
    if rolls is not None:
        _curve(bag, "rotation_euler", 1, frames, list(rolls), linear=True)
    obj.rotation_mode = "XYZ"


def side_lean(times: list[float], loop_frames: float, sway_m: float, hip_height: float) -> list[float]:
    """Roll angle per frame: the body leans over the planted foot, once left and once right per loop."""
    amplitude = math.atan2(sway_m, max(hip_height, 0.5))
    return [amplitude * math.sin(2.0 * math.pi * t / loop_frames) for t in times]
