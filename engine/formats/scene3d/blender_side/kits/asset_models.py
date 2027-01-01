"""
Installed CC0 models in a composed scene (the objects kit's asset path; runs inside Blender). A Poly Haven glTF or a
Quaternius glTF / FBX is imported once per scene into an excluded "Asset templates" collection and copied for every
instance: fitted to the size the layout placed (measured on the rest pose of a rigged model), turned to face the
item's forward (turn_deg: the Quaternius animals and cars are modelled facing -Y), tinted (fish in the colour asked
for) or painted (a car's body) when the plan says so.

An animated model plays its clip as a looping NLA strip, at the rate the engine chose (assets_quaternius.clip_for:
the legs in step with the speed, the tail beating faster when it swims faster), from its own phase, while the objects
kit moves the root along the path; a sequence of acts plays one clip after another (asset_acts.py). A rig without a walk clip plays its idle clip and steps its IK feet in step with
the speed (compose_motion.foot_steps). A car's wheels spin with the distance travelled.

    template(ctx, asset, templates, notes) -> dict | None     the imported model, once per asset id
    place(item, template, collection, root, base_offset) -> [(None, obj)]
    animate(ctx, item, template, children, track, frames, fps) -> None
"""

from __future__ import annotations

import math
import os

TEMPLATES = "Asset templates"
FEET = (("FrontFoot.L", 0.0), ("BackFoot.R", 0.0), ("FrontFoot.R", 0.5), ("BackFoot.L", 0.5))   # diagonal pairs
NOT_PAINT = ("window", "light", "glass", "black", "grey", "gray", "chrome", "tire", "tyre", "wheel", "interior")


def _bpy():
    import bpy

    return bpy


def _hidden_collection():
    """The templates' collection, excluded from the view layer (never rendered, never evaluated)."""
    bpy = _bpy()
    hidden = bpy.data.collections.get(TEMPLATES)
    if hidden is None:
        hidden = bpy.data.collections.new(TEMPLATES)
        bpy.context.scene.collection.children.link(hidden)
    layer = bpy.context.view_layer.layer_collection.children.get(TEMPLATES)
    if layer is not None:
        layer.exclude = True
    return hidden


def _rest_bounds(meshes):
    """(low, high) corners of the meshes' rest geometry in world space (vertices, not the posed bound box)."""
    import numpy as np
    from mathutils import Vector

    lows, highs = [], []
    for obj in meshes:
        count = len(obj.data.vertices)
        if not count:
            continue
        co = np.empty(count * 3, dtype=np.float64)
        obj.data.vertices.foreach_get("co", co)
        matrix = np.array(obj.matrix_world, dtype=np.float64)
        world = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
        lows.append(world.min(axis=0))
        highs.append(world.max(axis=0))
    if not lows:
        return None
    low, high = np.min(lows, axis=0), np.max(highs, axis=0)
    return Vector(tuple(float(v) for v in low)), Vector(tuple(float(v) for v in high))


def _import(path: str) -> float:
    """Imports a glTF or FBX file; returns the frame rate its clips were made at. The FBX importer sets the scene's
    frame rate to the file's: the scene keeps its own (restored here)."""
    bpy = _bpy()
    scene = bpy.context.scene
    fps, base, start, end = scene.render.fps, scene.render.fps_base, scene.frame_start, scene.frame_end
    try:
        if path.lower().endswith(".fbx"):
            bpy.ops.import_scene.fbx(filepath=path, use_anim=True)
        else:
            bpy.ops.import_scene.gltf(filepath=path)
        return float(scene.render.fps) / float(scene.render.fps_base or 1.0)
    finally:
        scene.render.fps, scene.render.fps_base = fps, base
        scene.frame_start, scene.frame_end = start, end


def _pose_only(action) -> None:
    """Drops a clip's keys on the armature object itself (FBX clips key its place and scale): the clip moves the
    bones, the layout places and scales the object."""
    bags = [bag for layer in getattr(action, "layers", ()) for strip in layer.strips
            for bag in getattr(strip, "channelbags", ())]
    for bag in bags:
        for curve in [c for c in bag.fcurves if not c.data_path.startswith("pose.")]:
            bag.fcurves.remove(curve)


