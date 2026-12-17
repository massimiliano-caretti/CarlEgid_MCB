"""
A landscape's plants and rocks (runs inside Blender): thousands of instances of a few installed models, scattered
where the engine planned them (engine/formats/scene3d/landscape.py flora: [x, y, variant, height m, yaw deg]).

Every kind of plant is one point cloud with a geometry-nodes modifier (Instance on Points, Pick Instance by the
point's variant), so a forest of 500 trees and 9000 grass clumps costs the memory of one copy of each model (Cycles
and EEVEE both instance). The models are the installed CC0 ones the plan names (Poly Haven: each mesh of a set is a
variant, grass_medium_01's 17 clumps; Quaternius: one file, one variant), each normalised to 1 m of height standing on
its origin, its materials passed through the shared haze (far trees melt into the air like the mountains). A kind
with no installed model falls back on the procedural builders (lib_nature: tree, pine, grass, rock).

    scatter(ctx, params, collection, height) -> (objects, counts)
"""

from __future__ import annotations

import os

FLORA_TEMPLATES = "Flora templates"
FALLBACK = {"trees": "pine", "far_trees": "tree", "pines": "pine", "grass": "grass", "ferns": "plant",
            "rocks": "rock"}
FALLBACK_COLOR = {"trees": (0.05, 0.14, 0.05), "far_trees": (0.07, 0.17, 0.05), "pines": (0.05, 0.14, 0.05),
                  "grass": (0.12, 0.24, 0.05), "ferns": (0.08, 0.2, 0.05), "rocks": (0.32, 0.31, 0.29)}
FALLBACK_MATERIAL = {"rocks": "stone"}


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
            out = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
            if out is None or not out.inputs["Surface"].is_linked:
                continue
            source = out.inputs["Surface"].links[0].from_socket
            nodes.link(tree, nodes.hazed(tree, source), out.inputs["Surface"])


def _normalised(name: str, sources: list, target) -> object | None:
    """One variant: the source meshes joined in world space, standing on the origin, 1 m tall."""
    import bmesh
    from mathutils import Matrix

    bpy = _bpy()
    bm = bmesh.new()
    materials = []
    for obj in sources:
        mesh = obj.data
        offset = len(materials)
        materials += [slot.material for slot in obj.material_slots]
        part = bmesh.new()
        part.from_mesh(mesh)
        part.transform(obj.matrix_world)
        for face in part.faces:
            face.material_index += offset
        data = bpy.data.meshes.new("part")
        part.to_mesh(data)
        part.free()
        bm.from_mesh(data)
        bpy.data.meshes.remove(data)
    if not bm.verts:
        bm.free()
        return None
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    tall = max(1e-6, max(zs) - min(zs))
    bm.transform(Matrix.Scale(1.0 / tall, 4) @ Matrix.Translation((-(min(xs) + max(xs)) / 2, -(min(ys) + max(ys)) / 2,
                                                                     -min(zs))))
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for material in materials:
        mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    target.objects.link(obj)
    return obj


def _import_variants(ctx, kind: str, picks: list, target, seen: set, notes: list) -> int:
    """The installed models of one kind as normalised variants in `target`; how many were made."""
    bpy = _bpy()
    made = 0
    for pick in picks:
        relative = (pick.get("files") or {}).get("gltf") or ""
        path = os.path.join(os.path.expanduser(ctx.assets_dir or ""), pick.get("pack", "polyhaven"), relative)
        if not relative or not os.path.isfile(path):
            continue
        before = set(bpy.data.objects)
        try:
            bpy.ops.import_scene.gltf(filepath=path)
        except RuntimeError as error:
            notes.append(f"{pick.get('id')}: could not be imported ({str(error)[:60]})")
            continue
        new = [o for o in bpy.data.objects if o not in before]
        bpy.context.view_layer.update()
        meshes = [o for o in new if o.type == "MESH"]
        _hazed_materials(meshes, seen)
        groups = [[m] for m in meshes] if pick.get("pack") == "polyhaven" else [meshes]
        for k, group in enumerate(groups):
            if group and _normalised(f"{kind} {pick.get('id')} {k}", group, target) is not None:
                made += 1
        for obj in new:
            bpy.data.objects.remove(obj, do_unlink=True)
    return made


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


def _instancer(name: str, variants, points: list, height, collection):
    """A point cloud of the plants (variant, scale, yaw per point) instancing the variants' collection."""
    import numpy as np

    from .. import nodes

    bpy = _bpy()
    data = np.asarray(points, dtype=np.float64).reshape(-1, 5)
    z = height(data[:, 0], data[:, 1])
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(data))
    mesh.vertices.foreach_set("co", np.stack([data[:, 0], data[:, 1], z - 0.04 * data[:, 3]], axis=1)
                              .astype(np.float32).ravel())
    for attr, kind, values in (("variant", "INT", data[:, 2].astype(np.int32)),
                               ("scale", "FLOAT", data[:, 3].astype(np.float32)),
                               ("yaw", "FLOAT", np.radians(data[:, 4]).astype(np.float32))):
        mesh.attributes.new(attr, kind, "POINT").data.foreach_set("value", values)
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
    for attr, kind in (("variant", "INT"), ("scale", "FLOAT"), ("yaw", "FLOAT")):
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
    made, counts, seen, notes = [], {}, set(), []
    picks = params.get("assets") or {}
    for kind, points in sorted((params.get("flora") or {}).items()):
        if not points:
            continue
        target = _hidden(f"Flora {kind}")
        variants = _import_variants(ctx, kind, picks.get(kind) or [], target, seen, notes) if ctx.assets_dir else 0
        if not variants:
            variants = _procedural_variants(ctx, kind, target)
        obj = _instancer(f"Flora {kind}", target, points, height, collection)
        made.append(obj.name)
        counts[kind] = {"points": len(points), "variants": variants}
    return made, {"counts": counts, "notes": notes}

