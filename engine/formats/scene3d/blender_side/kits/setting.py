"""
Setting: the place of a composed scene (the beach keeps its own kits).

    meadow      rolling grassland, flat where the action is, hills and a few trees far away
    road        the meadow with a two-lane country road along X (lane marks, verges), trees along it
    street      a city street: road, raised pavements, rows of buildings, street lights
    room        floor, four walls, ceiling, skirting, a window on the left wall and one on the back wall with
                frames and glass (the sky kit's world is the view), a lawn outside
    studio      a seamless backdrop (floor curving up into the back wall)
    space       nothing solid (the lighting kit draws the stars)
    underwater  a sandy sea floor with rocks and moving caustics, the water's surface seen from below

params: {"kind", "stage": {...}, "light", "time_of_day", "textures": {"floor_wood"|"wall"|"road"|...: pick},
         "windows": [{"wall": "left"|"back", "centre": [x, y, z], "size": [w, h]}]}
result: {"objects": [...], "ground": name, "kind": kind}; registers ctx.paths["track"] outdoors (people walk it)
"""

from __future__ import annotations

import math
import os

KIT = "setting"
ORDER = 10


def _bpy():
    import bpy

    return bpy


def _engine(ctx) -> str:
    return str((ctx.results.get("_render") or {}).get("engine", "eevee"))


def _mat(ctx, kind, color, shade=None, texture_key=""):
    from . import materials

    textures = ctx.results.get("_setting_textures") or {}
    texture = textures.get(texture_key) if texture_key else None
    root = os.path.join(ctx.assets_dir, "polyhaven") if ctx.assets_dir else ""
    if texture:
        shade = {**(shade or {}), "tile": 0.5}
    return materials.get(kind, color, shade, _engine(ctx), texture, root)


def _obj(name, mesh_data, collection, material=None, smooth=False):
    from .. import nodes

    obj = nodes.mesh_object(name, mesh_data[0], mesh_data[1], collection, smooth=smooth)
    if material is not None:
        obj.data.materials.append(material)
    return obj


# ---- outdoor ground -----------------------------------------------------------------------------------------------

def _terrain(x, y, seeds, flat_x=60.0, flat_y=40.0):
    """Ground height (numpy): flat where the action is, rolling further out, hills far away."""
    import numpy as np

    near = np.clip((np.maximum(np.abs(x) - flat_x, 0) + np.maximum(np.abs(y) - flat_y, 0)) / 80.0, 0.0, 1.0)
    near = near * near * (3 - 2 * near)
    rolling = (np.sin(x * 0.02 + seeds[0]) * 2.5 + np.sin(y * 0.031 + seeds[1]) * 2.0 +
               np.sin((x + y) * 0.05 + seeds[2]) * 0.8)
    far = np.clip((np.hypot(x, y) - 300.0) / 1200.0, 0.0, 1.0)
    hills = far * (40.0 + 25.0 * np.sin(x * 0.003 + seeds[3]) + 10 * np.sin(y * 0.004 + seeds[4]))
    return near * (2.0 + rolling) + hills


def _axis(fine, spans, far):
    from .beach import _axis as axis

    return axis(fine, spans, far)


def _ground(ctx, collection, name="Ground", flat_x=60.0, flat_y=40.0):
    from .. import nodes

    rng = ctx.rng("setting-ground")
    seeds = [rng.uniform(0, 6.283) for _ in range(6)]
    fine = {"preview": 3.0, "standard": 2.0, "high": 1.4}.get(ctx.quality, 2.0)
    xs = _axis(fine, [(-120.0, 120.0, 1.0), (-500.0, -120.0, 4.0), (120.0, 500.0, 4.0)],
               [-20000.0, -6000.0, -2000.0, -1000.0, 1000.0, 2000.0, 6000.0, 20000.0])
    ys = _axis(fine, [(-80.0, 120.0, 1.0), (-400.0, -80.0, 5.0), (120.0, 500.0, 4.0)],
               [-6000.0, -2000.0, -900.0, 900.0, 2000.0, 6000.0, 20000.0])
    ground = nodes.grid_object(name, xs, ys, lambda x, y: _terrain(x, y, seeds, flat_x, flat_y), collection)
    ground.data.materials.append(_mat(ctx, "grass", (0.09, 0.2, 0.04)))
    nodes.tag_ground(ground)
    return ground, seeds


