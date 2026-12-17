"""
Bicycles and their riders in Blender (runs inside Blender; bpy is imported inside the functions).

One bike = a root Empty (moves along the rider's motion_crowd.Track) holding the frame, two wheels, the crank and two
pedals. Wheels and crank turn from the distance travelled (no skidding, a real gear for ~88 rpm); the pedals turn
back so they stay level. The wheel, crank and pedal meshes are shared by every bike; frames are sized per rider.

The rider (an MPFB person, people.make_person) is parented to the root, seated: pelvis on the saddle, torso leaning
until the hands reach the hoods, legs on IK chains whose targets ride on the pedals (calf IK to the ankle, the foot
aimed at the pedal spindle), arms on IK to the hoods. The IK pole angles are calibrated once on the live rig (the
knee must point forward, the elbow out and back). A small roll of the rider in step with the pedals adds life.
"""

from __future__ import annotations

import math

from . import bicycle_geometry as geo
from . import people_materials as materials
from .motion_math import q_axis_angle, q_conj, q_mul, v_add, v_len, v_sub
from .motion_retarget import Cycle, TargetRest, forward_points, to_basis
from .people_catalog import to_linear

PAINTS = ((0.70, 0.05, 0.05), (0.05, 0.20, 0.55), (0.95, 0.95, 0.95), (0.05, 0.05, 0.06), (0.95, 0.55, 0.05),
          (0.10, 0.45, 0.30), (0.85, 0.80, 0.10), (0.35, 0.35, 0.38))


def _mesh(name: str, data: geo.Mesh, mats: list):
    import bpy
    verts, faces, slots = data
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    for material in mats:
        mesh.materials.append(material)
    mesh.polygons.foreach_set("material_index", slots)
    mesh.polygons.foreach_set("use_smooth", [True] * len(faces))
    mesh.update()
    return mesh


def shared_parts(cache: dict) -> dict:
    """The meshes every bike shares (wheel, crank, pedal) and the materials, made once."""
    if "wheel" in cache:
        return cache
    rubber = materials.plain("ce_bike_rubber", (0.025, 0.025, 0.025), roughness=0.75)
    rim = materials.plain("ce_bike_rim", (0.04, 0.04, 0.045), roughness=0.35, metallic=0.6)
    steel = materials.plain("ce_bike_steel", (0.75, 0.75, 0.78), roughness=0.25, metallic=1.0)
    black = materials.plain("ce_bike_black", (0.02, 0.02, 0.02), roughness=0.55)
    paint = materials.colour_attribute_material("ce_bike_paint", "ce_paint", roughness=0.3, metallic=0.2, coat=1.0)
    cache.update(materials={"paint": paint, "black": black, "rubber": rubber, "steel": steel},
                 wheel=_mesh("ce_bike_wheel", geo.wheel_mesh(), [rubber, rim, steel]),
                 crank=_mesh("ce_bike_crank", geo.crank_mesh(), [steel]),
                 pedal=_mesh("ce_bike_pedal", geo.pedal_mesh(), [black]))
    return cache


def build_bike(name: str, points: dict, paint, cache: dict, collection) -> dict:
    """The objects of one bike (root Empty first) at rest, sized by `points` (bicycle_geometry.frame_points)."""
    import bpy
    parts = shared_parts(cache)
    root = bpy.data.objects.new(f"{name}.root", None)
    root.empty_display_size = 0.3
    collection.objects.link(root)
    frame = bpy.data.objects.new(f"{name}.frame", _mesh(f"{name}.frame", geo.frame_mesh(points),
                                                         [parts["materials"]["paint"], parts["materials"]["black"]]))
    frame["ce_paint"] = to_linear(paint)
    out = {"root": root, "frame": frame}
    for key, mesh, where in (("front", parts["wheel"], points["front"]), ("rear", parts["wheel"], points["rear"]),
                             ("crank", parts["crank"], points["bb"])):
        obj = bpy.data.objects.new(f"{name}.{key}", mesh)
        obj.location = where
        out[key] = obj
    for side, z in (("l", -geo.CRANK), ("r", geo.CRANK)):
        pedal = bpy.data.objects.new(f"{name}.pedal_{side}", parts["pedal"])
        pedal.parent = out["crank"]
        pedal.location = (geo.PEDAL_X if side == "l" else -geo.PEDAL_X, 0.0, z)
        out[f"pedal_{side}"] = pedal
    for key, obj in out.items():
        if key != "root":
            collection.objects.link(obj)
            if obj.parent is None:
                obj.parent = root
        obj.rotation_mode = "XYZ"
    return out


