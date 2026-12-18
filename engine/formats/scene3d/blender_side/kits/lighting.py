"""
Lighting: the lights the sky does not give (outdoors and through windows the sky kit lights the scene).

    room        soft daylight through each window (an area light in the opening, coloured by the time of day), a
                faint bounce from the ceiling; at night a dim blue window and, without a lamp among the objects, a
                ceiling light; none of them is seen in a glass as a flat blotch or a hard dot (out_of_glass)
    studio      three-point lighting (key, fill, rim) on a neutral world, or an installed studio HDRI
    space       black sky with stars and a faint nebula, a hard key light like a far sun, a weak blue fill
    underwater  blue light from above, the shared haze turned into water (blue, a few metres of visibility)
    night       outdoors, a faint blue fill so the night is dark but readable

params: {"kind", "light", "stage": {...}, "time_of_day", "windows": [...], "lamps": n, "hdri": pick}
result: {"objects": [...], "exposure": stops for the look kit}
"""

from __future__ import annotations

import math
import os

KIT = "lighting"
ORDER = 17

WINDOW = {"morning": (180.0, (1.0, 0.92, 0.82)), "noon": (260.0, (1.0, 0.98, 0.95)),
          "afternoon": (240.0, (1.0, 0.95, 0.88)), "sunset": (120.0, (1.0, 0.7, 0.45)),
          "night": (6.0, (0.5, 0.6, 1.0))}


def _bpy():
    import bpy

    return bpy


def _light(collection, name, kind, energy, color, location, target=None, size=1.0, size_y=None, rotation=None):
    from mathutils import Vector

    bpy = _bpy()
    data = bpy.data.lights.new(name, kind)
    data.energy = energy
    data.color = color
    if kind == "AREA":
        data.shape = "RECTANGLE"
        data.size = size
        data.size_y = size if size_y is None else size_y
    elif kind in ("POINT", "SPOT"):
        data.shadow_soft_size = size
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    obj.location = location
    if target is not None:
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = (Vector(target) - Vector(location)).to_track_quat("-Z", "Y")
    elif rotation is not None:
        obj.rotation_euler = rotation
    return obj


def out_of_glass(obj) -> None:
    """
    A light that lights by its diffuse light and its shadows only, never seen in a glass or on water (Cycles' ray
    visibility, EEVEE's specular factor). The room's fill lights stand in for daylight and a bounce: their flat
    rectangles showed in a fish bowl as pale square blotches, over the real window's reflection. A practical lamp
    (the ceiling light, a lamp's bulb) made a hard white dot on the bowl's rim. What a glass reflects now is what is
    there: the window with its frame, the curtains, the lamp's glowing shade (dimmed there: materials._dim_in_glass).
    """
    obj.visible_glossy = False
    obj.visible_transmission = False
    obj.data.specular_factor = 0.0


def _world(name: str):
    bpy = _bpy()
    world = bpy.data.worlds.new(name)
    bpy.context.scene.world = world
    tree = world.node_tree
    for node in list(tree.nodes):
        tree.nodes.remove(node)
    return world, tree


def _gradient_world(name, bottom, top, strength=1.0):
    from .. import nodes

    world, tree = _world(name)
    out = tree.nodes.new("ShaderNodeOutputWorld")
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    sep = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, coords.outputs["Generated"], sep)
    t = nodes.math(tree, "MULTIPLY", nodes.math(tree, "ADD", sep.outputs["Z"], 1.0), 0.5)
    color = nodes.mix_color(tree, t, bottom + (1.0,), top + (1.0,))
    background = nodes.add(tree, "ShaderNodeBackground", Strength=strength)
    nodes.link(tree, color, background.inputs["Color"])
    nodes.link(tree, background.outputs[0], out.inputs["Surface"])
    return world, tree, background