def _scatter_trees(ctx, collection, rects, count, seeds, avoid=None):
    """A few trees on the ground far from the action (shared meshes, a seeded spread)."""
    from . import materials
    from .lib_registry import build_parts

    bpy = _bpy()
    rng = ctx.rng("setting-trees")
    kinds = []
    for variant, (key, size) in enumerate((("tree", (6.0, 6.0, 8.0)), ("tree", (5.0, 5.0, 6.5)),
                                           ("pine", (3.5, 3.5, 9.0)))):
        meshes = []
        for part in build_parts(key, size, (0.07, 0.2, 0.04), "leaf", ctx.seed + variant):
            mesh = bpy.data.meshes.new(f"far {key}.{part.name}")
            mesh.from_pydata(part.mesh[0], [], [tuple(f) for f in part.mesh[1]])
            mesh.update()
            mesh.shade_smooth()
            mesh.materials.append(materials.get(part.material, part.color, part.shade, _engine(ctx)))
            meshes.append((part, mesh))
        kinds.append(meshes)
    made = []
    for k in range(count):
        x0, y0, x1, y1 = rects[k % len(rects)]
        x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        if avoid and avoid(x, y):
            continue
        z = float(_terrain(_np(x), _np(y), seeds))
        scale = rng.uniform(0.8, 1.25)
        for part, mesh in kinds[k % len(kinds)]:
            obj = bpy.data.objects.new(f"Far tree {k}.{part.name}", mesh)
            collection.objects.link(obj)
            obj.location = (x, y, z - 0.1)
            obj.scale = (scale,) * 3
            obj.rotation_euler[2] = rng.uniform(0, 6.283)
            if part.subsurf and ctx.quality != "preview":
                sub = obj.modifiers.new("Subdivision", "SUBSURF")
                sub.levels, sub.render_levels = 0, 1
            made.append(obj.name)
    return made


def _np(value):
    import numpy as np

    return np.asarray(value, dtype=float)


def _meadow(ctx, params, collection):
    ground, seeds = _ground(ctx, collection)
    made = [ground.name]
    made += _scatter_trees(ctx, collection, [(-120, 35, 120, 160), (-200, 60, -60, 200), (60, 60, 200, 200)],
                           26, seeds)
    ctx.paths.setdefault("track", [(float(x), 0.0, 0.0) for x in range(-300, 301, 2)])
    return made, ground.name


def _road_strip(ctx, collection, width, half_len=600.0, name="Road"):
    from .. import nodes
    from .meshes import box

    bpy = _bpy()
    mat, tree = nodes.material("Asphalt")
    texture = (ctx.results.get("_setting_textures") or {}).get("road")
    if texture:
        mat = _mat(ctx, "stone", (0.06, 0.06, 0.065), {"rough": 0.9}, "road")
    else:
        coords = nodes.add(tree, "ShaderNodeTexCoord")
        noise = nodes.add(tree, "ShaderNodeTexNoise", Scale=40.0, Detail=8.0)
        nodes.link(tree, coords.outputs["Object"], noise)
        sep = nodes.add(tree, "ShaderNodeSeparateXYZ")
        nodes.link(tree, coords.outputs["Object"], sep)
        dash = nodes.math(tree, "LESS_THAN", nodes.math(tree, "FRACT", nodes.math(tree, "DIVIDE", sep.outputs["X"],
                                                                                    9.0)), 0.45)
        centre = nodes.math(tree, "LESS_THAN", nodes.math(tree, "ABSOLUTE", sep.outputs["Y"]), 0.07)
        edge = nodes.math(tree, "LESS_THAN", nodes.math(tree, "ABSOLUTE", nodes.math(
            tree, "SUBTRACT", nodes.math(tree, "ABSOLUTE", sep.outputs["Y"]), width / 2 - 0.25)), 0.07)
        paint = nodes.math(tree, "MAXIMUM", nodes.math(tree, "MULTIPLY", dash, centre), edge)
        base = nodes.mix_color(tree, noise.outputs["Fac"], (0.035, 0.035, 0.038, 1.0), (0.09, 0.09, 0.095, 1.0))
        color = nodes.mix_color(tree, paint, base, (0.75, 0.75, 0.72, 1.0))
        bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled")
        nodes.link(tree, color, bsdf.inputs["Base Color"])
        nodes.link(tree, nodes.math(tree, "SUBTRACT", 0.85, nodes.math(tree, "MULTIPLY", paint, 0.3)),
                   bsdf.inputs["Roughness"])
        bump = nodes.add(tree, "ShaderNodeBump", Strength=0.3, Distance=0.005)
        nodes.link(tree, noise.outputs["Fac"], bump.inputs["Height"])
        nodes.link(tree, bump.outputs["Normal"], bsdf.inputs["Normal"])
        nodes.link(tree, nodes.hazed(tree, bsdf.outputs[0]), nodes.output(tree).inputs["Surface"])
    # a dense strip so it follows nothing but the flat near ground (z 0.02)
    road = _obj(name, box(2 * half_len, width, 0.04, (0, 0, 0.0)), collection, mat)
    nodes.tag_ground(road)
    del bpy
    return road