def rider_pose(target: TargetRest, lean_deg: float) -> dict:
    """World rotations (rig space) of the seated torso: pelvis and spine bend forward, the head looks ahead."""
    bones = target.by_name()
    world = {}
    shares = (("pelvis", 0.55), ("spine_01", 0.75), ("spine_02", 0.9), ("spine_03", 1.0), ("neck_01", 0.55),
              ("head", 0.15))
    for name, share in shares:
        if name in bones:
            world[name] = q_mul(q_axis_angle((1.0, 0.0, 0.0), math.radians(lean_deg * share)), bones[name].rot)
    for bone in target.bones:
        if bone.name not in world:
            if bone.parent in world:
                parent = bones[bone.parent]
                world[bone.name] = q_mul(world[bone.parent], q_mul(q_conj(parent.rot), bone.rot))
            else:
                world[bone.name] = bone.rot
    return world


def fit_rider(target: TargetRest, height: float) -> dict:
    """Saddle height, torso lean and where the rig goes on the bike, for this body (pure maths on the rest rig)."""
    bones = target.by_name()
    thigh, calf, foot, ball = (bones[f"{n}_l"] for n in ("thigh", "calf", "foot", "ball"))
    upper = v_len(v_sub(calf.head, thigh.head))
    lower = v_len(v_sub(foot.head, calf.head))
    ankle_from_pedal = (0.0, foot.head[1] - ball.head[1], foot.head[2] - ball.head[2] + 0.03)
    sit_rest = (0.0, bones["pelvis"].head[1] + 0.03, thigh.head[2] - 0.085)
    best = None
    for lean in range(20, 72, 2):                        # the lean whose shoulders sit an arm's reach from the hoods
        world = rider_pose(target, lean)
        found = forward_points(target, world, (0.0, 0.0, 0.0), {
            "sit": ("pelvis", sit_rest), "hip": ("thigh_l", thigh.head),
            "shoulder": ("upperarm_l", bones["upperarm_l"].head)})
        hip_from_saddle = v_sub(found["hip"], found["sit"])
        saddle = geo.saddle_height(upper, lower, hip_from_saddle, ankle_from_pedal, height)
        points = geo.frame_points(height, saddle)
        offset = v_sub(points["saddle"], found["sit"])
        shoulder = v_add(found["shoulder"], offset)
        wrist = v_add(points["hood_l"], (0.0, 0.035, 0.035))
        arm = v_len(v_sub(bones["lowerarm_l"].head, bones["upperarm_l"].head)) + \
            v_len(v_sub(bones["hand_l"].head, bones["lowerarm_l"].head))
        error = abs(v_len(v_sub(shoulder, wrist)) - 0.9 * arm)
        if best is None or error < best[0]:
            best = (error, lean, saddle, points, offset, world)
    _error, lean, saddle, points, offset, world = best
    return {"lean": lean, "saddle": saddle, "points": points, "rig_offset": offset, "world": world,
            "ankle_from_pedal": ankle_from_pedal}


def _empty(name: str, parent, location, collection):
    import bpy
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_size = 0.04
    obj.parent = parent
    obj.location = location
    collection.objects.link(obj)
    return obj


