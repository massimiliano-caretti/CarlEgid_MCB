"""
Objects: every object of a composed scene, where the layout put it, moving as its motion says (the composer's kit).

Each object is a root Empty (its place, its turn, its motion) with its parts as children: the procedural builder's
parts (lib_registry.build_parts, exact size, shared meshes between identical objects) or an installed CC0 model
(asset_models.py: a glTF or FBX imported once, fitted to the size the layout placed; an animated one plays its clip
in step with its speed) or, for an item with a "rig", a procedural four-legged animal on an armature
(quadruped_rig.py: planted feet, gait by speed, blinking, jaw, ears and tail). Parts that move (tails, fins, wings,
legs, wheels) are keyed from compose_motion.part_angles; a "bulb" part gets a point light of the object's watts; a
candle flickers. On uneven ground (the beach) heights come from ray casts onto the tagged ground, every frame for
what moves.

params: {"stage": {...}, "objects": [{"id", "key", "size", "location", "yaw", "color", "material", "relation",
         "support", "snap", "forward_deg", "source": "procedural|asset|snippet", "asset": {...}, "inner": {...},
         "water", "light", "motion": {...}, "variant": {...}, "rig": {...}, "snippet": id, "color_asked",
         "material_asked"}], "seconds", "textures": {kind: pick}, "snippets": {id: {"path", "sha256"}}}
result: {"objects": [names], "tracks": {id: [centre per frame]}, "boxes": {id: [x0, y0, z0, x1, y1, z1]},
         "notes": [...], "lights": n, "parts": n, "models": n, "animated": n (playing a clip or stepping), "timings"}

A "snippet" object was built by Blender code the model wrote, in a job of its own (object_job.py: checked, fitted,
its preview read): here only its checked mesh is loaded (snippet_parts.py), never the code; a file that is missing
or not the one checked gets a simple shape, with a note.
"""

from __future__ import annotations

import json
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
    write_attributes(mesh, part.attrs)
    return mesh


def write_attributes(mesh, attrs: dict | None) -> None:
    """Per-vertex attributes a material reads: numbers (a fish's fin_u / fin_v, an animal's coat masks) or points (an
    animal's rest coordinates, coat_co)."""
    for attr_name, values in (attrs or {}).items():
        if values and isinstance(values[0], (tuple, list)):
            attribute = mesh.attributes.new(attr_name, "FLOAT_VECTOR", "POINT")
            attribute.data.foreach_set("vector", [float(c) for v in values for c in v])
        else:
            attribute = mesh.attributes.new(attr_name, "FLOAT", "POINT")
            attribute.data.foreach_set("value", [float(v) for v in values])


def _shape_keys(obj, part) -> None:
    """The part's shape keys (a fish's swimming wave) on its own copy of the mesh, sliders from -1 to 1."""
    px, py, pz = part.pivot
    obj.data = obj.data.copy()                      # a shared mesh would make every fish beat as one
    obj.shape_key_add(name="Basis", from_mix=False)
    for name, points in part.keys.items():
        block = obj.shape_key_add(name=name, from_mix=False)
        block.slider_min, block.slider_max = -1.0, 1.0
        block.data.foreach_set("co", [c for x, y, z in points for c in (x - px, y - py, z - pz)])


def _wave(obj, part, moved, frames, fps, phase: float) -> None:
    """The travelling wave keyed: "wave_sin" at cos(phase of the beat), "wave_cos" at -sin, the beat following the
    swimming speed as a tail's swing does (compose_motion.part_angles)."""
    from .. import nodes
    from .compose_motion import part_angles

    key = obj.data.shape_keys
    if key is None:
        return
    unit = {**part.anim, "kind": "swing", "deg": math.degrees(1.0)}
    cosine = part_angles({**unit, "phase": phase + math.pi / 2}, moved, fps)
    sine = part_angles({**unit, "phase": phase}, moved, fps)
    nodes.animate(key, 'key_blocks["wave_sin"].value', 0, frames, cosine, "LINEAR")
    nodes.animate(key, 'key_blocks["wave_cos"].value', 0, frames, [-v for v in sine], "LINEAR")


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
    coded = None
    if item.get("source") == "snippet":
        from .snippet_parts import load

        coded = load((ctx.results.get("_snippets") or {}).get(str(item.get("snippet") or "")), item)
        if coded is None:
            notes.append(f"{item['id']}: the generated object's checked mesh could not be read: a simple shape "
                         "stands in")
        else:
            key = f"snippet:{item['snippet']}"
    size = tuple(item["size"])
    inner = None
    if item.get("inner"):
        lx, ly, lz = item["location"]
        region = dict(item["inner"])
        if "centre" in region and len(region["centre"]) == 3:
            region["centre"] = [region["centre"][0] - lx, region["centre"][1] - ly, region["centre"][2] - lz]
        inner = region
    variant = sum(ord(c) for c in item["id"]) % 3 if key in ("tree", "bush", "rock", "plant", "pine", "cloud") else 0
    own = item.get("texture") or None                  # a decor rug's own fabric (dressing.py)
    asked = item.get("variant") if isinstance(item.get("variant"), dict) else None   # blue fins, a double tail
    cache_key = (key, size, tuple(item["color"]), item.get("material"), variant, (own or {}).get("id", ""),
                 json.dumps(asked, sort_keys=True) if asked else "", tuple((inner or {}).get("back") or ()))
    if cache_key not in cache:
        parts = coded if coded is not None else build_parts(
            key, size, item["color"], item.get("material", ""), ctx.seed + variant, inner=inner,
            water=float(item.get("water") or 0.0), variant=asked)
        textures = ctx.results.get("_textures") or {}
        root_dir = ctx.results.get("_assets_root", "")
        made = []
        for part in parts:
            mesh = _mesh_data(f"{key}.{part.name}", part)
            material = part.material
            texture = textures.get(material) if material in ("wood", "stone", "fabric", "metal") else None
            if own and material == item.get("material"):
                texture = own
            mesh.materials.append(materials.get(material, part.color, part.shade, engine, texture, root_dir))
            made.append((part, mesh))
        cache[cache_key] = made
    objects = []
    for part, mesh in cache[cache_key]:
        obj = bpy.data.objects.new(f"{item['id']}.{part.name}", mesh)
        collection.objects.link(obj)
        if part.keys:
            _shape_keys(obj, part)
        obj.parent = root
        obj.location = (part.pivot[0], part.pivot[1], part.pivot[2] + base_offset)
        _finish(obj, part, ctx.quality)
        objects.append((part, obj))
    return objects