def _clean_fbx(meshes, glossy: bool) -> None:
    """FBX materials as Blender reads them: Alpha from the file's transparency factor (0: invisible to the camera,
    still casting shadows), stray metal and emission. Flat colours made opaque and matte (car paint and glass shine)."""
    seen = set()
    for obj in meshes:
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material in seen or material.node_tree is None:
                continue
            seen.add(material)
            for node in material.node_tree.nodes:
                if node.type != "BSDF_PRINCIPLED":
                    continue
                name = material.name.lower()
                glass = "window" in name or "glass" in name
                values = {"Alpha": 1.0, "Metallic": 0.0, "Emission Strength": 0.0, "Specular IOR Level": 0.5,
                          "Roughness": 0.12 if glass else (0.32 if glossy else 0.72),
                          "Coat Weight": 0.6 if glossy and not glass else 0.0}
                for key, value in values.items():
                    if key in node.inputs and not node.inputs[key].is_linked:
                        node.inputs[key].default_value = value
            if hasattr(material, "surface_render_method"):
                material.surface_render_method = "DITHERED"


COAT = {"Roughness": 0.62, "Sheen Weight": 0.22, "Sheen Roughness": 0.35, "Coat Weight": 0.0}
HAIR = {"Roughness": 0.42, "Sheen Weight": 0.35, "Sheen Roughness": 0.25, "Coat Weight": 0.0}
DARK = 0.06                       # a material darker than this is the mane, tail, hooves or eyes: hair, not coat


def _organic(meshes, quality: str) -> None:
    """A rigged animal's body as a living one, not a faceted toy: smooth shading and a subdivision after the
    skinning (the low-poly Quaternius horse has 375 faces); the coat a soft sheen tinted by its own colour, with
    patches a little lighter and darker and darker lower legs (_coat), the dark parts (mane, tail) a hair's glint.
    Stylised still: it does not pretend to be a photograph."""
    seen = set()
    for obj in meshes:
        obj.data.shade_smooth()
        if not any(m.type == "SUBSURF" for m in obj.modifiers):
            sub = obj.modifiers.new("Subdivision", "SUBSURF")
            sub.levels, sub.render_levels = 0, 1 if quality == "preview" else 2
            sub.boundary_smooth = "PRESERVE_CORNERS"
        for slot in obj.material_slots:
            if slot.material is None or slot.material in seen or slot.material.node_tree is None:
                continue
            seen.add(slot.material)
            for node in list(slot.material.node_tree.nodes):
                if node.type == "BSDF_PRINCIPLED":
                    _coat(slot.material.node_tree, node)


def _coat(tree, node) -> None:
    from .. import nodes

    base = node.inputs["Base Color"]
    colour = tuple(base.default_value)
    dark = max(colour[:3]) < DARK
    for key, value in (HAIR if dark else COAT).items():
        if key in node.inputs and not node.inputs[key].is_linked:
            node.inputs[key].default_value = value
    if "Sheen Tint" in node.inputs:                       # the sheen of the coat's own colour, not white
        node.inputs["Sheen Tint"].default_value = tuple(min(1.0, 2.2 * c) for c in colour[:3]) + (1.0,)
    if base.is_linked or dark:
        return
    coords = nodes.add(tree, "ShaderNodeTexCoord").outputs["Generated"]   # the rest shape's own box: it moves along
    patches = nodes.add(tree, "ShaderNodeTexNoise", Scale=7.0, Detail=3.0, Roughness=0.55)
    nodes.link(tree, coords, patches.inputs["Vector"])
    shade = nodes.ramp(tree, patches.outputs["Fac"], [(0.3, (0.86, 0.86, 0.86, 1.0)), (0.7, (1.12, 1.1, 1.08, 1.0))])
    height = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, coords, height.inputs[0])
    legs = nodes.ramp(tree, height.outputs["Z"], [(0.12, (0.5, 0.48, 0.47, 1.0)), (0.38, (1.0, 1.0, 1.0, 1.0))])
    tinted = nodes.mix_color(tree, 1.0, colour, shade.outputs[0], blend="MULTIPLY")
    nodes.link(tree, nodes.mix_color(tree, 1.0, tinted, legs.outputs[0], blend="MULTIPLY"), base)


