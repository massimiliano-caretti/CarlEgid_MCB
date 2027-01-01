"""
Landscape: an open landscape of a composed scene, as the engine planned it (engine/formats/scene3d/landscape.py):
a forest, a lake, mountains, hills, a river, alone or together. Stands in for the setting kit's ground.

    the ground    one grid, fine round the action and coarse out to the mountains (landscape_terrain.py: flat where
                  things stand, rolling hills, the lake's and the river's beds, ridged mountains with snow), its
                  material blended by zone from the installed Poly Haven ground textures (grass, forest floor,
                  pebbles by the water, rock, snow), darker and greener under the water (the depth absorbs the light)
    the water     the lake's surface (an ellipse at its level) and the river's (a strip along its course): clear
                  refracting water with moving ripples in Cycles, a dark reflecting surface in EEVEE
    the plants    trees, grass clumps, ferns and rocks instanced from installed models (landscape_flora.py)

Everything goes through the shared haze group (nodes.hazed), so the mountains fade into the air with distance.

params: {"features", "hills", "flat", "pools": [...], "streams": [...], "woods": [...], "route": [[x, y]...],
         "mountains": {...}, "flora": {kind: [[x, y, variant, height, yaw]...]}, "assets": {kind: [pick]},
         "textures": {"grass"|"forest"|"shore"|"rock": pick}, "light", "time_of_day", "seed"}
result: {"objects": [...], "ground": name, "kind": the first feature, "flora": {kind: {"points", "variants"}},
         "vertices": n}; registers ctx.paths["track"] along the route (people walk it)
"""

from __future__ import annotations

import os

KIT = "landscape"
ORDER = 10

TILE = {"grass": 2.6, "forest": 3.2, "shore": 1.8, "rock": 9.0}
# the installed ground textures are dry (Poly Haven's grass sets average a beige-brown): a summer meadow's green
TINT = {"grass": (0.58, 0.9, 0.38), "forest": (0.85, 0.88, 0.72), "rock": (0.6, 0.63, 0.68)}
WOODED = (0.028, 0.05, 0.024)                # a mountainside under conifers, seen from far away
ALPINE = (0.075, 0.1, 0.035)                 # alpine meadows above the trees
SNOW = (0.82, 0.84, 0.88)
# the mountains' rock seen from kilometres: strata of lighter and darker grey, cooler and warmer stretches
STRATA = [(0.0, (0.22, 0.22, 0.23, 1.0)), (0.4, (0.3, 0.29, 0.28, 1.0)), (0.7, (0.25, 0.25, 0.26, 1.0)),
          (1.0, (0.36, 0.35, 0.33, 1.0))]
STRATA_M = 70.0                              # metres between two strata (soft bands, never fine lines far away)
CRAGS_M = 22.0                               # metres: the crags and gullies the coarse far grid cannot carry
DEEP = (0.018, 0.045, 0.04)                  # the colour of the bed seen through a few metres of lake water
DEEP_M = 1.6                                 # metres of water over which the bed fades to DEEP


def _bpy():
    import bpy

    return bpy


def _engine(ctx) -> str:
    return str((ctx.results.get("_render") or {}).get("engine", "eevee"))


def _image(tree, path: str, non_color: bool, vector):
    from .. import nodes

    bpy = _bpy()
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = bpy.data.images.load(path, check_existing=True)
    if non_color:
        node.image.colorspace_settings.name = "Non-Color"
    nodes.link(tree, vector, node.inputs["Vector"])
    return node.outputs["Color"]