def seat_rider(rig, target: TargetRest, fit: dict, bike: dict, collection, poles: dict) -> list:
    """Pose the rig on the bike: static torso, IK legs on the pedals, IK arms on the hoods. Returns the helpers."""
    cycle = Cycle("seated", 1.0, [fit["world"]], [(0.0, 0.0, 0.0)])
    keys, _locations = to_basis(target, cycle)
    for name, quats in keys.items():
        bone = rig.pose.bones.get(name)
        if bone is not None and name in ("pelvis", "spine_01", "spine_02", "spine_03", "neck_01", "head"):
            bone.rotation_mode = "QUATERNION"
            bone.rotation_quaternion = quats[0]
    rig.parent = bike["root"]
    rig.location = fit["rig_offset"]
    points, helpers = fit["points"], []
    for side, sign in (("l", 1.0), ("r", -1.0)):
        pedal = bike[f"pedal_{side}"]
        ankle = _empty(f"{rig.name}.ankle_{side}", pedal, fit["ankle_from_pedal"], collection)
        ball = _empty(f"{rig.name}.ball_{side}", pedal, (0.0, 0.0, 0.03), collection)
        knee = _empty(f"{rig.name}.knee_{side}", bike["root"], (sign * 0.16, points["bb"][1] - 0.6, 0.85), collection)
        wrist = _empty(f"{rig.name}.wrist_{side}", bike["root"], v_add(points[f"hood_{side}"], (0.0, 0.035, 0.035)),
                       collection)
        elbow = _empty(f"{rig.name}.elbow_{side}", bike["root"],
                       (sign * 0.55, points["saddle"][1] - 0.1, points["saddle"][2] + 0.2), collection)
        helpers += [ankle, ball, knee, wrist, elbow]
        calf = rig.pose.bones[f"calf_{side}"].constraints.new("IK")
        calf.target, calf.pole_target, calf.chain_count = ankle, knee, 2
        calf.pole_angle = poles.get("leg", -math.pi / 2)
        track = rig.pose.bones[f"foot_{side}"].constraints.new("DAMPED_TRACK")
        track.target, track.track_axis = ball, "TRACK_Y"
        fore = rig.pose.bones[f"lowerarm_{side}"].constraints.new("IK")
        fore.target, fore.pole_target, fore.chain_count = wrist, elbow, 2
        fore.pole_angle = poles.get("arm", -math.pi / 2)
    for helper in helpers:
        helper.hide_render = True
    return helpers


def calibrate_poles(rig, view_layer) -> dict:
    """Pick the IK pole angles that bend the knees forward (-Y) and the elbows out and back, on the live rig."""
    candidates = [math.radians(a) for a in (-90, 0, 90, 180)]
    result = {}
    for part, bone, score in (("leg", "calf_l", lambda p, m: -(p[1] - m[1])),
                              ("arm", "lowerarm_l", lambda p, m: (p[0] - m[0]) + 0.5 * (p[1] - m[1]))):
        best = None
        for angle in candidates:
            for b in rig.pose.bones:
                for c in b.constraints:
                    if c.type == "IK" and ((part == "leg") == b.name.startswith("calf")):
                        c.pole_angle = angle
            view_layer.update()
            pose = rig.pose.bones
            middle = pose[bone].head
            start = pose[bone].parent.head
            end = pose[bone].tail
            centre = [(start[i] + end[i]) / 2.0 for i in range(3)]
            value = score(middle, centre)
            if best is None or value > best[0]:
                best = (value, angle)
        result[part] = best[1]
    for b in rig.pose.bones:
        for c in b.constraints:
            if c.type == "IK":
                c.pole_angle = result["leg"] if b.name.startswith("calf") else result["arm"]
    return result


def animate(bike: dict, rig, track, frame_start: int, ratio: float) -> None:
    """Keys of one bike and its rider: path, wheels, crank, level pedals, a small roll of the rider."""
    from .motion_blender import _curve, key_motion, new_action
    key_motion(bike["root"], frame_start, track.positions, track.yaws, name=f"{bike['root'].name}.path")
    frames = [float(frame_start + i) for i in range(len(track.distance))]
    wheel = [geo.wheel_angle(d) for d in track.distance]
    crank = [a / ratio for a in wheel]
    for key, values in (("front", wheel), ("rear", wheel), ("crank", crank), ("pedal_l", [-a for a in crank]),
                        ("pedal_r", [-a for a in crank]), ("rig", [0.02 * math.sin(2.0 * a) for a in crank])):
        obj = rig if key == "rig" else bike[key]
        action, slot, bag = new_action(f"{obj.name}.spin")
        data = obj.animation_data or obj.animation_data_create()
        data.action = action
        data.action_slot = slot
        _curve(bag, "rotation_euler", 1 if key == "rig" else 0, frames, values, linear=True)
