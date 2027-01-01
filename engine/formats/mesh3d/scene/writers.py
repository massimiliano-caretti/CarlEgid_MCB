"""Writers of a scene or model: STL, 3MF, OBJ + MTL, GLB and the Blender script that rebuilds it."""

from __future__ import annotations

import json
import re
import struct
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

import numpy as np

from engine.formats.mesh3d import primitives as prim
from engine.formats.mesh3d.mesh import Model

from engine.formats.mesh3d.scene.build import Scene


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #

def write_stl(model: Model, path: Path, title: str = "CarlEgid") -> Path:
    triangles = model.triangles().astype(np.float32)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, length, out=np.zeros_like(normals), where=length > 0)
    from engine.formats.mesh3d.readers import STL_RECORD

    records = np.zeros(len(triangles), dtype=STL_RECORD)
    records["normal"] = normals
    records["vertices"] = triangles
    header = f"{title[:60]} - binary STL, mm".encode("ascii", "replace")[:80].ljust(80, b" ")
    path.write_bytes(header + struct.pack("<I", len(triangles)) + records.tobytes())
    return path


def escape(text: str) -> str:
    """XML text and attribute values (quotes too: a part named 'a "b"' must not end the attribute)."""
    return _xml_escape(str(text), {'"': "&quot;"})


def _hex(color) -> str:
    return "#" + "".join(f"{int(round(c * 255)):02X}" for c in color[:4])


def write_3mf(model: Model, path: Path, title: str = "model") -> Path:
    """3MF core: mm, one mesh object per part with its base material colour, all components of one build object."""
    materials = "".join(f'<base name="{escape(p.name)}" displaycolor="{_hex(p.color or (0.7, 0.7, 0.7, 1))}"/>'
                        for p in model.parts)
    objects, components = [], []
    for index, part in enumerate(model.parts):
        object_id = index + 2
        vertices = "".join(f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in part.vertices)
        triangles = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in part.faces)
        objects.append(f'<object id="{object_id}" name="{escape(part.name)}" type="model" pid="1" pindex="{index}">'
                       f"<mesh><vertices>{vertices}</vertices><triangles>{triangles}</triangles></mesh></object>")
        components.append(f'<component objectid="{object_id}"/>')
    assembly_id = len(model.parts) + 2
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<metadata name="Title">{escape(title)}</metadata><metadata name="Application">CarlEgid</metadata>'
        f'<resources><basematerials id="1">{materials}</basematerials>{"".join(objects)}'
        f'<object id="{assembly_id}" name="{escape(title)}" type="model"><components>{"".join(components)}</components></object>'
        f'</resources><build><item objectid="{assembly_id}"/></build></model>')
    content_types = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                     '</Types>')
    relationships = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                     '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                     '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
                     'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", relationships)
        archive.writestr("3D/3dmodel.model", document)
    return path


MM_TO_M = 0.001


def to_y_up_metres(points: np.ndarray) -> np.ndarray:
    """Z-up millimetres -> Y-up metres (x, z, -y) / 1000: the OBJ and glTF conventions Blender imports."""
    return np.stack([points[..., 0], points[..., 2], -points[..., 1]], axis=-1) * MM_TO_M


def _part_centres(scene: Scene, offset: np.ndarray) -> list[np.ndarray]:
    return [(p.vertices.min(axis=0) + p.vertices.max(axis=0)) / 2 + offset for p in scene.parts]


def write_obj(scene: Scene, path: Path, offset: np.ndarray) -> list[Path]:
    """OBJ + MTL next to it (Y up, metres), one 'o' per part with its material."""
    mtl = path.with_suffix(".mtl")
    lines = ["# CarlEgid 3D model: Y up, metres (Blender: File > Import > Wavefront OBJ)", f"mtllib {mtl.name}"]
    materials = []
    base = 1
    for part in scene.parts:
        material = re.sub(r"\s+", "_", part.name)
        materials += [f"newmtl {material}", "Kd {:.4f} {:.4f} {:.4f}".format(*part.color[:3]), f"d {part.color[3]:.4f}", ""]
        lines.append(f"o {part.name}")
        lines.append(f"usemtl {material}")
        lines += ["v {:.6f} {:.6f} {:.6f}".format(*v) for v in to_y_up_metres(part.vertices + offset)]
        lines += [f"f {a + base} {b + base} {c + base}" for a, b, c in part.faces]
        base += len(part.vertices)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    mtl.write_text("# CarlEgid materials\n" + "\n".join(materials), encoding="utf-8")
    return [path, mtl]