def _layer(ctx, tree, texture: dict | None, tile: float, coords):
    """(colour, roughness, normal colour) sockets of one installed texture set, tiled every `tile` metres."""
    from .. import nodes

    if not texture or not ctx.assets_dir:
        return None
    files = texture.get("files") or {}
    root = os.path.join(ctx.assets_dir, texture.get("pack", "polyhaven"))
    paths = {k: os.path.join(root, v) for k, v in files.items() if isinstance(v, str)}
    if not os.path.isfile(paths.get("diffuse", "")):
        from ..missing import record

        record("texture", texture.get("id", ""), paths.get("diffuse", root), "a plain procedural colour")
        return None
    vector = nodes.add(tree, "ShaderNodeMapping")
    vector.inputs["Scale"].default_value = (1.0 / tile, 1.0 / tile, 1.0 / tile)
    nodes.link(tree, coords, vector.inputs["Vector"])
    colour = _image(tree, paths["diffuse"], False, vector.outputs[0])
    rough = _image(tree, paths["rough"], True, vector.outputs[0]) if os.path.isfile(paths.get("rough", "")) else 0.85
    normal = _image(tree, paths["normal"], True, vector.outputs[0]) if os.path.isfile(paths.get("normal", "")) \
        else (0.5, 0.5, 1.0, 1.0)
    return colour, rough, normal


def _mix(tree, factor, a, b, data_type: str = "RGBA"):
    from .. import nodes

    mix = nodes.add(tree, "ShaderNodeMix", data_type=data_type, blend_type="MIX")
    sockets = {"RGBA": (6, 7, 2), "FLOAT": (2, 3, 0)}[data_type]
    nodes.link(tree, factor, mix.inputs[0])
    for socket, value in ((mix.inputs[sockets[0]], a), (mix.inputs[sockets[1]], b)):
        if isinstance(value, (int, float, tuple)):
            socket.default_value = value
        else:
            nodes.link(tree, value, socket)
    return mix.outputs[sockets[2]]