def template(ctx, asset: dict, templates: dict, notes: list):
    """The imported model (hidden), its meshes, armatures, rest bounds and clips; None when it cannot be read."""
    from ..missing import record

    bpy = _bpy()
    ident = asset.get("id", "")
    if ident in templates:
        return templates[ident]
    files = asset.get("files") or {}
    relative = files.get("gltf") or files.get("glb") or files.get("fbx") or ""
    # a pack under the assets folder, or the person's own library (its "root": assets_user.py, read-only here too)
    base = asset.get("root") or (os.path.join(os.path.expanduser(ctx.assets_dir), asset.get("pack", "polyhaven"))
                                 if ctx.assets_dir else "")
    path = os.path.join(base, relative) if base else ""
    if not base or not relative or not os.path.isfile(path):
        notes.append(f"asset {ident} is not installed here: built procedurally")
        record("model", ident, path, "the library's own procedural model")
        templates[ident] = None
        return None
    before_objects, before_actions = set(bpy.data.objects), set(bpy.data.actions)
    try:
        clip_fps = _import(path)
    except RuntimeError as error:
        notes.append(f"asset {ident} could not be imported ({str(error)[:80]}): built procedurally")
        record("model", ident, path, "the library's own procedural model", str(error))
        templates[ident] = None
        return None
    new = [o for o in bpy.data.objects if o not in before_objects]
    bpy.context.view_layer.update()
    meshes = [o for o in new if o.type == "MESH"]
    bounds = _rest_bounds(meshes)
    if not meshes or bounds is None:
        record("model", ident, path, "the library's own procedural model", "the file holds no mesh")
        templates[ident] = None
        return None
    armatures = [o for o in new if o.type == "ARMATURE"]
    if relative.lower().endswith(".fbx"):
        _clean_fbx(meshes, glossy=bool(asset.get("wheels")))
    if armatures and not asset.get("wheels"):
        _organic(meshes, str(getattr(ctx, "quality", "standard")))
    actions = {}
    for action in bpy.data.actions:
        if action not in before_actions:
            _pose_only(action)
            actions[action.name.split("|")[-1].lower()] = action
    hidden = _hidden_collection()
    for obj in new:
        for owner in list(obj.users_collection):
            owner.objects.unlink(obj)
        hidden.objects.link(obj)
        if obj.animation_data is not None:
            obj.animation_data.action = None
    templates[ident] = {"meshes": meshes, "armatures": armatures, "low": bounds[0], "high": bounds[1],
                        "world": {o.name: o.matrix_world.copy() for o in meshes + armatures},
                        "actions": actions, "clip_fps": clip_fps, "looks": {}}
    return templates[ident]


def _fit(item: dict, template: dict, base_offset: float):
    """The matrix that puts the model's rest pose into the item's box: turned, scaled, bottom centre at the origin."""
    from mathutils import Matrix, Vector

    low, high = template["low"], template["high"]
    extent = high - low
    w, d, h = item["size"]
    asset = item.get("asset") or {}
    turn = Matrix.Identity(4)
    if "turn_deg" in asset:
        angle = math.radians(float(asset["turn_deg"]))
        turn = Matrix.Rotation(angle, 4, "Z")
        if abs(math.sin(angle)) > 0.7:
            extent = Vector((extent.y, extent.x, extent.z))
    elif (extent.x >= extent.y) != (w >= d) and abs(extent.x - extent.y) > 0.05 * max(extent.x, extent.y):
        turn = Matrix.Rotation(math.radians(90.0), 4, "Z")
        extent = Vector((extent.y, extent.x, extent.z))
    scale = min(w / max(1e-6, extent.x), d / max(1e-6, extent.y), h / max(1e-6, extent.z))
    centre = (low + high) / 2
    to_origin = Matrix.Translation(Vector((-centre.x, -centre.y, -low.z)))
    return Matrix.Translation(Vector((0.0, 0.0, base_offset))) @ Matrix.Scale(scale, 4) @ turn @ to_origin, scale


def _luminance(rgb) -> float:
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _base_color(material):
    tree = material.node_tree if material is not None else None
    if tree is None:
        return None
    for node in tree.nodes:
        if node.type == "BSDF_PRINCIPLED" and not node.inputs["Base Color"].is_linked:
            return node.inputs["Base Color"]
    return None