def write_glb(scene: Scene, path: Path, offset: np.ndarray) -> Path:
    """Binary glTF 2.0: one node + mesh + material per part, Y up, metres, node origin at the part centre."""
    entries = []
    for part, centre in zip(scene.parts, _part_centres(scene, offset)):
        local = to_y_up_metres(part.vertices + offset) - to_y_up_metres(centre)
        entries.append((part.name, local, part.faces, part.color, to_y_up_metres(centre)))
    path.write_bytes(pack_glb(scene.name, entries, "CarlEgid create_3d_model"))
    return path


UNIT_TO_METRES = {"um": 1e-6, "mm": 1e-3, "cm": 1e-2, "m": 1.0, "in": 0.0254, "ft": 0.3048}


def model_glb_bytes(model: Model, title: str = "model") -> bytes:
    """
    Any model read from a file as one GLB for the web viewer: metres, Y up (glTF), one node per part with its colour.
    A file that does not state its units is taken as millimetres (the printing convention); asset.extras says so.
    """
    scale = UNIT_TO_METRES.get(model.units, MM_TO_M)
    entries = []
    for part in model.parts:
        if not len(part.faces):
            continue
        points = part.vertices * scale
        if model.up_axis.upper() == "Z":
            points = np.stack([points[:, 0], points[:, 2], -points[:, 1]], axis=-1)
        entries.append((part.name, points, part.faces, part.color or (0.72, 0.72, 0.72, 1.0), np.zeros(3)))
    # STL stores no unit at all: the reader assumes millimetres, the viewer says so
    known = model.units in UNIT_TO_METRES and model.source_format != "STL"
    extras = {"units_known": known, "source_format": model.source_format, "source_units": model.units if known else ""}
    return pack_glb(title, entries, "CarlEgid viewer conversion", extras)


def pack_glb(name: str, entries, generator: str, extras: dict | None = None) -> bytes:
    """
    The bytes of a GLB from (name, positions (N, 3) in metres Y up, faces (M, 3), rgba, node translation) entries:
    one node + mesh + material each (pack_glb_nodes).
    """
    return pack_glb_nodes(name, [(part_name, [(local, faces, color)], translation)
                                 for part_name, local, faces, color, translation in entries], generator, extras,
                          share_materials=False)