def _ground_material(ctx, params: dict):
    """The ground's material: the zones' textures blended by the mesh's weights (w_forest, w_shore, w_rock, w_snow,
    w_wood, w_alpine); the mountains' rock in strata with crags (_strata), meadows in patches, the shore wet at the
    water's edge."""
    from .. import nodes

    mat, tree = nodes.material("Landscape ground")
    textures = params.get("textures") or {}
    coords = nodes.add(tree, "ShaderNodeTexCoord").outputs["Object"]
    layers = {zone: _layer(ctx, tree, textures.get(zone), TILE[zone], coords) for zone in TILE}
    fallback = {"grass": (0.1, 0.2, 0.05, 1.0), "forest": (0.09, 0.07, 0.04, 1.0), "shore": (0.3, 0.28, 0.24, 1.0),
                "rock": (0.3, 0.29, 0.28, 1.0)}
    for zone in TILE:
        if layers[zone] is None:
            layers[zone] = (fallback[zone], 0.85, (0.5, 0.5, 1.0, 1.0))
    weight = {}
    for zone in ("forest", "shore", "rock", "snow", "wood", "alpine", "wet"):
        node = nodes.add(tree, "ShaderNodeAttribute", attribute_type="GEOMETRY")
        node.attribute_name = f"w_{zone}"
        weight[zone] = node.outputs["Fac"]
    for zone, tint in TINT.items():
        c, r, n = layers[zone]
        layers[zone] = (nodes.mix_color(tree, 1.0, c, (*tint, 1.0), blend="MULTIPLY"), r, n)
    colour, rough, normal = layers["grass"]
    for zone in ("forest", "shore", "rock"):
        c, r, n = layers[zone]
        colour = _mix(tree, weight[zone], colour, c)
        rough = _mix(tree, weight[zone], rough, r, "FLOAT")
        normal = _mix(tree, weight[zone], normal, n)
    position = nodes.add(tree, "ShaderNodeNewGeometry").outputs["Position"]
    colour = _mix(tree, weight["rock"], colour, _strata(tree, position, coords, layers["rock"][0]))
    colour = _mix(tree, weight["wood"], colour, (*WOODED, 1.0))
    colour = _mix(tree, weight["alpine"], colour, _patchy(tree, coords, ALPINE))
    colour = _mix(tree, weight["snow"], colour, (*SNOW, 1.0))
    rough = _mix(tree, weight["snow"], rough, 0.55, "FLOAT")
    # large patches of lighter and darker ground, so a tiled texture never reads as tiles from afar
    patches = nodes.add(tree, "ShaderNodeTexNoise", Scale=0.035, Detail=3.0)
    nodes.link(tree, coords, patches.inputs["Vector"])
    shade = nodes.ramp(tree, patches.outputs["Fac"], [(0.3, (0.72, 0.72, 0.68, 1.0)), (0.7, (1.12, 1.1, 1.0, 1.0))])
    colour = nodes.mix_color(tree, 1.0, colour, shade.outputs[0], blend="MULTIPLY")
    level = min((float(p["level"]) for p in (params.get("pools") or []) + (params.get("streams") or [])),
                default=None)
    if level is not None:                    # under the water: darker and greener with depth
        height = nodes.add(tree, "ShaderNodeSeparateXYZ")
        nodes.link(tree, nodes.add(tree, "ShaderNodeNewGeometry").outputs["Position"], height.inputs[0])
        depth = nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", level, height.outputs["Z"]), DEEP_M,
                           clamp=True)
        colour = _mix(tree, depth, colour, (*DEEP, 1.0))
    if level is not None:                    # the wet edge: darker and glossy just above the water
        wet = weight["wet"]
        colour = nodes.mix_color(tree, wet, colour, nodes.mix_color(tree, 1.0, colour, (0.5, 0.5, 0.48, 1.0),
                                                                    blend="MULTIPLY"))
        rough = _mix(tree, wet, rough, 0.18, "FLOAT")
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled")
    nodes.link(tree, colour, bsdf.inputs["Base Color"])
    if isinstance(rough, float):
        bsdf.inputs["Roughness"].default_value = rough
    else:
        nodes.link(tree, rough, bsdf.inputs["Roughness"])
    normal_map = nodes.add(tree, "ShaderNodeNormalMap", Strength=0.8)
    if isinstance(normal, tuple):
        normal_map.inputs["Color"].default_value = normal
    else:
        nodes.link(tree, normal, normal_map.inputs["Color"])
    # crags and gullies on the mountains, which the far grid is too coarse to carry: a bump, rock and snow only
    crags = nodes.add(tree, "ShaderNodeTexNoise", Scale=1.0 / CRAGS_M, Detail=6.0, Roughness=0.62)
    nodes.link(tree, coords, crags.inputs["Vector"])
    bump = nodes.add(tree, "ShaderNodeBump", Distance=6.0)
    nodes.link(tree, nodes.math(tree, "ADD", weight["rock"], weight["snow"], clamp=True), bump.inputs["Strength"])
    nodes.link(tree, crags.outputs["Fac"], bump.inputs["Height"])
    nodes.link(tree, normal_map.outputs["Normal"], bump.inputs["Normal"])
    nodes.link(tree, bump.outputs["Normal"], bsdf.inputs["Normal"])
    nodes.link(tree, nodes.hazed(tree, bsdf.outputs[0]), nodes.output(tree).inputs["Surface"])
    return mat


def _strata(tree, position, coords, texture):
    """The mountains' rock colour: strata along the height, bent by a slow noise, over cooler and warmer stretches,
    with the installed rock texture's detail on top (it matters only near)."""
    from .. import nodes

    bend = nodes.add(tree, "ShaderNodeTexNoise", Scale=0.004, Detail=2.0)
    nodes.link(tree, coords, bend.inputs["Vector"])
    z = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, position, z.inputs[0])
    band = nodes.math(tree, "PINGPONG", nodes.math(tree, "DIVIDE", nodes.math(
        tree, "ADD", z.outputs["Z"], nodes.math(tree, "MULTIPLY", bend.outputs["Fac"], 240.0)), STRATA_M), 1.0)
    strata = nodes.ramp(tree, band, STRATA).outputs[0]
    warm = nodes.add(tree, "ShaderNodeTexNoise", Scale=0.0012, Detail=1.0)
    nodes.link(tree, coords, warm.inputs["Vector"])
    hue = nodes.ramp(tree, warm.outputs["Fac"], [(0.35, (0.92, 0.96, 1.05, 1.0)), (0.65, (1.08, 1.0, 0.9, 1.0))])
    strata = nodes.mix_color(tree, 1.0, strata, hue.outputs[0], blend="MULTIPLY")
    detail = nodes.mix_color(tree, 1.0, texture, (2.4, 2.4, 2.4, 1.0), blend="MULTIPLY")
    return nodes.mix_color(tree, 0.35, strata, nodes.mix_color(tree, 1.0, strata, detail, blend="MULTIPLY"))