def _areas(meshes) -> dict:
    """The surface of every material over the meshes (m^2 of the model's own units)."""
    out: dict = {}
    for obj in meshes:
        slots = [slot.material for slot in obj.material_slots]
        for poly in obj.data.polygons:
            material = slots[poly.material_index] if poly.material_index < len(slots) else None
            if material is not None:
                out[material] = out.get(material, 0.0) + poly.area
    return out


def _look(template: dict, asset: dict) -> dict:
    """{template material: its tinted or painted copy} for this asset's tint / paint (made once per look)."""
    tint, paint = tuple(asset.get("tint") or ()), tuple(asset.get("paint") or ())
    if not tint and not paint:
        return {}
    key = (tint, paint)
    if key in template["looks"]:
        return template["looks"][key]
    swaps: dict = {}
    areas = _areas(template["meshes"])
    if tint:
        target = _luminance(tint) or 1.0
        for material in areas:
            socket = _base_color(material)
            if socket is None or _luminance(socket.default_value) < 0.03:
                continue                                          # eyes and outlines keep their black
            gain = min(1.4, max(0.35, _luminance(socket.default_value) / target))
            swaps[material] = tuple(min(1.0, c * gain) for c in tint)
    if paint:
        bodies = {m: a for m, a in areas.items() if _base_color(m) is not None and
                  not any(word in m.name.lower() for word in NOT_PAINT)}
        if bodies:
            main = max(bodies, key=bodies.get)
            level = max(0.03, _luminance(_base_color(main).default_value))
            for material, area in bodies.items():
                if area >= 0.2 * bodies[main]:
                    gain = min(1.0, max(0.3, _luminance(_base_color(material).default_value) / level))
                    swaps[material] = tuple(c * gain for c in paint)
    made = {}
    for material, rgb in swaps.items():
        copy = material.copy()
        _base_color(copy).default_value = (*rgb, 1.0)
        made[material.name] = copy
    template["looks"][key] = made
    return made


def place(item: dict, template: dict, collection, root, base_offset: float) -> list:
    """The model's copies under the root: armatures (their own pose) with their skinned meshes, the other meshes."""
    from mathutils import Matrix

    fit, _scale = _fit(item, template, base_offset)
    look = _look(template, item.get("asset") or {})
    rigs = {}
    objects = []
    for source in template["armatures"]:
        copy = source.copy()
        collection.objects.link(copy)
        copy.animation_data_clear()
        copy.parent = root
        copy.matrix_parent_inverse = Matrix.Identity(4)
        copy.matrix_basis = fit @ template["world"][source.name]
        rigs[source.name] = copy
        objects.append((None, copy))
    for source in template["meshes"]:
        copy = source.copy()
        collection.objects.link(copy)
        copy.hide_render = copy.hide_viewport = False
        if source.parent is not None and source.parent.name in rigs:
            copy.parent = rigs[source.parent.name]               # keeps the template's parent inverse and basis
        else:
            copy.parent = root
            copy.matrix_parent_inverse = Matrix.Identity(4)
            copy.matrix_basis = fit @ template["world"][source.name]
        for modifier in copy.modifiers:
            if modifier.type == "ARMATURE" and modifier.object is not None and modifier.object.name in rigs:
                modifier.object = rigs[modifier.object.name]
        for slot in copy.material_slots:
            name = slot.material.name if slot.material is not None else ""
            if name in look:
                slot.link = "OBJECT"                             # the shared mesh keeps the model's own colours
                slot.material = look[name]
        objects.append((None, copy))
    return objects


def _play(rig, action, clip: dict, template: dict, frame_start: int, frames: int, fps: float) -> None:
    """The clip as a looping NLA strip: hz cycles a second (0: its own pace), started `phase` of a cycle early."""
    first, last = action.frame_range
    length = max(1.0, float(last - first))
    hz = float(clip.get("hz") or 0.0)
    cycle = fps / hz if hz > 0 else length * fps / max(1.0, float(template.get("clip_fps") or fps))
    data = rig.animation_data or rig.animation_data_create()
    track = data.nla_tracks.new()
    track.name = "clip"
    start = frame_start - float(clip.get("phase") or 0.0) * cycle
    strip = track.strips.new(action.name.split("|")[-1], int(math.floor(start)), action)
    if getattr(strip, "action_slot", None) is None and len(action.slots):
        strip.action_slot = action.slots[0]
    strip.blend_type = "REPLACE"
    strip.extrapolation = "HOLD"
    strip.scale = cycle / length
    strip.repeat = float(math.ceil((frames + 2 * cycle) / cycle) + 1)