def _road(ctx, params, collection):
    ground, seeds = _ground(ctx, collection, flat_x=700.0, flat_y=30.0)
    road = _road_strip(ctx, collection, 7.0)
    made = [ground.name, road.name]
    made += _scatter_trees(ctx, collection, [(-150, 9, 150, 30), (-150, 40, 150, 160), (-150, -60, 150, -25)], 40,
                           seeds, avoid=lambda x, y: abs(y) < 7)
    ctx.paths.setdefault("track", [(float(x), 5.0, 0.0) for x in range(-300, 301, 2)])
    return made, road.name


def _street(ctx, params, collection):
    from . import materials
    from .. import nodes
    from .meshes import box, merge

    bpy = _bpy()
    ground, seeds = _ground(ctx, collection, flat_x=700.0, flat_y=120.0)
    road = _road_strip(ctx, collection, 8.0)
    pavement = merge(box(1200.0, 3.2, 0.15, (0, 5.6, 0.075)), box(1200.0, 3.2, 0.15, (0, -5.6, 0.075)))
    kerb_mat = _mat(ctx, "stone", (0.32, 0.31, 0.29), {"rough": 0.9}, "pavement")
    walk = _obj("Pavement", pavement, collection, kerb_mat)
    nodes.tag_ground(walk)
    made = [ground.name, road.name, walk.name]
    rng = ctx.rng("street-buildings")
    blocks = {}
    # a row of buildings beyond the far pavement; the near side stays open (the camera stands there)
    for side, y0 in ((1, 7.6),):
        x = -160.0
        while x < 160.0:
            width = rng.uniform(9.0, 18.0)
            depth = rng.uniform(10.0, 16.0)
            height = rng.uniform(9.0, 34.0)
            tone = rng.choice([(0.45, 0.38, 0.3), (0.55, 0.5, 0.44), (0.35, 0.22, 0.16), (0.6, 0.58, 0.55)])
            blocks.setdefault(tone, []).append(box(width - 0.3, depth, height, (x + width / 2, side * (y0 + depth / 2),
                                                                                 height / 2)))
            x += width
    for index, (tone, meshes) in enumerate(sorted(blocks.items())):
        obj = _obj(f"Buildings {index}", merge(*meshes), collection,
                   materials.get("facade", tone, {}, _engine(ctx)))
        made.append(obj.name)
    night = params.get("light") in ("night", "lamp") or params.get("time_of_day") == "night"
    from .lib_registry import build_parts

    parts = build_parts("streetlight", (1.2, 0.4, 6.0), (0.05, 0.05, 0.05), "metal", ctx.seed)
    meshes = []
    for part in parts:
        mesh = bpy.data.meshes.new(f"streetlight.{part.name}")
        mesh.from_pydata(part.mesh[0], [], [tuple(f) for f in part.mesh[1]])
        mesh.update()
        shade = dict(part.shade)
        if part.role == "bulb" and not night:
            shade["strength"] = 0.5
        mesh.materials.append(materials.get(part.material, part.color, shade, _engine(ctx)))
        meshes.append((part, mesh))
    for k, x in enumerate(range(-90, 91, 18)):
        for side in (1, -1):
            for part, mesh in meshes:
                obj = bpy.data.objects.new(f"Street light {k}{side}.{part.name}", mesh)
                collection.objects.link(obj)
                obj.location = (x + (9 if side < 0 else 0), side * 4.4, 0.15)
                obj.rotation_euler[2] = -math.pi / 2 * side
            if night:
                data = bpy.data.lights.new(f"Street lamp {k}{side}", "SPOT")
                data.energy, data.spot_size, data.spot_blend = 1500.0, math.radians(120), 0.6
                data.color = (1.0, 0.8, 0.55)
                lamp = bpy.data.objects.new(f"Street lamp {k}{side}", data)
                collection.objects.link(lamp)
                lamp.location = (x + (9 if side < 0 else 0), side * 4.4 - side * 0.5, 5.8)
                made.append(lamp.name)
    ctx.paths.setdefault("track", [(float(x), 5.4, 0.15) for x in range(-300, 301, 2)])
    del seeds
    return made, road.name