def _patchy(tree, coords, colour: tuple):
    """A colour in large lighter and darker, yellower and greener patches (meadows seen from far away)."""
    from .. import nodes

    noise = nodes.add(tree, "ShaderNodeTexNoise", Scale=0.006, Detail=3.0)
    nodes.link(tree, coords, noise.inputs["Vector"])
    shade = nodes.ramp(tree, noise.outputs["Fac"], [(0.3, (0.7, 0.75, 0.6, 1.0)), (0.7, (1.25, 1.15, 0.95, 1.0))])
    return nodes.mix_color(tree, 1.0, (*colour, 1.0), shade.outputs[0], blend="MULTIPLY")


def _ground(ctx, params: dict, collection):
    """The terrain grid with its zone weights as point attributes."""
    import numpy as np

    from .. import nodes
    from .landscape_terrain import axes, height, zones

    xs, ys = axes(params, ctx.quality)
    ground = nodes.grid_object("Landscape", xs, ys, lambda x, y: height(x, y, params), collection)
    mesh = ground.data
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    dz_dy, dz_dx = np.gradient(co[:, 2].reshape(len(ys), len(xs)), np.asarray(ys), np.asarray(xs))
    slope = np.hypot(dz_dx, dz_dy).ravel()
    for zone, values in zones(co[:, 0], co[:, 1], co[:, 2], params, slope).items():
        mesh.attributes.new(f"w_{zone}", "FLOAT", "POINT").data.foreach_set(
            "value", np.asarray(values, dtype=np.float32))
    mesh.materials.append(_ground_material(ctx, params))
    nodes.tag_ground(ground)
    return ground


def _water_material(ctx):
    """Lake and river water: Cycles refracts (the bed shows through, darkened by its depth in the ground's material);
    EEVEE reflects (a dark mirror with ripples). Ripples move: a 4D noise whose W is keyed over the clip."""
    from .. import nodes

    mat, tree = nodes.material("Landscape water")
    coords = nodes.add(tree, "ShaderNodeTexCoord").outputs["Object"]
    ripples = nodes.add(tree, "ShaderNodeTexNoise", noise_dimensions="4D", Scale=1.6, Detail=6.0, Roughness=0.55)
    ripples.name = "Ripples"
    nodes.link(tree, coords, ripples.inputs["Vector"])
    swell = nodes.add(tree, "ShaderNodeTexNoise", noise_dimensions="4D", Scale=0.12, Detail=2.0)
    swell.name = "Swell"
    nodes.link(tree, coords, swell.inputs["Vector"])
    bump = nodes.add(tree, "ShaderNodeBump", Strength=0.12, Distance=0.02)
    nodes.link(tree, nodes.math(tree, "ADD", ripples.outputs["Fac"],
                                nodes.math(tree, "MULTIPLY", swell.outputs["Fac"], 2.0)), bump.inputs["Height"])
    cycles = _engine(ctx) == "cycles"
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled", Roughness=0.025, IOR=1.333)
    bsdf.inputs["Base Color"].default_value = (0.75, 0.88, 0.86, 1.0) if cycles else (0.012, 0.035, 0.035, 1.0)
    bsdf.inputs["Transmission Weight"].default_value = 1.0 if cycles else 0.0
    nodes.link(tree, bump.outputs["Normal"], bsdf.inputs["Normal"])
    mat.use_transparent_shadow = True
    nodes.link(tree, nodes.hazed(tree, bsdf.outputs[0]), nodes.output(tree).inputs["Surface"])
    frames = [ctx.frame_start, ctx.frame_end]
    seconds = (ctx.frame_end - ctx.frame_start) / max(1.0, float(ctx.fps))
    for name, rate in (("Ripples", 0.35), ("Swell", 0.06)):
        index = list(tree.nodes[name].inputs).index(tree.nodes[name].inputs["W"])
        nodes.animate(tree, f'nodes["{name}"].inputs[{index}].default_value', 0, frames, [0.0, rate * seconds],
                      "LINEAR")
    return mat


