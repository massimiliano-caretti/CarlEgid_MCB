"""
A landscape's plants and stones (runs inside Blender): thousands of instances of a few installed models, scattered
where the engine planned them (engine/formats/scene3d/forest.py: [x, y, variant, size, yaw deg] per kind).

Every kind is one point cloud with a geometry-nodes modifier (Instance on Points, Pick Instance by the point's
variant), so a forest of 800 trees and 10000 grass clumps costs the memory of one copy of each model (Cycles and EEVEE
both instance). A model file is imported once and serves every kind that names it. The variants are the installed
CC0 models the plan names (Poly Haven: each mesh of a set is a variant, grass_medium_01's 17 clumps; Quaternius: one
file, one variant), built with numpy into one mesh each, standing on their origin: fitted to 1 m of height (the
point's size is then its height), or at their real size for the plan's "real" kinds (a bush, a log, a pebble: the
point's size is a factor). Their materials go through the shared haze (far trees melt into the air like the
mountains). A kind with no installed model falls back on the procedural builders (lib_nature).

A mature conifer is made from a young one (the plan's "crown" form): a forest-grown tree sheds its lower branches in
the shade, so the model's lower part is cut, its crown raised on a bare trunk (a tapered cylinder with a root flare
and the installed bark texture), the crown taking the given share of the tree's height. Two shares per model: twice
the variants.

    scatter(ctx, params, collection, height) -> (objects, {"counts", "notes"})
"""

from __future__ import annotations

import math
import os
import time

FLORA_TEMPLATES = "Flora templates"
FALLBACK = {"trees": "pine", "broadleaves": "tree", "saplings": "pine", "far_trees": "pine", "grass": "grass",
            "ferns": "plant", "shrubs": "bush", "deadwood": "rock", "rocks": "rock", "pebbles": "rock",
            "reeds": "grass"}
FALLBACK_COLOR = {"trees": (0.05, 0.14, 0.05), "broadleaves": (0.08, 0.17, 0.05), "far_trees": (0.06, 0.15, 0.05),
                  "saplings": (0.05, 0.14, 0.05), "grass": (0.12, 0.24, 0.05), "ferns": (0.08, 0.2, 0.05),
                  "shrubs": (0.08, 0.18, 0.05), "reeds": (0.2, 0.26, 0.1), "deadwood": (0.2, 0.15, 0.1),
                  "rocks": (0.32, 0.31, 0.29), "pebbles": (0.36, 0.34, 0.31)}
FALLBACK_MATERIAL = {"rocks": "stone", "pebbles": "stone", "deadwood": "bark"}
CUT = 0.3                         # of a young conifer's height: the lower branches a forest-grown tree has shed
TRUNK_RADIUS = 1.0 / 70.0         # of the tree's height: the trunk's radius at breast height
FLARE = 0.45                      # the root flare: this much wider at the ground
SIDES = 14
BARK_TILE = 1.1                   # metres of bark texture along the trunk of a 20 m tree
TYPICAL = 20.0                    # metres: the height the trunk's texture is laid out for


def _bpy():
    import bpy

    return bpy


def _hidden(name: str):
    bpy = _bpy()
    parent = bpy.data.collections.get(FLORA_TEMPLATES)
    if parent is None:
        parent = bpy.data.collections.new(FLORA_TEMPLATES)
        bpy.context.scene.collection.children.link(parent)
    found = bpy.data.collections.new(name)
    parent.children.link(found)
    layer = bpy.context.view_layer.layer_collection.children.get(FLORA_TEMPLATES)
    if layer is not None:
        layer.exclude = True
    return found


def _hazed_materials(objects, seen: set) -> None:
    """Imported materials through the shared haze group (the Material Output's surface goes through it)."""
    from .. import nodes

    for obj in objects:
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material in seen or material.node_tree is None:
                continue
            seen.add(material)
            tree = material.node_tree
            opaque(material)
            out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
            if out is None or not out.inputs["Surface"].is_linked:
                continue
            source = out.inputs["Surface"].links[0].from_socket
            nodes.link(tree, nodes.hazed(tree, source), out.inputs["Surface"])