def _room(ctx, params, collection):
    made = []
    time_of_day = str(params.get("time_of_day") or "afternoon")
    energy, color = WINDOW.get(time_of_day, WINDOW["afternoon"])
    night = time_of_day == "night"
    for index, window in enumerate(params.get("windows") or []):
        cx, cy, cz = window["centre"]
        w, h = window["size"]
        if window["wall"] == "left":
            location, target = (cx + 0.05, cy, cz), (cx + 3.0, cy, cz - 0.6)
        else:
            location, target = (cx, cy - 0.05, cz), (cx, cy - 3.0, cz - 0.6)
        scale = 1.0 if window["wall"] == "left" else 0.55
        light = _light(collection, f"Window light {index}", "AREA", energy * scale * w * h, color, location, target,
                       size=w, size_y=h)
        out_of_glass(light)
        made.append(light.name)
    stage = params.get("stage") or {}
    x0, y0, x1, y1 = stage.get("walls") or (-2.5, -2.1, 2.5, 2.1)
    ceiling = float(stage.get("ceiling") or 2.7)
    centre = ((x0 + x1) / 2, (y0 + y1) / 2)
    lamps = int(params.get("lamps") or 0)
    bounce = 35.0 if not night else (9.0 if lamps else 4.0)
    light = _light(collection, "Ceiling bounce", "AREA", bounce * (x1 - x0) * (y1 - y0) / 20.0,
                   (1.0, 0.97, 0.92) if not night else (1.0, 0.8, 0.6), (centre[0], centre[1], ceiling - 0.05),
                   rotation=(0.0, 0.0, 0.0), size=(x1 - x0) * 0.8, size_y=(y1 - y0) * 0.8)
    out_of_glass(light)
    made.append(light.name)
    if night and not lamps:                 # a ceiling fitting's diffuser: a broad, soft source
        lamp = _light(collection, "Ceiling lamp", "POINT", 120.0, (1.0, 0.82, 0.6),
                      (centre[0], centre[1] + 0.2, ceiling - 0.35), size=0.25)
        out_of_glass(lamp)
        made.append(lamp.name)
    exposure = 0.0 if not night else 0.6
    return made, exposure


def _studio(ctx, params, collection):
    from . import materials  # noqa: F401  (the backdrop's material is the setting's)

    hdri = params.get("hdri")
    if hdri and ctx.assets_dir:
        path = os.path.join(ctx.assets_dir, hdri.get("pack", "polyhaven"), (hdri.get("files") or {}).get("hdr", ""))
        if os.path.isfile(path):
            _hdri_world(path, 0.6)
        else:
            from ..missing import record

            record("sky", hdri.get("id", ""), path, "the studio's plain backdrop light")
            _gradient_world("Studio", (0.05, 0.05, 0.055), (0.18, 0.18, 0.19), 0.6)
    else:
        _gradient_world("Studio", (0.05, 0.05, 0.055), (0.18, 0.18, 0.19), 0.6)
    target = (0.0, 0.5, 0.6)
    made = [_light(collection, "Key light", "AREA", 450.0, (1.0, 0.96, 0.9), (-3.0, -3.0, 3.2), target, size=1.6).name,
            _light(collection, "Fill light", "AREA", 160.0, (0.9, 0.95, 1.0), (3.5, -2.5, 1.8), target, size=2.2).name,
            _light(collection, "Rim light", "AREA", 300.0, (1.0, 1.0, 1.0), (1.5, 3.5, 3.0), target, size=1.0).name]
    return made, 0.3


def _hdri_world(path: str, strength: float):
    bpy = _bpy()
    from .. import nodes

    world, tree = _world("HDRI")
    out = tree.nodes.new("ShaderNodeOutputWorld")
    env = tree.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(path, check_existing=True)
    background = nodes.add(tree, "ShaderNodeBackground", Strength=strength)
    nodes.link(tree, env.outputs["Color"], background.inputs["Color"])
    nodes.link(tree, background.outputs[0], out.inputs["Surface"])
    return world