def _water(ctx, params: dict, collection) -> list:
    """The lakes' and rivers' surfaces at their levels."""
    import math

    from .. import nodes
    from .landscape_terrain import BANK, _short

    material = _water_material(ctx)
    made = []
    for k, pool in enumerate(params.get("pools") or []):
        (cx, cy), (rx, ry), level = pool["centre"], pool["radii"], float(pool["level"])
        segments, rings = 128, 14
        verts = [(cx, cy, level)]
        for ring in range(1, rings + 1):
            r = (1.0 + BANK * 0.7 / _short(pool)) * ring / rings
            verts += [(cx + rx * r * math.cos(2 * math.pi * s / segments), cy + ry * r * math.sin(2 * math.pi * s /
                                                                                                    segments), level)
                      for s in range(segments)]
        faces = [(0, 1 + s, 1 + (s + 1) % segments) for s in range(segments)]
        for ring in range(rings - 1):
            a, b = 1 + ring * segments, 1 + (ring + 1) * segments
            faces += [(a + s, b + s, b + (s + 1) % segments, a + (s + 1) % segments) for s in range(segments)]
        obj = nodes.mesh_object(f"Lake {k + 1}", verts, faces, collection, smooth=True)
        obj.data.materials.append(material)
        made.append(obj.name)
    for k, river in enumerate(params.get("streams") or []):
        points, half, level = river["points"], float(river["half"]) * 1.6, float(river["level"])
        verts, faces = [], []
        for i, (x, y) in enumerate(points):
            a, b = points[max(0, i - 1)], points[min(len(points) - 1, i + 1)]
            dx, dy = b[0] - a[0], b[1] - a[1]
            norm = max(1e-6, math.hypot(dx, dy))
            nx, ny = -dy / norm, dx / norm
            verts += [(x + nx * half, y + ny * half, level), (x - nx * half, y - ny * half, level)]
            if i:
                faces.append((2 * i - 2, 2 * i - 1, 2 * i + 1, 2 * i))
        obj = nodes.mesh_object(f"River {k + 1}", verts, faces, collection, smooth=True)
        obj.data.materials.append(material)
        made.append(obj.name)
    return made


def build(ctx, params: dict) -> dict:
    import time

    from .. import nodes
    from . import landscape_flora
    from .landscape_terrain import height

    started = time.perf_counter()
    collection = nodes.collection("Landscape")
    ground = _ground(ctx, params, collection)
    made = [ground.name] + _water(ctx, params, collection)
    plants, flora = landscape_flora.scatter(ctx, params, collection, lambda x, y: height(x, y, params))
    made += plants
    route = params.get("route") or []
    if len(route) >= 2:
        ctx.paths.setdefault("track", [(float(x), float(y), 0.0) for x, y in route])
    else:
        ctx.paths.setdefault("track", [(float(x), 0.0, 0.0) for x in range(-300, 301, 2)])
    features = list(params.get("features") or ["meadow"])
    counts = flora.get("counts") or {}
    ctx.progress(f"landscape: {', '.join(features)}, {len(ground.data.vertices)} ground vertices, "
                 + ", ".join(f"{n['points']} {kind} ({n.get('seconds', 0)} s)" for kind, n in counts.items())
                 + f", {time.perf_counter() - started:.1f} s")
    return {"objects": made, "ground": ground.name, "kind": features[0], "flora": counts,
            "vertices": len(ground.data.vertices), "notes": flora.get("notes") or []}