def opaque(material) -> bool:
    """A material whose alpha comes from an image with no alpha channel (a JPEG: Poly Haven's twigs and grass are
    cut out in their geometry, the glTF still says BLEND) made opaque: Cycles no longer evaluates it on every shadow
    ray and EEVEE no longer sorts it as transparent. True when it changed."""
    tree = material.node_tree
    changed = False
    for node in tree.nodes:
        if node.type != "BSDF_PRINCIPLED" or not node.inputs["Alpha"].is_linked:
            continue
        source = node.inputs["Alpha"].links[0].from_node
        image = getattr(source, "image", None)
        path = (image.filepath if image is not None else "").lower()
        if image is not None and path.endswith((".jpg", ".jpeg")):
            tree.links.remove(node.inputs["Alpha"].links[0])
            node.inputs["Alpha"].default_value = 1.0
            changed = True
    if changed and hasattr(material, "surface_render_method"):
        material.surface_render_method = "DITHERED"
    return changed


# ---- meshes as numpy arrays ---------------------------------------------------------------------------------------

def arrays(obj) -> dict:
    """A mesh object's geometry in world space: co (n, 3), loop vertex indices, polygon starts and sizes, material
    names per polygon, loop uvs."""
    import numpy as np

    mesh = obj.data
    n, loops, polys = len(mesh.vertices), len(mesh.loops), len(mesh.polygons)
    co = np.empty(n * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", co)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    co = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    index = np.empty(loops, dtype=np.int64)
    mesh.loops.foreach_get("vertex_index", index)
    start, total, slot = (np.empty(polys, dtype=np.int64) for _ in range(3))
    mesh.polygons.foreach_get("loop_start", start)
    mesh.polygons.foreach_get("loop_total", total)
    mesh.polygons.foreach_get("material_index", slot)
    uv = np.zeros(loops * 2, dtype=np.float64)
    if mesh.uv_layers.active is not None:
        mesh.uv_layers.active.data.foreach_get("uv", uv)
    materials = [s.material for s in obj.material_slots] or [None]
    slot = np.clip(slot, 0, len(materials) - 1)
    return {"co": co, "index": index, "start": start, "total": total, "slot": slot, "uv": uv.reshape(-1, 2),
            "materials": materials}


def join(parts: list) -> dict:
    """Several meshes' arrays as one (their materials concatenated)."""
    import numpy as np

    out = {"co": [], "index": [], "start": [], "total": [], "slot": [], "uv": [], "materials": []}
    verts = loops = 0
    for part in parts:
        out["co"].append(part["co"])
        out["index"].append(part["index"] + verts)
        out["start"].append(part["start"] + loops)
        out["total"].append(part["total"])
        out["slot"].append(part["slot"] + len(out["materials"]))
        out["uv"].append(part["uv"])
        out["materials"] += part["materials"]
        verts += len(part["co"])
        loops += len(part["index"])
    return {k: (v if k == "materials" else np.concatenate(v)) for k, v in out.items()}


def keep_polygons(data: dict, keep) -> dict:
    """Only the polygons where `keep` is True, the vertices they use renumbered."""
    import numpy as np

    loop_keep = np.repeat(keep, data["total"])
    index = data["index"][loop_keep]
    used, new_index = np.unique(index, return_inverse=True)
    total = data["total"][keep]
    start = np.concatenate([[0], np.cumsum(total)[:-1]]).astype(np.int64) if len(total) else total
    return {**data, "co": data["co"][used], "index": new_index.astype(np.int64), "start": start, "total": total,
            "slot": data["slot"][keep], "uv": data["uv"][loop_keep]}


def crown_lift(data: dict, crown: float, bark) -> dict:
    """
    A mature conifer from a young one: the polygons below CUT of its height removed, the rest raised on a bare trunk
    so the crown is `crown` of the whole height; the trunk tapers from a root flare up into the crown (module
    docstring). Units are the model's own; normalising comes after.
    """
    import numpy as np

    co = data["co"]
    low, high = co[:, 2].min(), co[:, 2].max()
    tall = high - low
    cut = low + CUT * tall
    centre_z = np.add.reduceat(co[data["index"], 2], data["start"]) / data["total"]
    data = keep_polygons(data, centre_z >= cut)
    kept = high - cut
    trunk = kept * (1.0 - crown) / max(1e-6, crown)
    data["co"] = data["co"] + np.array([0.0, 0.0, trunk - cut])
    final = trunk + kept
    axis = np.median(data["co"][data["co"][:, 2] < trunk + 0.15 * kept][:, :2], axis=0) \
        if (data["co"][:, 2] < trunk + 0.15 * kept).any() else np.zeros(2)
    return join([data, trunk_mesh(final, trunk + 0.3 * kept, axis, bark)])


def trunk_mesh(final: float, top: float, axis, material) -> dict:
    """A bare trunk from the ground to `top` (model units, the tree `final` tall): rings of SIDES, a root flare,
    tapering to a third at the top; uvs in bark tiles laid out for a TYPICAL tree."""
    import numpy as np

    radius = TRUNK_RADIUS * final
    rings = np.concatenate([[0.0, 0.02, 0.05, 0.1], np.linspace(0.18, 1.0, 9)]) * top
    taper = 1.0 - 0.66 * rings / top
    flare = 1.0 + FLARE * np.exp(-rings / (0.025 * final))
    angle = np.linspace(0.0, 2 * math.pi, SIDES + 1)
    r = (radius * taper * flare)[:, None]
    co = np.stack([axis[0] + r * np.cos(angle)[None, :], axis[1] + r * np.sin(angle)[None, :],
                   np.repeat(rings[:, None], SIDES + 1, axis=1) - 0.02 * final], axis=2).reshape(-1, 3)
    scale = TYPICAL / final / BARK_TILE                       # texture tiles per model unit
    round_tiles = max(1, round(2 * math.pi * radius * scale))
    u = np.tile(np.linspace(0.0, round_tiles, SIDES + 1), len(rings))
    v = np.repeat(rings * scale, SIDES + 1)
    vert_uv = np.stack([u, v], axis=1)
    quads = []
    width = SIDES + 1
    for i in range(len(rings) - 1):
        for j in range(SIDES):
            a = i * width + j
            quads.append((a, a + 1, a + 1 + width, a + width))
    index = np.asarray(quads, dtype=np.int64).ravel()
    count = len(quads)
    return {"co": co, "index": index, "start": np.arange(count, dtype=np.int64) * 4,
            "total": np.full(count, 4, dtype=np.int64), "slot": np.zeros(count, dtype=np.int64),
            "uv": vert_uv[index], "materials": [material]}


def build_mesh(name: str, data: dict, real: bool):
    """The arrays as a mesh standing on its origin, centred, 1 m tall (or its own size when `real`)."""
    import numpy as np

    bpy = _bpy()
    co = data["co"].copy()
    low = co.min(axis=0)
    high = co.max(axis=0)
    co -= np.array([(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2]])
    if not real:
        co /= max(1e-6, high[2] - low[2])
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(co))
    mesh.vertices.foreach_set("co", co.astype(np.float32).ravel())
    mesh.loops.add(len(data["index"]))
    mesh.loops.foreach_set("vertex_index", data["index"].astype(np.int32))
    mesh.polygons.add(len(data["start"]))
    mesh.polygons.foreach_set("loop_start", data["start"].astype(np.int32))
    materials = []
    for material in data["materials"]:
        if material not in materials:
            materials.append(material)
    slots = np.asarray([materials.index(m) for m in data["materials"]], dtype=np.int32)
    mesh.polygons.foreach_set("material_index", slots[data["slot"]] if len(data["slot"]) else data["slot"])
    for material in materials:
        mesh.materials.append(material)
    layer = mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", data["uv"].astype(np.float32).ravel())
    mesh.polygons.foreach_set("use_smooth", np.ones(len(data["start"]), dtype=bool))
    mesh.update()
    return mesh