def pack_glb_nodes(name: str, nodes, generator: str, extras: dict | None = None, share_materials: bool = True) -> bytes:
    """
    The bytes of a GLB from (name, [(positions (N, 3) in metres Y up, faces (M, 3), rgba), ...], node translation)
    nodes: one node + mesh each, one primitive per (positions, faces, rgba) of the node, one material per distinct
    colour (share_materials) or per primitive, named after its node; float32 positions, uint32 indices, 4-byte aligned buffer views.
    """
    binary = bytearray()
    accessors, views, meshes, nodes_out, materials = [], [], [], [], []
    material_index: dict[tuple, int] = {}

    def add_view(data: bytes, target: int) -> int:
        while len(binary) % 4:
            binary.append(0)
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data), "target": target})
        binary.extend(data)
        return len(views) - 1

    def material(part_name: str, color) -> int:
        key = tuple(round(float(c), 4) for c in color)
        if not share_materials:
            material_index.pop(key, None)
        if key not in material_index:
            material_index[key] = len(materials)
            materials.append({"name": part_name, "pbrMetallicRoughness": {"baseColorFactor": list(key),
                                                                          "metallicFactor": 0.0, "roughnessFactor": 0.6}})
            if key[3] < 1.0:
                materials[-1]["alphaMode"] = "BLEND"
        return material_index[key]

    for part_name, primitives, translation in nodes:
        records = []
        for local, faces, color in primitives:
            positions = np.asarray(local, dtype=np.float32).reshape(-1, 3)
            indices = np.asarray(faces).astype(np.uint32).reshape(-1)
            if not len(positions) or not len(indices):
                continue
            accessors.append({"bufferView": add_view(positions.tobytes(), 34962), "componentType": 5126,
                              "count": len(positions), "type": "VEC3",
                              "min": positions.min(axis=0).tolist(), "max": positions.max(axis=0).tolist()})
            accessors.append({"bufferView": add_view(indices.tobytes(), 34963), "componentType": 5125,
                              "count": len(indices), "type": "SCALAR"})
            records.append({"attributes": {"POSITION": len(accessors) - 2}, "indices": len(accessors) - 1,
                            "material": material(part_name, color), "mode": 4})
        if not records:
            continue
        meshes.append({"name": part_name, "primitives": records})
        nodes_out.append({"name": part_name, "mesh": len(meshes) - 1,
                          "translation": np.asarray(translation, dtype=np.float64).tolist()})
    while len(binary) % 4:
        binary.append(0)
    asset = {"version": "2.0", "generator": generator}
    if extras:
        asset["extras"] = extras
    document = {"asset": asset, "scene": 0,
                "scenes": [{"name": name, "nodes": list(range(len(nodes_out)))}], "nodes": nodes_out, "meshes": meshes,
                "materials": materials, "accessors": accessors, "bufferViews": views,
                "buffers": [{"byteLength": len(binary)}]}
    text = json.dumps(document, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    total = 12 + 8 + len(text) + 8 + len(binary)
    return (struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<II", len(text), 0x4E4F534A) + text
            + struct.pack("<II", len(binary), 0x004E4942) + bytes(binary))


BLENDER_PRIMITIVES = {"box", "cylinder", "cone", "sphere", "ellipsoid", "torus"}


def blender_script(scene: Scene, offset: np.ndarray, segments: int = prim.DEFAULT_SEGMENTS,
                   marked: bool = True) -> str:
    """A Blender Python script that rebuilds the scene (metres, Z up, millimetres shown in the interface). marked:
    the .blend it saves headless carries the "AI-generated" mark (ai_mark.wanted: only the owner can turn it off)."""
    entries = []
    for part in scene.parts:
        # the object's location is where its local centre lands: position + offset (the rotation is around it)
        location = (part.position + offset) * MM_TO_M
        entry = {"name": part.name, "shape": part.shape, "location": [round(v, 6) for v in location.tolist()],
                 "rotation": [round(v, 4) for v in part.rotation.tolist()], "color": [round(c, 4) for c in part.color],
                 "params": {k: (v if not isinstance(v, float) else round(v * MM_TO_M, 6)) for k, v in part.params.items()
                            if k in ("radius", "radius_top", "height", "tube")}}
        if part.shape in ("box", "ellipsoid"):
            entry["params"]["size"] = [round(v * MM_TO_M, 6) for v in part.params["size"]]
        if "xy" in part.params:
            entry["params"]["xy"] = part.params["xy"]
        if part.shape not in BLENDER_PRIMITIVES:
            entry["vertices"] = [[round(c * MM_TO_M, 6) for c in v] for v in part.local_vertices.tolist()]
            entry["faces"] = part.faces.tolist()
        entries.append(entry)
    parts_json = json.dumps(entries, indent=1)
    return BLENDER_TEMPLATE.replace("@MARKER@", _marker_source()).replace("@MARKED@", str(bool(marked))) \
        .replace("@NAME@", json.dumps(scene.name)).replace("@SEGMENTS@", str(int(segments))) \
        .replace("@PARTS@", parts_json)


def _marker_source() -> str:
    """The code of blender_side/ai_mark_blend.py, the one writer of a .blend's mark, without its docstring: the script
    is a single file the person can run anywhere, so it carries the code instead of importing it."""
    import inspect

    from engine.formats.scene3d.blender_side import ai_mark_blend

    return inspect.getsource(ai_mark_blend).split("from __future__ import annotations\n", 1)[1].strip()


BLENDER_TEMPLATE = '''"""
CarlEgid 3D model rebuilt in Blender with real primitives and materials.

In Blender: Scripting tab > Open this file > Run Script (the parts go into a new collection).
Headless:   blender --background --factory-startup --python this_file.py -- output.blend
Units: metres in the scene data (1 mm = 0.001), millimetres shown in the interface; Z up.
"""
from __future__ import annotations

import json
import math
import sys

import bpy

NAME = @NAME@
SEGMENTS = @SEGMENTS@
MARKED = @MARKED@                       # the .blend saved headless says it was generated with AI
PARTS = json.loads(r"""@PARTS@""")


# ----- the "AI-generated" mark -----

@MARKER@


# ----- the model -----


def material(name, rgba):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = rgba
    try:
        mat.use_nodes = True                # always on (and deprecated) in recent versions
    except (AttributeError, TypeError):
        pass
    bsdf = mat.node_tree.nodes.get("Principled BSDF") if mat.node_tree else None
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = rgba
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = 0.6
    return mat


def add_part(part, collection):
    shape, p = part["shape"], part["params"]
    xy = p.get("xy", [1.0, 1.0])
    smooth = shape not in ("box", "extrude", "wall", "roof")
    if shape == "box":
        bpy.ops.mesh.primitive_cube_add(size=1.0)
        bpy.context.object.scale = p["size"]
    elif shape == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(vertices=SEGMENTS, radius=p["radius"], depth=p["height"])
        bpy.context.object.scale = (xy[0], xy[1], 1.0)
    elif shape == "cone":
        bpy.ops.mesh.primitive_cone_add(vertices=SEGMENTS, radius1=p["radius"], radius2=p.get("radius_top", 0.0),
                                        depth=p["height"])
        bpy.context.object.scale = (xy[0], xy[1], 1.0)
    elif shape == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=SEGMENTS, ring_count=max(8, SEGMENTS // 2), radius=p["radius"])
    elif shape == "ellipsoid":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=SEGMENTS, ring_count=max(8, SEGMENTS // 2), radius=1.0)
        bpy.context.object.scale = [v / 2 for v in p["size"]]
    elif shape == "torus":
        bpy.ops.mesh.primitive_torus_add(major_radius=p["radius"], minor_radius=p["tube"], major_segments=SEGMENTS,
                                         minor_segments=max(8, SEGMENTS // 2))
    else:                                   # capsule, extrude, revolve: the mesh CarlEgid computed
        mesh = bpy.data.meshes.new(part["name"])
        mesh.from_pydata(part["vertices"], [], part["faces"])
        mesh.update()
        obj = bpy.data.objects.new(part["name"], mesh)
        bpy.context.collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
    obj = bpy.context.view_layer.objects.active
    obj.name = part["name"]
    obj.location = part["location"]
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = [math.radians(v) for v in part["rotation"]]
    if smooth and obj.type == "MESH":
        for polygon in obj.data.polygons:
            polygon.use_smooth = True
    obj.data.materials.append(material(part["name"], part["color"]))
    for owner in list(obj.users_collection):
        owner.objects.unlink(obj)
    collection.objects.link(obj)
    return obj


def build():
    if bpy.app.background:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    collection = bpy.data.collections.new(NAME)
    scene.collection.children.link(collection)
    for part in PARTS:
        for other in bpy.context.view_layer.objects:
            other.select_set(False)
        add_part(part, collection)
    print("CarlEgid: built %d parts" % len(PARTS))


build()
if "--" in sys.argv and len(sys.argv) > sys.argv.index("--") + 1:
    if MARKED:
        mark(bpy.data, "library", bpy.app.version_string)
    bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index("--") + 1])
'''