# ---- interiors ----------------------------------------------------------------------------------------------------

def _wall_with_holes(axis_len, height, thickness, holes, along_x: bool, at: float):
    """A wall as boxes around rectangular holes [(centre_along, centre_z, w, h)]."""
    from .meshes import box, merge

    pieces = []
    cuts = sorted(holes)
    edges = [-axis_len / 2]
    for c, _z, w, _h in cuts:
        edges += [c - w / 2, c + w / 2]
    edges.append(axis_len / 2)
    for k in range(0, len(edges), 2):
        a, b = edges[k], edges[k + 1]
        if b - a > 1e-4:
            pieces.append(((a + b) / 2, height / 2, b - a, height))
    for c, z, w, h in cuts:
        below = z - h / 2
        above = height - (z + h / 2)
        if below > 0:
            pieces.append((c, below / 2, w, below))
        if above > 0:
            pieces.append((c, z + h / 2 + above / 2, w, above))
    meshes = []
    for c, z, length, h in pieces:
        if along_x:
            meshes.append(box(length, thickness, h, (c, at, z)))
        else:
            meshes.append(box(thickness, length, h, (at, c, z)))
    return merge(*meshes)


def _room(ctx, params, collection):
    from . import materials
    from .. import nodes
    from .meshes import box, merge

    stage = params.get("stage") or {}
    x0, y0, x1, y1 = stage.get("walls") or (-2.5, -2.1, 2.5, 2.1)
    height = float(stage.get("ceiling") or 2.7)
    t = 0.12
    width, depth = x1 - x0, y1 - y0
    windows = params.get("windows") or []
    back_holes = [(w["centre"][0] - (x0 + x1) / 2, w["centre"][2], w["size"][0], w["size"][1]) for w in windows
                  if w["wall"] == "back"]
    left_holes = [(w["centre"][1] - (y0 + y1) / 2, w["centre"][2], w["size"][0], w["size"][1]) for w in windows
                  if w["wall"] == "left"]
    wall_mat = _mat(ctx, "plaster", (0.62, 0.58, 0.52), None, "wall")
    floor_tex = (ctx.results.get("_setting_textures") or {}).get("floor_wood")
    floor_mat = _mat(ctx, "wood", (0.32, 0.17, 0.08), {"tile": 0.5} if floor_tex else None, "floor_wood")
    if not floor_tex:
        floor_mat = _planks(ctx)
    made = []
    floor = _obj("Floor", box(width + 2 * t, depth + 2 * t, 0.05, ((x0 + x1) / 2, (y0 + y1) / 2, -0.025)),
                 collection, floor_mat)
    nodes.tag_ground(floor)
    ceiling = _obj("Ceiling", box(width + 2 * t, depth + 2 * t, 0.06, ((x0 + x1) / 2, (y0 + y1) / 2, height + 0.03)),
                   collection, materials.get("plaster", (0.75, 0.74, 0.72), None, _engine(ctx)))
    walls = merge(
        _wall_with_holes(width + 2 * t, height, t, back_holes, True, y1 + t / 2),
        _wall_with_holes(width + 2 * t, height, t, [], True, y0 - t / 2),
        _wall_with_holes(depth, height, t, left_holes, False, x0 - t / 2),
        _wall_with_holes(depth, height, t, [], False, x1 + t / 2))
    wall = _obj("Walls", _recentre_walls(walls, x0, y0, x1, y1, t), collection, wall_mat)
    skirting = merge(box(width, 0.015, 0.09, ((x0 + x1) / 2, y1 - 0.0075, 0.045)),
                     box(width, 0.015, 0.09, ((x0 + x1) / 2, y0 + 0.0075, 0.045)),
                     box(0.015, depth, 0.09, (x0 + 0.0075, (y0 + y1) / 2, 0.045)),
                     box(0.015, depth, 0.09, (x1 - 0.0075, (y0 + y1) / 2, 0.045)))
    skirt = _obj("Skirting", skirting, collection, materials.get("paint", (0.8, 0.79, 0.76), None, _engine(ctx)))
    made += [floor.name, ceiling.name, wall.name, skirt.name]
    frame_mat = materials.get("paint", (0.85, 0.85, 0.83), None, _engine(ctx))
    pane_mat = _pane(ctx)
    for index, window in enumerate(windows):
        cx, cy, cz = window["centre"]
        w, h = window["size"]
        bar = 0.05
        if window["wall"] == "back":
            frame = merge(box(w, t, bar, (cx, cy + t / 2, cz - h / 2 + bar / 2)),
                          box(w, t, bar, (cx, cy + t / 2, cz + h / 2 - bar / 2)),
                          box(bar, t, h, (cx - w / 2 + bar / 2, cy + t / 2, cz)),
                          box(bar, t, h, (cx + w / 2 - bar / 2, cy + t / 2, cz)),
                          box(bar * 0.6, t * 0.5, h, (cx, cy + t / 2, cz)),
                          box(w + 0.1, 0.2, 0.04, (cx, cy - 0.06, cz - h / 2 - 0.02)))
            pane = box(w - 2 * bar, 0.008, h - 2 * bar, (cx, cy + t / 2, cz))
        else:
            frame = merge(box(t, w, bar, (cx - t / 2, cy, cz - h / 2 + bar / 2)),
                          box(t, w, bar, (cx - t / 2, cy, cz + h / 2 - bar / 2)),
                          box(t, bar, h, (cx - t / 2, cy - w / 2 + bar / 2, cz)),
                          box(t, bar, h, (cx - t / 2, cy + w / 2 - bar / 2, cz)),
                          box(t * 0.5, bar * 0.6, h, (cx - t / 2, cy, cz)),
                          box(0.2, w + 0.1, 0.04, (cx + 0.06, cy, cz - h / 2 - 0.02)))
            pane = box(0.008, w - 2 * bar, h - 2 * bar, (cx - t / 2, cy, cz))
        made.append(_obj(f"Window frame {index}", frame, collection, frame_mat).name)
        made.append(_obj(f"Window pane {index}", pane, collection, pane_mat).name)
    outside = _obj("Lawn outside", box(400.0, 400.0, 0.1, (0, 0, -0.35)), collection,
                   materials.get("grass", (0.08, 0.2, 0.04), None, _engine(ctx)))
    made.append(outside.name)
    from .room_decor import curtains

    made += curtains(ctx, params, collection, (x0, y0, x1, y1))          # a dressed room's curtains
    return made, floor.name