# ---- models ---------------------------------------------------------------------------------------------------

def _imported(ctx, pick: dict, cache: dict, seen: set, notes: list) -> list:
    """The pick's model as arrays, one per variant (Poly Haven: each mesh; Quaternius: the whole file), imported once
    per run whatever the kinds that name it."""
    bpy = _bpy()
    relative = (pick.get("files") or {}).get("gltf") or ""
    path = os.path.join(os.path.expanduser(ctx.assets_dir or ""), pick.get("pack", "polyhaven"), relative)
    if path in cache:
        return cache[path]
    cache[path] = []
    if not relative or not os.path.isfile(path):
        from ..missing import record

        record("model", pick.get("id", ""), path, "the other installed plants, or code-built ones")
        return []
    before = set(bpy.data.objects)
    try:
        bpy.ops.import_scene.gltf(filepath=path)
    except RuntimeError as error:
        notes.append(f"{pick.get('id')}: could not be imported ({str(error)[:60]})")
        from ..missing import record

        record("model", pick.get("id", ""), path, "the other installed plants, or code-built ones", str(error))
        return []
    new = [o for o in bpy.data.objects if o not in before]
    bpy.context.view_layer.update()
    meshes = [o for o in new if o.type == "MESH" and len(o.data.polygons)]
    _hazed_materials(meshes, seen)
    parts = [arrays(m) for m in meshes]
    cache[path] = parts if pick.get("pack") == "polyhaven" else ([join(parts)] if parts else [])
    for obj in new:
        bpy.data.objects.remove(obj, do_unlink=True)
    return cache[path]