def _space(ctx, params, collection):
    from .. import nodes

    world, tree = _world("Space")
    out = tree.nodes.new("ShaderNodeOutputWorld")
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    stars = nodes.add(tree, "ShaderNodeTexVoronoi", Scale=420.0, Randomness=1.0)
    nodes.link(tree, coords.outputs["Generated"], stars.inputs["Vector"])
    point = nodes.math(tree, "POWER", nodes.math(tree, "SUBTRACT", 1.0, nodes.math(
        tree, "MULTIPLY", stars.outputs["Distance"], 9.0), clamp=True), 8.0)
    bright = nodes.math(tree, "GREATER_THAN", stars.outputs["Color"], 0.85)
    sparkle = nodes.math(tree, "MULTIPLY", nodes.math(tree, "MULTIPLY", point, bright), 6.0)
    cloud = nodes.add(tree, "ShaderNodeTexNoise", Scale=1.4, Detail=8.0, Roughness=0.65)
    nodes.link(tree, coords.outputs["Generated"], cloud)
    nebula = nodes.mix_color(tree, cloud.outputs["Fac"], (0.0, 0.0, 0.004, 1.0), (0.03, 0.008, 0.04, 1.0))
    color = nodes.mix_color(tree, 1.0, nebula, (0.0, 0.0, 0.0, 1.0), blend="ADD")
    sky = nodes.add(tree, "ShaderNodeEmission", Strength=1.0)
    nodes.link(tree, color, sky.inputs["Color"])
    star_glow = nodes.add(tree, "ShaderNodeEmission")
    star_glow.inputs["Color"].default_value = (0.9, 0.93, 1.0, 1.0)
    nodes.link(tree, sparkle, star_glow.inputs["Strength"])
    add = nodes.add(tree, "ShaderNodeAddShader")
    nodes.link(tree, sky.outputs[0], add.inputs[0])
    nodes.link(tree, star_glow.outputs[0], add.inputs[1])
    nodes.link(tree, add.outputs[0], out.inputs["Surface"])
    group = nodes.haze_group()
    group.nodes["Visibility"].outputs[0].default_value = 1.0e9
    made = [_light(collection, "Star light", "SUN", 4.0, (1.0, 0.96, 0.9), (0, 0, 0),
                   rotation=(math.radians(55), 0.0, math.radians(-40))).name,
            _light(collection, "Space fill", "SUN", 0.15, (0.55, 0.65, 1.0), (0, 0, 0),
                   rotation=(math.radians(-60), 0.0, math.radians(140))).name]
    world.sun_threshold = 1000.0
    return made, 0.0


def _underwater(ctx, params, collection):
    from .. import nodes

    world, _tree, _bg = _gradient_world("Underwater", (0.004, 0.03, 0.05), (0.05, 0.25, 0.35), 1.0)
    group = nodes.haze_group()
    group.nodes["HazeColor"].outputs[0].default_value = (0.02, 0.16, 0.22, 1.0)
    group.nodes["Visibility"].outputs[0].default_value = 16.0
    group.nodes["HazeStrength"].outputs[0].default_value = 1.0
    made = [_light(collection, "Light from above", "SUN", 2.6, (0.75, 0.92, 1.0), (0, 0, 0),
                   rotation=(math.radians(12), math.radians(6), 0.0)).name]
    return made, 0.4


def _night_fill(ctx, params, collection):
    return [_light(collection, "Night fill", "SUN", 0.06, (0.5, 0.6, 1.0), (0, 0, 0),
                   rotation=(math.radians(50), 0.0, math.radians(200))).name], 1.2


def build(ctx, params: dict) -> dict:
    from .. import nodes

    kind = str(params.get("kind") or "")
    collection = nodes.collection("Lighting")
    if kind == "room":
        made, exposure = _room(ctx, params, collection)
    elif kind == "studio":
        made, exposure = _studio(ctx, params, collection)
    elif kind == "space":
        made, exposure = _space(ctx, params, collection)
    elif kind == "underwater":
        made, exposure = _underwater(ctx, params, collection)
    else:
        made, exposure = _night_fill(ctx, params, collection)
    ctx.progress(f"lighting: {kind}, {len(made)} lights")
    return {"objects": made, "exposure": exposure}