def _gait(rig, gait: dict, phase: float, track, frame_list: list, fps: float) -> None:
    """
    Steps for a rig without a walk clip (the Quaternius farm rig: its feet are IK targets): each foot goes back on
    the ground and forward in the air, in step with the speed (compose_motion.foot_steps), diagonal pairs together.
    """
    from mathutils import Vector

    from .. import nodes
    from .compose_motion import foot_steps

    metres = max(1e-6, rig.matrix_world.to_scale().x)                    # one armature unit in metres
    forward, up = Vector((0.0, -1.0, 0.0)), Vector((0.0, 0.0, 1.0))      # the model faces -Y in its own space
    for name, offset in FEET:
        bone = rig.pose.bones.get(name)
        if bone is None:
            continue
        to_bone = bone.bone.matrix_local.to_3x3().inverted()
        steps = foot_steps(track, fps, float(gait.get("stride", 0.5)), phase + offset, float(gait.get("duty", 0.6)))
        moves = [to_bone @ ((forward * f + up * u) / metres) for f, u in steps]
        path = f'pose.bones["{name}"].location'
        for index in range(3):
            nodes.animate(rig, path, index, frame_list, [m[index] for m in moves], "LINEAR")


def _wheels(children: list, track, frame_list: list, forward) -> None:
    """A car's wheels turn with the distance travelled (each about its own axle; origins at the wheel's centre)."""
    from mathutils import Vector

    from .. import nodes

    up = Vector((0.0, 0.0, 1.0))
    for _part, obj in children:
        if obj.type != "MESH" or "wheel" not in obj.name.lower():
            continue
        corners = [Vector(c) for c in obj.bound_box]
        centre = sum(corners, Vector()) / 8
        size = max(corners, key=lambda c: c.z).z - min(corners, key=lambda c: c.z).z
        if centre.length > 0.05 * max(size, 1e-6) or size <= 0:
            continue                                              # origin off the axle: it would wobble
        radius = size / 2 * obj.matrix_world.to_scale().z
        axle = (obj.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
        sign = 1.0 if axle.dot(up.cross(forward)) >= 0 else -1.0
        base = obj.rotation_euler[0]
        nodes.animate(obj, "rotation_euler", 0, frame_list,
                      [base + sign * d / max(1e-4, radius) for d in track.travelled], "LINEAR")


def animate(ctx, item: dict, template: dict, children: list, track, frame_list: list, fps: float) -> int:
    """The model's own motion: its clip (or steps on the bones) and its wheels. 1 when it plays a clip or steps."""
    from mathutils import Vector

    asset = item.get("asset") or {}
    clip = asset.get("clip") or {}
    rigs = [obj for _p, obj in children if obj.type == "ARMATURE"]
    moving = 0
    if clip.get("acts") and rigs:                            # a sequence: one clip per act, cross-faded
        from .asset_acts import play

        for rig in rigs:
            moving = 1 if play(rig, template, clip, frame_list[0], fps) else moving
    elif clip and rigs:
        action = template["actions"].get(str(clip.get("name", "")).split("|")[-1].lower())
        for rig in rigs:
            if action is not None:
                _play(rig, action, clip, template, frame_list[0], len(frame_list), fps)
                moving = 1
            if clip.get("gait"):
                _gait(rig, clip["gait"], float(clip.get("phase") or 0.0), track, frame_list, fps)
                moving = 1
    if asset.get("wheels") and track.travelled and track.travelled[-1] > 1e-3:
        _bpy().context.view_layer.update()
        root = children[0][1].parent if children else None
        if root is not None:                                              # a vehicle goes along its root's +X
            forward = (root.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
            _wheels(children, track, frame_list, forward)
    return moving
