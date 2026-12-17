"""
Objects: every object of a composed scene, where the layout put it, moving as its motion says (the composer's kit).

Each object is a root Empty (its place, its turn, its motion) with its parts as children: the procedural builder's
parts (lib_registry.build_parts, exact size, shared meshes between identical objects) or an installed CC0 model
(glTF, imported once, fitted to the size the layout placed). Parts that move (tails, fins, wings, legs, wheels) are
keyed from compose_motion.part_angles; a "bulb" part gets a point light of the object's watts; a candle flickers.
On uneven ground (the beach) heights come from ray casts onto the tagged ground, every frame for what moves.

params: {"stage": {...}, "objects": [{"id", "key", "size", "location", "yaw", "color", "material", "relation",
         "support", "snap", "forward_deg", "source": "procedural|asset|snippet", "asset": {...}, "inner": {...},
         "water", "light", "motion": {...}}], "seconds", "textures": {kind: pick}, "snippets": {}}
result: {"objects": [names], "tracks": {id: [centre per frame]}, "boxes": {id: [x0, y0, z0, x1, y1, z1]},
         "notes": [...], "lights": n, "parts": n, "timings": {...}}

"snippet" objects (a later step: the model's own Blender code, checked on a preview) are not run today: a primitive
stands in, with a note.
"""

from __future__ import annotations

import math
import os
import time

KIT = "objects"
ORDER = 35

IN_PLACE = ("sway", "bob", "rotate", "idle")
CENTRE_PIVOT = ("swim", "fly", "orbit")                 # these turn about their middle, the rest about their base


def _bpy():
    import bpy

    return bpy


def _mesh_data(name: str, part):
    bpy = _bpy()
    mesh = bpy.data.meshes.new(name)
    px, py, pz = part.pivot
    mesh.from_pydata([(x - px, y - py, z - pz) for x, y, z in part.mesh[0]], [], [tuple(f) for f in part.mesh[1]])
    mesh.update()
    if part.smooth:
        mesh.shade_smooth()
        if hasattr(mesh, "set_sharp_from_angle"):
            mesh.set_sharp_from_angle(angle=math.radians(50.0))
    else:
        mesh.shade_flat()
    return mesh


def _finish(obj, part, quality: str) -> None:
    if part.bevel > 0:
        bevel = obj.modifiers.new("Bevel", "BEVEL")
        bevel.width = float(part.bevel)
        bevel.segments = 2 if quality != "preview" else 1
        bevel.limit_method = "ANGLE"
        bevel.harden_normals = False
    if part.subsurf > 0:
        sub = obj.modifiers.new("Subdivision", "SUBSURF")
        sub.levels = 0
        sub.render_levels = part.subsurf + (1 if quality == "high" else 0)


def _ground(ctx):
    from .camera import Ground

    if "_ground" not in ctx.results:
        ctx.results["_ground"] = {"probe": Ground(extra_margin=0.0)}
    return ctx.results["_ground"]["probe"]


def _key_root(root, track, frames: list[int], root_offset: float, yaw0: float, snap_heights=None) -> None:
    """The root keyed along the track (centres): root_offset puts a base-pivot root under the centre."""
    from .. import nodes

    xs = [p[0] for p in track.positions]
    ys = [p[1] for p in track.positions]
    zs = [p[2] + root_offset for p in track.positions]
    if snap_heights is not None:
        zs = [h for h in snap_heights]
    for axis, values in enumerate((xs, ys, zs)):
        if max(values) - min(values) > 1e-6:
            nodes.animate(root, "location", axis, frames, values, "LINEAR")
        else:
            root.location[axis] = values[0]
    for axis, values in ((0, track.roll), (1, track.pitch), (2, track.yaw)):
        if values is None:
            continue
        if axis == 2:
            values = list(values)
        if max(values) - min(values) > 1e-6:
            nodes.animate(root, "rotation_euler", axis, frames, values, "LINEAR")
        else:
            root.rotation_euler[axis] = values[0]
    if track.yaw is None:
        root.rotation_euler[2] = yaw0