def _recentre_walls(walls, x0, y0, x1, y1, t):
    """The wall pieces were laid out around the room's centre line; move them to the room's centre."""
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    verts = []
    for x, y, z in walls[0]:
        on_x_wall = abs(y - (y1 + t / 2)) < 1e-6 or abs(y - (y0 - t / 2)) < 1e-6
        verts.append((x + cx, y, z) if on_x_wall else (x, y + cy, z))
    return verts, walls[1]


def _planks(ctx):
    from .. import nodes

    mat, tree = nodes.material("Floor planks")
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    bricks = nodes.add(tree, "ShaderNodeTexBrick", {"Mortar Size": 0.004, "Brick Width": 1.2, "Row Height": 0.16},
                       Scale=1.0, offset=0.37, offset_frequency=1)
    bricks.inputs["Color1"].default_value = (0.36, 0.19, 0.08, 1.0)
    bricks.inputs["Color2"].default_value = (0.26, 0.13, 0.055, 1.0)
    bricks.inputs["Mortar"].default_value = (0.08, 0.04, 0.02, 1.0)
    nodes.link(tree, coords.outputs["Object"], bricks.inputs["Vector"])
    grain = nodes.add(tree, "ShaderNodeTexWave", wave_type="BANDS", bands_direction="Y", Scale=6.0, Distortion=9.0,
                      Detail=4.0)
    nodes.link(tree, coords.outputs["Object"], grain.inputs["Vector"])
    color = nodes.mix_color(tree, nodes.math(tree, "MULTIPLY", grain.outputs["Fac"], 0.35), bricks.outputs["Color"],
                            (0.12, 0.06, 0.03, 1.0))
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled", Roughness=0.32)
    bsdf.inputs["Coat Weight"].default_value = 0.35
    nodes.link(tree, color, bsdf.inputs["Base Color"])
    bump = nodes.add(tree, "ShaderNodeBump", Strength=0.4, Distance=0.002)
    nodes.link(tree, nodes.math(tree, "SUBTRACT", 1.0, bricks.outputs["Fac"]), bump.inputs["Height"])
    nodes.link(tree, bump.outputs["Normal"], bsdf.inputs["Normal"])
    nodes.link(tree, nodes.hazed(tree, bsdf.outputs[0]), nodes.output(tree).inputs["Surface"])
    return mat