def _variants(ctx, kind: str, picks: list, form: dict, target, cache: dict, seen: set, notes: list, bark) -> int:
    """The kind's variants in `target` (module docstring); how many were made."""
    bpy = _bpy()
    made = 0
    for pick in picks:
        for k, data in enumerate(_imported(ctx, pick, cache, seen, notes)):
            shares = form.get("crown") or [None]
            for share in shares:
                key = ("mesh", pick.get("id"), k, share, bool(form.get("real")))
                mesh = cache.get(key)             # one mesh for every kind using the same cut (trees and far trees)
                if mesh is None:
                    own = data if share is None else crown_lift(data, float(share), bark or _bark_of(data))
                    mesh = cache[key] = build_mesh(f"{pick.get('id')} {k}" + (f" {share}" if share else ""), own,
                                                   bool(form.get("real")))
                target.objects.link(bpy.data.objects.new(f"{kind} {mesh.name}", mesh))
                made += 1
    return made


def _bark_of(data: dict):
    """The model's own bark material (its trunk and branches) when no bark texture is installed."""
    names = [(m, (m.name.lower() if m else "")) for m in data["materials"]]
    return next((m for m, n in names if any(w in n for w in ("bark", "trunk", "branches")) and "dead" not in n),
                data["materials"][0])


def bark_material(ctx, texture: dict | None):
    """A bark material from an installed Poly Haven texture set on the trunk's uvs, None without one."""
    from .. import nodes

    if not texture or not ctx.assets_dir:
        return None
    root = os.path.join(ctx.assets_dir, texture.get("pack", "polyhaven"))
    files = {k: os.path.join(root, v) for k, v in (texture.get("files") or {}).items() if isinstance(v, str)}
    if not os.path.isfile(files.get("diffuse", "")):
        from ..missing import record

        record("texture", texture.get("id", ""), files.get("diffuse", root), "the tree model's own bark")
        return None
    bpy = _bpy()
    mat, tree = nodes.material("Trunk bark")
    uv = nodes.add(tree, "ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled", Roughness=0.9)
    for key, socket, colour in (("diffuse", "Base Color", True), ("rough", "Roughness", False)):
        if os.path.isfile(files.get(key, "")):
            image = nodes.add(tree, "ShaderNodeTexImage")
            image.image = bpy.data.images.load(files[key], check_existing=True)
            if not colour:
                image.image.colorspace_settings.name = "Non-Color"
            nodes.link(tree, uv.outputs["UV"], image.inputs["Vector"])
            nodes.link(tree, image.outputs["Color"], bsdf.inputs[socket])
    if os.path.isfile(files.get("normal", "")):
        image = nodes.add(tree, "ShaderNodeTexImage")
        image.image = bpy.data.images.load(files["normal"], check_existing=True)
        image.image.colorspace_settings.name = "Non-Color"
        nodes.link(tree, uv.outputs["UV"], image.inputs["Vector"])
        normal = nodes.add(tree, "ShaderNodeNormalMap", Strength=1.0)
        nodes.link(tree, image.outputs["Color"], normal.inputs["Color"])
        nodes.link(tree, normal.outputs["Normal"], bsdf.inputs["Normal"])
    nodes.link(tree, nodes.hazed(tree, bsdf.outputs[0]), nodes.output(tree).inputs["Surface"])
    return mat


def _procedural_variants(ctx, kind: str, target, count: int = 3) -> int:
    """Variants from the procedural builders when no model is installed (lib_nature)."""
    from . import materials
    from .lib_registry import build_parts

    bpy = _bpy()
    key = FALLBACK.get(kind, "tree")
    for variant in range(count):
        parts = build_parts(key, (0.6, 0.6, 1.0), FALLBACK_COLOR.get(kind, (0.1, 0.2, 0.05)),
                            FALLBACK_MATERIAL.get(kind, "leaf"), ctx.seed + 101 * variant)
        mesh = bpy.data.meshes.new(f"{kind} procedural {variant}")
        verts, faces, slots = [], [], []
        for part in parts:
            base = len(verts)
            verts += [tuple(v) for v in part.mesh[0]]
            faces += [tuple(base + i for i in f) for f in part.mesh[1]]
            slots += [len(mesh.materials)] * len(part.mesh[1])
            mesh.materials.append(materials.get(part.material, part.color, part.shade,
                                                str((ctx.results.get("_render") or {}).get("engine", "eevee"))))
        mesh.from_pydata(verts, [], faces)
        mesh.polygons.foreach_set("material_index", slots)
        mesh.update()
        mesh.shade_smooth()
        target.objects.link(bpy.data.objects.new(mesh.name, mesh))
    return count