def _procedural(ctx, item: dict, cache: dict, collection, root, base_offset: float, notes: list) -> list:
    from . import materials
    from .lib_registry import build_parts

    bpy = _bpy()
    engine = str((ctx.results.get("_render") or {}).get("engine", "eevee"))
    key = item["key"] if item.get("source") != "snippet" else "primitive"
    size = tuple(item["size"])
    inner = None
    if item.get("inner"):
        lx, ly, lz = item["location"]
        region = dict(item["inner"])
        if "centre" in region and len(region["centre"]) == 3:
            region["centre"] = [region["centre"][0] - lx, region["centre"][1] - ly, region["centre"][2] - lz]
        inner = region
    variant = sum(ord(c) for c in item["id"]) % 3 if key in ("tree", "bush", "rock", "plant", "pine", "cloud") else 0
    cache_key = (key, size, tuple(item["color"]), item.get("material"), variant)
    if cache_key not in cache:
        parts = build_parts(key, size, item["color"], item.get("material", ""), ctx.seed + variant, inner=inner,
                            water=float(item.get("water") or 0.0))
        textures = ctx.results.get("_textures") or {}
        root_dir = ctx.results.get("_assets_root", "")
        made = []
        for part in parts:
            mesh = _mesh_data(f"{key}.{part.name}", part)
            material = part.material
            texture = textures.get(material) if material in ("wood", "stone", "fabric", "metal") else None
            mesh.materials.append(materials.get(material, part.color, part.shade, engine, texture, root_dir))
            made.append((part, mesh))
        cache[cache_key] = made
    objects = []
    for part, mesh in cache[cache_key]:
        obj = bpy.data.objects.new(f"{item['id']}.{part.name}", mesh)
        collection.objects.link(obj)
        obj.parent = root
        obj.location = (part.pivot[0], part.pivot[1], part.pivot[2] + base_offset)
        _finish(obj, part, ctx.quality)
        objects.append((part, obj))
    return objects


def _asset_template(ctx, asset: dict, templates: dict, notes: list):
    """The imported model's mesh objects (hidden templates) and their joint bounds; None when it cannot be read."""
    bpy = _bpy()
    ident = asset.get("id", "")
    if ident in templates:
        return templates[ident]
    root = os.path.join(ctx.assets_dir or "", asset.get("pack", "polyhaven"))
    path = os.path.join(root, (asset.get("files") or {}).get("gltf", ""))
    if not ctx.assets_dir or not os.path.isfile(path):
        notes.append(f"asset {ident} is not installed here: built procedurally")
        templates[ident] = None
        return None
    before = set(bpy.data.objects)
    try:
        bpy.ops.import_scene.gltf(filepath=path)
    except RuntimeError as error:
        notes.append(f"asset {ident} could not be imported ({str(error)[:80]}): built procedurally")
        templates[ident] = None
        return None
    from mathutils import Vector

    new = [o for o in bpy.data.objects if o not in before]
    bpy.context.view_layer.update()
    meshes = [o for o in new if o.type == "MESH"]
    if not meshes:
        templates[ident] = None
        return None
    corners = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    hidden = bpy.data.collections.get("Asset templates") or bpy.data.collections.new("Asset templates")
    for obj in new:
        for owner in list(obj.users_collection):
            owner.objects.unlink(obj)
        hidden.objects.link(obj)
        obj.hide_render = True
        obj.hide_viewport = True
    templates[ident] = {"meshes": meshes, "low": low, "high": high,
                        "world": {o.name: o.matrix_world.copy() for o in meshes}}
    return templates[ident]


def _asset(ctx, item: dict, templates: dict, collection, root, base_offset: float, notes: list) -> list | None:
    from mathutils import Matrix, Vector

    template = _asset_template(ctx, item["asset"], templates, notes)
    if template is None:
        return None
    low, high = template["low"], template["high"]
    extent = high - low
    w, d, h = item["size"]
    turn = Matrix.Identity(4)
    if (extent.x >= extent.y) != (w >= d) and abs(extent.x - extent.y) > 0.05 * max(extent.x, extent.y):
        turn = Matrix.Rotation(math.radians(90.0), 4, "Z")
        extent = Vector((extent.y, extent.x, extent.z))
    scale = min(w / max(1e-6, extent.x), d / max(1e-6, extent.y), h / max(1e-6, extent.z))
    centre = (low + high) / 2
    to_origin = Matrix.Translation(Vector((-centre.x, -centre.y, -low.z)))
    fit = Matrix.Translation(Vector((0.0, 0.0, base_offset))) @ Matrix.Scale(scale, 4) @ turn @ to_origin
    objects = []
    for source in template["meshes"]:
        copy = source.copy()
        collection.objects.link(copy)
        copy.hide_render = False
        copy.hide_viewport = False
        copy.parent = root
        copy.matrix_parent_inverse = Matrix.Identity(4)
        copy.matrix_basis = fit @ template["world"][source.name]
        objects.append((None, copy))
    return objects