def _pane(ctx):
    from .. import nodes

    mat, tree = nodes.material("Window pane")
    glass = nodes.add(tree, "ShaderNodeBsdfGlossy", Roughness=0.0)
    glass.inputs["Color"].default_value = (0.9, 0.95, 0.95, 1.0)
    clear = nodes.add(tree, "ShaderNodeBsdfTransparent")
    fresnel = nodes.add(tree, "ShaderNodeLayerWeight", Blend=0.1)
    mix = nodes.add(tree, "ShaderNodeMixShader")
    nodes.link(tree, nodes.math(tree, "ADD", fresnel.outputs["Fresnel"], 0.04), mix.inputs[0])
    nodes.link(tree, clear.outputs[0], mix.inputs[1])
    nodes.link(tree, glass.outputs[0], mix.inputs[2])
    nodes.link(tree, mix.outputs[0], nodes.output(tree).inputs["Surface"])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    mat.use_transparent_shadow = True
    return mat


def _studio(ctx, params, collection):
    from . import materials
    from .. import nodes
    from .meshes import side_prism

    profile = [(-6.0, 0.0), (3.0, 0.0)]
    radius = 1.6
    for k in range(1, 9):
        a = math.pi / 2 * k / 8
        profile.append((3.0 + radius * math.sin(a), radius - radius * math.cos(a)))
    profile += [(3.0 + radius, 8.0), (3.0 + radius + 0.1, 8.0), (3.0 + radius + 0.1, -0.1), (-6.0, -0.1)]
    # profile is (y, z): build in the XZ plane then turn so it runs along Y
    verts, faces = side_prism([(y, z) for y, z in profile], -8.0, 8.0)
    verts = [(-yy, xx, zz) for xx, yy, zz in verts]
    backdrop = nodes.mesh_object("Backdrop", verts, [tuple(reversed(f)) for f in faces], collection, smooth=True)
    backdrop.data.materials.append(materials.get("plaster", (0.5, 0.5, 0.52), None, _engine(ctx)))
    nodes.tag_ground(backdrop)
    return [backdrop.name], backdrop.name


def _underwater(ctx, params, collection):
    from .. import nodes
    from .meshes import box

    rng = ctx.rng("seabed")
    seeds = [rng.uniform(0, 6.283) for _ in range(4)]

    def height(x, y):
        import numpy as np

        return (0.25 * np.sin(x * 0.4 + seeds[0]) * np.sin(y * 0.33 + seeds[1]) + 0.6 * np.sin(x * 0.07 + seeds[2])
                + 0.5 * np.sin(y * 0.09 + seeds[3])) * np.clip((np.hypot(x, y) - 6.0) / 20.0, 0.0, 1.0) \
            + 0.05 * np.sin(x * 3.1) * np.sin(y * 2.7)

    xs = [x * 0.5 for x in range(-120, 121)]
    ys = [y * 0.5 for y in range(-60, 161)]
    bed = nodes.grid_object("Sea floor", xs, ys, height, collection)
    bed.data.materials.append(_caustic_sand(ctx))
    nodes.tag_ground(bed)
    surface = _obj("Water surface", box(400.0, 400.0, 0.02, (0, 0, 8.0)), collection, _surface_from_below(ctx))
    rocks = _scatter_rocks(ctx, collection)
    return [bed.name, surface.name] + rocks, bed.name