def _instancer(name: str, variants, points: list, height, collection, slender: float = 1.0, real: bool = False):
    """A point cloud of the plants (variant, scale, yaw per point) instancing the variants' collection."""
    import numpy as np

    from .. import nodes

    bpy = _bpy()
    data = np.asarray(points, dtype=np.float64).reshape(-1, 5)
    z = height(data[:, 0], data[:, 1])
    sink = 0.04 * data[:, 3] if not real else 0.02 * data[:, 3]
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(data))
    mesh.vertices.foreach_set("co", np.stack([data[:, 0], data[:, 1], z - sink], axis=1).astype(np.float32).ravel())
    scale = np.stack([data[:, 3] * slender, data[:, 3] * slender, data[:, 3]], axis=1)
    mesh.attributes.new("variant", "INT", "POINT").data.foreach_set("value", data[:, 2].astype(np.int32))
    mesh.attributes.new("scale", "FLOAT_VECTOR", "POINT").data.foreach_set("vector",
                                                                          scale.astype(np.float32).ravel())
    mesh.attributes.new("yaw", "FLOAT", "POINT").data.foreach_set("value", np.radians(data[:, 4]).astype(np.float32))
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    group = bpy.data.node_groups.new(f"{name} instances", "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inside, outside = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
    info = group.nodes.new("GeometryNodeCollectionInfo")
    info.transform_space = "ORIGINAL"
    info.inputs["Collection"].default_value = variants
    info.inputs["Separate Children"].default_value = True
    info.inputs["Reset Children"].default_value = True
    on_points = group.nodes.new("GeometryNodeInstanceOnPoints")
    on_points.inputs["Pick Instance"].default_value = True
    reads = {}
    for attr, kind in (("variant", "INT"), ("scale", "FLOAT_VECTOR"), ("yaw", "FLOAT")):
        node = nodes.add(group, "GeometryNodeInputNamedAttribute", data_type=kind)
        node.inputs["Name"].default_value = attr
        reads[attr] = node.outputs["Attribute"]
    turn = group.nodes.new("ShaderNodeCombineXYZ")
    nodes.link(group, reads["yaw"], turn.inputs["Z"])
    nodes.link(group, inside.outputs[0], on_points.inputs["Points"])
    nodes.link(group, info.outputs[0], on_points.inputs["Instance"])
    nodes.link(group, reads["variant"], on_points.inputs["Instance Index"])
    nodes.link(group, turn.outputs[0], on_points.inputs["Rotation"])
    nodes.link(group, reads["scale"], on_points.inputs["Scale"])
    nodes.link(group, on_points.outputs[0], outside.inputs[0])
    modifier = obj.modifiers.new("Instances", "NODES")
    modifier.node_group = group
    return obj


def scatter(ctx, params: dict, collection, height) -> tuple[list[str], dict]:
    """Every kind of plant of the plan instanced on its points (module docstring)."""
    made, counts, seen, notes, cache = [], {}, set(), [], {}
    picks = params.get("assets") or {}
    forms = params.get("forms") or {}
    bark = bark_material(ctx, (params.get("textures") or {}).get("bark"))
    for kind, points in sorted((params.get("flora") or {}).items()):
        if not points:
            continue
        started = time.perf_counter()
        form = forms.get(kind) or {}
        target = _hidden(f"Flora {kind}")
        variants = _variants(ctx, kind, picks.get(kind) or [], form, target, cache, seen, notes, bark) \
            if ctx.assets_dir else 0
        real = bool(form.get("real")) and variants > 0
        if not variants:
            variants = _procedural_variants(ctx, kind, target)
        obj = _instancer(f"Flora {kind}", target, points, height, collection, float(form.get("slender") or 1.0),
                         real)
        made.append(obj.name)
        counts[kind] = {"points": len(points), "variants": variants,
                        "seconds": round(time.perf_counter() - started, 2)}
    return made, {"counts": counts, "notes": notes}