def _bulb_light(item: dict, part, root, collection, base_offset: float):
    bpy = _bpy()
    watts = float(item.get("light") or 0.0)
    if watts <= 0:
        return None
    xs, ys, zs = zip(*part.mesh[0])
    centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2 + base_offset)
    data = bpy.data.lights.new(f"{item['id']} light", "POINT")
    data.energy = watts
    data.color = (1.0, 0.78, 0.52) if item["key"] != "streetlight" else (1.0, 0.85, 0.65)
    data.shadow_soft_size = max(0.01, min(0.08, (max(xs) - min(xs)) / 2))
    light = bpy.data.objects.new(f"{item['id']} light", data)
    collection.objects.link(light)
    light.parent = root
    light.location = centre
    return light


def build(ctx, params: dict) -> dict:
    from . import materials
    from .compose_motion import Track, flicker, part_angles, track
    from .. import nodes

    started = time.perf_counter()
    bpy = _bpy()
    materials.reset()
    notes: list[str] = []
    timings: dict[str, float] = {}
    if ctx.assets_dir:
        ctx.results["_assets_root"] = os.path.join(ctx.assets_dir, "polyhaven")
    ctx.results["_textures"] = dict(params.get("textures") or {})
    collection = nodes.collection("Objects")
    frames = list(range(ctx.frame_start, ctx.frame_end + 1))
    fps = float(ctx.fps)
    cache: dict = {}
    templates: dict = {}
    made, tracks, boxes, still = [], {}, {}, []
    lights = parts_count = 0
    for item in params.get("objects") or []:
        t0 = time.perf_counter()
        motion = item.get("motion") or {}
        kind = motion.get("kind", "")
        w, d, h = item["size"]
        centre_pivot = kind in CENTRE_PIVOT
        base_offset = -h / 2 if centre_pivot else 0.0
        root = bpy.data.objects.new(item["id"], None)
        root.empty_display_size = max(0.05, max(w, d, h) / 2)
        collection.objects.link(root)
        x, y, z = item["location"]
        root.location = (x, y, z + (h / 2 if centre_pivot else 0.0))
        root.rotation_mode = "XYZ"
        root.rotation_euler = (0.0, 0.0, math.radians(float(item.get("yaw") or 0.0)))
        if item.get("source") == "snippet":
            notes.append(f"{item['id']}: custom Blender code is not enabled yet: a simple shape stands in")
        children = None
        if item.get("source") == "asset" and item.get("asset"):
            children = _asset(ctx, item, templates, collection, root, base_offset, notes)
        if children is None:
            children = _procedural(ctx, item, cache, collection, root, base_offset, notes)
        made.append(root.name)
        made += [obj.name for _p, obj in children]
        parts_count += len(children)
        for part, _obj in children:
            if part is not None and part.role == "bulb":
                light = _bulb_light(item, part, root, collection, base_offset)
                if light is not None:
                    lights += 1
                    made.append(light.name)
        if motion:
            moved = track(motion, len(frames), fps, float(item.get("yaw") or 0.0))
        else:
            moved = Track(positions=[(x, y, z + h / 2)] * len(frames), speed=[0.0] * len(frames),
                          travelled=[0.0] * len(frames))
        snap = None
        if item.get("snap") or motion.get("snap"):
            ground = _ground(ctx)
            heights = [ground.height(p[0], p[1]) for p in moved.positions]
            if all(hh > -1e8 for hh in heights):
                snap = [hh + (h / 2 if centre_pivot else 0.0) for hh in heights]
                moved.positions = [(p[0], p[1], hh + h / 2) for p, hh in zip(moved.positions, heights)]
        if motion:
            _key_root(root, moved, frames, 0.0 if centre_pivot else -h / 2,
                      math.radians(float(item.get("yaw") or 0.0)), snap)
        elif snap is not None:
            root.location[2] = snap[0]
        for part, obj in children:
            if part is None or not part.anim:
                continue
            if part.anim.get("kind") == "flicker":
                nodes.animate(obj, "scale", 2, frames, flicker(len(frames), fps), "LINEAR")
                continue
            axis = int(part.anim.get("axis", 2))
            angles = part_angles(part.anim, moved, fps)
            if max(angles) - min(angles) > 1e-6:
                nodes.animate(obj, "rotation_euler", axis, frames, angles, "LINEAR")
        tracks[item["id"]] = moved.positions
        if not motion or kind in IN_PLACE:
            still.append(item["id"])
        boxes[item["id"]] = [x - w / 2, y - d / 2, z, x + w / 2, y + d / 2, z + h]
        timings[item["key"]] = round(timings.get(item["key"], 0.0) + time.perf_counter() - t0, 4)
    bpy.context.view_layer.update()
    ctx.progress(f"objects: {len(params.get('objects') or [])} objects, {parts_count} parts, {lights} lights, "
                 f"{time.perf_counter() - started:.2f} s")
    return {"objects": made, "tracks": tracks, "boxes": boxes, "still": still, "notes": notes, "lights": lights,
            "parts": parts_count, "timings": timings}