def _scatter_rocks(ctx, collection):
    from . import materials
    from .lib_registry import build_parts

    bpy = _bpy()
    rng = ctx.rng("seabed-rocks")
    made = []
    for k in range(14):
        size = (rng.uniform(0.6, 2.5), rng.uniform(0.5, 2.0), rng.uniform(0.3, 1.2))
        x, y = rng.uniform(-25, 25), rng.uniform(4, 40)
        if abs(x) < 7 and y < 10:
            continue
        for part in build_parts("rock", size, (0.25, 0.24, 0.2), "stone", ctx.seed + k):
            mesh = bpy.data.meshes.new(f"seabed rock {k}")
            mesh.from_pydata(part.mesh[0], [], [tuple(f) for f in part.mesh[1]])
            mesh.update()
            mesh.shade_smooth()
            mesh.materials.append(materials.get("stone", (0.22, 0.24, 0.2), {"rough": 0.9}, _engine(ctx)))
            obj = bpy.data.objects.new(f"Seabed rock {k}", mesh)
            collection.objects.link(obj)
            obj.location = (x, y, -0.15)
            made.append(obj.name)
    return made


def _caustic_sand(ctx):
    from .. import nodes

    mat, tree = nodes.material("Sea floor sand")
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    time_node = nodes.add(tree, "ShaderNodeValue")
    time_node.name = "Time"
    cells = nodes.add(tree, "ShaderNodeTexVoronoi", voronoi_dimensions="4D", feature="SMOOTH_F1", Scale=0.9)
    nodes.link(tree, coords.outputs["Object"], cells.inputs["Vector"])
    nodes.link(tree, nodes.math(tree, "MULTIPLY", time_node.outputs[0], 0.35), cells.inputs["W"])
    edge = nodes.math(tree, "POWER", nodes.math(tree, "SUBTRACT", 1.0, nodes.math(tree, "MULTIPLY",
                                                                               cells.outputs["Distance"], 1.6),
                                                clamp=True), 6.0)
    sand = nodes.add(tree, "ShaderNodeTexNoise", Scale=3.0, Detail=6.0)
    nodes.link(tree, coords.outputs["Object"], sand)
    base = nodes.mix_color(tree, sand.outputs["Fac"], (0.32, 0.29, 0.2, 1.0), (0.5, 0.46, 0.33, 1.0))
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled", Roughness=0.95)
    nodes.link(tree, base, bsdf.inputs["Base Color"])
    glow = nodes.add(tree, "ShaderNodeEmission")
    glow.inputs["Color"].default_value = (0.75, 0.95, 1.0, 1.0)
    nodes.link(tree, nodes.math(tree, "MULTIPLY", edge, 1.6), glow.inputs["Strength"])
    add = nodes.add(tree, "ShaderNodeAddShader")
    nodes.link(tree, bsdf.outputs[0], add.inputs[0])
    nodes.link(tree, glow.outputs[0], add.inputs[1])
    nodes.link(tree, nodes.hazed(tree, add.outputs[0]), nodes.output(tree).inputs["Surface"])
    first, last = ctx.frame_start, ctx.frame_end
    nodes.animate(tree, 'nodes["Time"].outputs[0].default_value', 0, [first, last],
                  [0.0, (last - first) / float(ctx.fps)], interpolation="LINEAR")
    return mat


def _surface_from_below(ctx):
    from .. import nodes

    mat, tree = nodes.material("Water surface below")
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    noise = nodes.add(tree, "ShaderNodeTexNoise", Scale=0.6, Detail=4.0)
    nodes.link(tree, coords.outputs["Object"], noise)
    glow = nodes.add(tree, "ShaderNodeEmission")
    color = nodes.mix_color(tree, noise.outputs["Fac"], (0.2, 0.55, 0.65, 1.0), (0.7, 0.95, 1.0, 1.0))
    nodes.link(tree, color, glow.inputs["Color"])
    glow.inputs["Strength"].default_value = 1.2
    nodes.link(tree, nodes.hazed(tree, glow.outputs[0]), nodes.output(tree).inputs["Surface"])
    return mat


def _space(ctx, params, collection):
    return [], ""


BUILDERS = {"meadow": _meadow, "road": _road, "street": _street, "room": _room, "studio": _studio,
            "space": _space, "underwater": _underwater}


def build(ctx, params: dict) -> dict:
    from .. import nodes

    kind = str(params.get("kind") or "meadow")
    ctx.results["_setting_textures"] = dict(params.get("textures") or {})
    collection = nodes.collection("Setting")
    made, ground = BUILDERS.get(kind, _meadow)(ctx, params, collection)
    ctx.progress(f"setting: {kind}, {len(made)} objects")
    return {"objects": made, "ground": ground, "kind": kind}