def _bulb_light(item: dict, part, root, collection, base_offset: float):
    from .lighting import out_of_glass

    bpy = _bpy()
    watts = float(item.get("light") or 0.0)
    if watts <= 0:
        return None
    xs, ys, zs = zip(*part.mesh[0])
    centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2 + base_offset)
    data = bpy.data.lights.new(f"{item['id']} light", "POINT")
    data.energy = watts
    data.color = (1.0, 0.78, 0.52) if item["key"] != "streetlight" else (1.0, 0.85, 0.65)
    # the light leaves through the shade, a broad soft source; glass shows the glowing shade, not a hard dot
    data.shadow_soft_size = max(0.01, min(0.15, 1.5 * (max(xs) - min(xs))))
    light = bpy.data.objects.new(f"{item['id']} light", data)
    collection.objects.link(light)
    out_of_glass(light)
    light.parent = root
    light.location = centre
    return light


def build(ctx, params: dict) -> dict:
    from . import asset_models, materials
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
    ctx.results["_snippets"] = dict(params.get("snippets") or {})
    collection = nodes.collection("Objects")
    frames = list(range(ctx.frame_start, ctx.frame_end + 1))
    fps = float(ctx.fps)
    cache: dict = {}
    templates: dict = {}
    made, tracks, boxes, still = [], {}, {}, []
    lights = parts_count = models = animated = 0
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
        children = None
        model = None
        if item.get("source") == "asset" and item.get("asset"):
            model = asset_models.template(ctx, item["asset"], templates, notes)
            if model is not None:
                children = asset_models.place(item, model, collection, root, base_offset)
        rigged = None
        if children is None and item.get("rig") and not centre_pivot:     # a procedural animal on its legs
            from . import quadruped_rig

            engine = str((ctx.results.get("_render") or {}).get("engine", "eevee"))
            rigged = quadruped_rig.place(ctx, item, cache, collection, root, engine)
            children = rigged.children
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
        if rigged is not None:
            from .quadruped_rig import no_bank

            no_bank(moved)
        if motion:
            _key_root(root, moved, frames, 0.0 if centre_pivot else -h / 2,
                      math.radians(float(item.get("yaw") or 0.0)), snap)
        elif snap is not None:
            root.location[2] = snap[0]
        if model is not None:
            models += 1
            animated += asset_models.animate(ctx, item, model, children, moved, frames, fps)
        if rigged is not None:
            from .quadruped_rig import animate as animate_rig

            animated += animate_rig(rigged, item, moved, frames, fps, math.radians(float(item.get("yaw") or 0.0)),
                                    ctx.seed)
        for part, obj in children:
            if part is None or not part.anim:
                continue
            if part.anim.get("kind") == "flicker":
                nodes.animate(obj, "scale", 2, frames, flicker(len(frames), fps), "LINEAR")
                continue
            if part.anim.get("kind") == "wave":
                _wave(obj, part, moved, frames, fps, (sum(ord(c) for c in item["id"]) % 628) / 100.0)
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
                 f"{models} models ({animated} animated), {time.perf_counter() - started:.2f} s")
    return {"objects": made, "tracks": tracks, "boxes": boxes, "still": still, "notes": notes, "lights": lights,
            "parts": parts_count, "models": models, "animated": animated, "timings": timings}
