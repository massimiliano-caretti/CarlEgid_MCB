"""
3D files (engine/formats/mesh3d): mesh statistics, every reader on files written by the tests (binary and ascii STL, OBJ+MTL,
PLY ascii / binary, OFF, 3MF, GLB and glTF, G-code from two slicers, .blend headers and blocks, STEP, IGES, FBX, DAE),
the PNG previews, inspect_file / summarize_document on 3D files and the description of an uploaded 3D file.
"""

from __future__ import annotations

import asyncio
import base64
import json
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest

from engine.formats.mesh3d import formats_info, readers
from engine.formats.mesh3d.mesh import Model, as_part, part_stats, stats_text
from engine.formats.mesh3d.preview import render_file, render_model

CUBE_V = np.array([[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0], [0, 0, 10], [10, 0, 10], [10, 10, 10], [0, 10, 10]], float)
CUBE_F = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                   [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])


def cube_triangles(offset=(0, 0, 0)) -> np.ndarray:
    return CUBE_V[CUBE_F] + np.array(offset, dtype=float)


def binary_stl(path: Path, triangles: np.ndarray) -> Path:
    records = b"".join(struct.pack("<12fH", 0, 0, 0, *t.reshape(-1), 0) for t in triangles)
    path.write_bytes(b"solid but binary".ljust(80, b" ") + struct.pack("<I", len(triangles)) + records)
    return path


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #

def test_cube_stats_volume_area_watertight():
    stats = part_stats(as_part("cube", CUBE_V, CUBE_F))
    assert stats.watertight and stats.manifold and stats.oriented and not stats.inverted
    assert stats.volume == pytest.approx(1000.0) and stats.area == pytest.approx(600.0)
    assert stats.size == (10.0, 10.0, 10.0) and stats.vertices == 8 and stats.degenerate == 0


def test_open_mesh_is_not_watertight():
    stats = part_stats(as_part("open box", CUBE_V, CUBE_F[:-2]))
    assert not stats.watertight and stats.volume is None and stats.boundary_edges == 4


def test_inverted_nonmanifold_and_degenerate_faces():
    inverted = part_stats(as_part("in", CUBE_V, CUBE_F[:, ::-1]))
    assert inverted.watertight and inverted.inverted and inverted.volume == pytest.approx(1000.0)
    fan = part_stats(as_part("fin", [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1]], [[0, 1, 2], [1, 0, 3], [0, 1, 4]]))
    assert not fan.manifold and fan.nonmanifold_edges == 1
    degenerate = part_stats(as_part("d", np.vstack([CUBE_V, [[5, 5, 5]]]), np.vstack([CUBE_F, [[0, 0, 1]], [[0, 1, 1]]])))
    assert degenerate.degenerate == 2


def test_stl_triangle_soup_is_welded():
    stats = part_stats(as_part("soup", cube_triangles().reshape(-1, 3), np.arange(36).reshape(-1, 3)))
    assert stats.watertight and stats.vertices == 8 and stats.volume == pytest.approx(1000.0)


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #

def test_binary_stl_even_with_a_solid_header(tmp_path):
    model = readers.read_model(binary_stl(tmp_path / "cube.stl", cube_triangles()))
    assert model.info["encoding"] == "binary" and model.units == "mm"
    assert part_stats(model.parts[0]).volume == pytest.approx(1000.0)
    text = readers.describe_3d_file(tmp_path / "cube.stl")
    assert "10 x 10 x 10 mm" in text and "watertight" in text and "1,000 mm^3" in text


def test_ascii_stl_with_two_solids(tmp_path):
    def solid(name, triangles):
        facets = "".join("facet normal 0 0 0\n outer loop\n" + "".join(f"  vertex {x} {y} {z}\n" for x, y, z in t)
                         + " endloop\nendfacet\n" for t in triangles)
        return f"solid {name}\n{facets}endsolid {name}\n"
    path = tmp_path / "two.stl"
    path.write_text(solid("left", cube_triangles()) + solid("right", cube_triangles((20, 0, 0))))
    model = readers.read_model(path)
    assert [p.name for p in model.parts] == ["left", "right"] and model.info["encoding"] == "ascii"
    assert all(part_stats(p).watertight for p in model.parts)


def test_obj_with_mtl_colours_quads_and_negative_indices(tmp_path):
    (tmp_path / "toy.mtl").write_text("newmtl red_paint\nKd 1 0 0\nnewmtl glass\nKd 0 0 1\nd 0.5\n")
    lines = ["mtllib toy.mtl", "o body", "usemtl red_paint"] + [f"v {x} {y} {z}" for x, y, z in CUBE_V]
    quads = [[1, 2, 3, 4], [5, 8, 7, 6], [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 8, 4], [4, 8, 5, 1]]
    lines += [f"f {a}/1/1 {b}/1/1 {c}/1/1 {d}/1/1" for a, b, c, d in quads]
    lines += ["o window", "usemtl glass", "v 0 0 20", "v 1 0 20", "v 0 1 20", "f -3 -2 -1"]
    (tmp_path / "toy.obj").write_text("\n".join(lines) + "\n")
    model = readers.read_model(tmp_path / "toy.obj")
    body, window = model.parts
    assert body.name == "body" and body.color[:3] == (1.0, 0.0, 0.0) and window.color[3] == 0.5
    assert part_stats(body).watertight and part_stats(body).volume == pytest.approx(1000.0)
    assert not part_stats(window).watertight and model.up_axis == "Y"


def test_obj_ignores_a_material_library_outside_its_folder(tmp_path):
    (tmp_path / "x.obj").write_text("mtllib ../../etc/secret.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    model = readers.read_model(tmp_path / "x.obj")
    assert any("not found" in note for note in model.notes)


def test_ply_ascii_and_binary_with_colours(tmp_path):
    header = ("ply\nformat {fmt} 1.0\nelement vertex 8\nproperty float x\nproperty float y\nproperty float z\n"
              "property uchar red\nproperty uchar green\nproperty uchar blue\nelement face 12\n"
              "property list uchar int vertex_indices\nend_header\n")
    ascii_body = "".join(f"{x} {y} {z} 255 0 0\n" for x, y, z in CUBE_V) + "".join(f"3 {a} {b} {c}\n" for a, b, c in CUBE_F)
    (tmp_path / "a.ply").write_text(header.format(fmt="ascii") + ascii_body)
    binary = header.format(fmt="binary_little_endian").encode()
    binary += b"".join(struct.pack("<fffBBB", *v, 0, 255, 0) for v in CUBE_V)
    binary += b"".join(struct.pack("<Biii", 3, *f) for f in CUBE_F)
    (tmp_path / "b.ply").write_bytes(binary)
    for name, colour in (("a.ply", (1.0, 0.0, 0.0)), ("b.ply", (0.0, 1.0, 0.0))):
        model = readers.read_model(tmp_path / name)
        assert part_stats(model.parts[0]).volume == pytest.approx(1000.0) and model.parts[0].color[:3] == colour


def test_off(tmp_path):
    body = "OFF\n# a cube\n8 6 0\n" + "".join(f"{x} {y} {z}\n" for x, y, z in CUBE_V)
    body += "4 0 3 2 1\n4 4 5 6 7\n4 0 1 5 4\n4 1 2 6 5\n4 2 3 7 6\n4 3 0 4 7\n"
    (tmp_path / "c.off").write_text(body)
    assert part_stats(readers.read_model(tmp_path / "c.off").parts[0]).volume == pytest.approx(1000.0)


def test_3mf_units_colours_components_and_build_transform(tmp_path):
    vertices = "".join(f'<vertex x="{x / 10}" y="{y / 10}" z="{z / 10}"/>' for x, y, z in CUBE_V)
    triangles = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in CUBE_F)
    document = ('<?xml version="1.0"?><model unit="inch" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                '<metadata name="Designer">tests</metadata><resources>'
                '<basematerials id="1"><base name="orange" displaycolor="#FF8000"/></basematerials>'
                f'<object id="2" name="block" type="model" pid="1" pindex="0"><mesh><vertices>{vertices}</vertices>'
                f'<triangles>{triangles}</triangles></mesh></object>'
                '<object id="3" name="pair"><components><component objectid="2"/>'
                '<component objectid="2" transform="1 0 0 0 1 0 0 0 1 5 0 0"/></components></object>'
                '</resources><build><item objectid="3" transform="1 0 0 0 1 0 0 0 1 0 0 2"/></build></model>')
    with zipfile.ZipFile(tmp_path / "pair.3mf", "w") as archive:
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                        '<Relationship Target="/3D/model.model" Id="r" '
                                        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        archive.writestr("3D/model.model", document)
    model = readers.read_model(tmp_path / "pair.3mf")
    assert model.units == "in" and len(model.parts) == 2 and model.parts[0].color[:3] == (1.0, 128 / 255, 0.0)
    assert model.parts[1].vertices[:, 0].min() == pytest.approx(5.0) and model.parts[0].vertices[:, 2].min() == pytest.approx(2.0)
    assert model.info["metadata"] == {"Designer": "tests"}


def test_xml_with_entities_is_refused(tmp_path):
    with zipfile.ZipFile(tmp_path / "bomb.3mf", "w") as archive:
        archive.writestr("3D/3dmodel.model", '<?xml version="1.0"?><!DOCTYPE m [<!ENTITY a "aaaa">]><model>&a;</model>')
    with pytest.raises(readers.MeshError, match="DOCTYPE"):
        readers.read_model(tmp_path / "bomb.3mf")


def gltf_document(buffer_uri=None):
    positions = CUBE_V.astype(np.float32).tobytes()
    indices = CUBE_F.astype(np.uint16).reshape(-1).tobytes()
    data = positions + indices
    document = {"asset": {"version": "2.0", "generator": "tests"}, "scene": 0, "scenes": [{"nodes": [0]}],
                "nodes": [{"name": "root", "children": [1], "translation": [0, 0, 5]},
                          {"name": "crate", "mesh": 0, "scale": [2, 2, 2]}],
                "meshes": [{"name": "crate mesh", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
                "materials": [{"name": "wood", "pbrMetallicRoughness": {"baseColorFactor": [0.5, 0.3, 0.1, 1]}}],
                "accessors": [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3"},
                              {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"}],
                "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(positions)},
                                {"buffer": 0, "byteOffset": len(positions), "byteLength": len(indices)}],
                "buffers": [{"byteLength": len(data)} | ({"uri": buffer_uri(data)} if buffer_uri else {})]}
    return document, data


def test_gltf_with_embedded_buffer_and_node_transforms(tmp_path):
    document, _ = gltf_document(lambda data: "data:application/octet-stream;base64," + base64.b64encode(data).decode())
    (tmp_path / "crate.gltf").write_text(json.dumps(document))
    model = readers.read_model(tmp_path / "crate.gltf")
    part = model.parts[0]
    assert part.name == "crate" and part.color[:3] == (0.5, 0.3, 0.1) and model.up_axis == "Y"
    assert part_stats(part).volume == pytest.approx(8000.0) and part.vertices[:, 2].min() == pytest.approx(5.0)


def test_glb_binary_chunk(tmp_path):
    document, data = gltf_document()
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    data += b"\0" * (-len(data) % 4)
    glb = struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(data)) + struct.pack("<II", len(text), 0x4E4F534A) + text
    glb += struct.pack("<II", len(data), 0x004E4942) + data
    (tmp_path / "crate.glb").write_bytes(glb)
    model = readers.read_model(tmp_path / "crate.glb")
    assert model.source_format == "GLB" and part_stats(model.parts[0]).watertight


def test_gltf_buffer_outside_the_folder_is_refused(tmp_path):
    document, _ = gltf_document(lambda data: "../../../etc/passwd")
    (tmp_path / "x.gltf").write_text(json.dumps(document))
    with pytest.raises(readers.MeshError, match="not found"):
        readers.read_model(tmp_path / "x.gltf")


PRUSA_GCODE = """; generated by PrusaSlicer 2.7.1+linux-x64 on 2026-10-08 at 10:00:00 UTC
M140 S60
M104 S215
G90
M83
G1 Z0.2 F7800
G0 X10 Y10
G1 X30 Y10 E1.2
G1 X30 Y30 E1.2
;LAYER_CHANGE
G1 Z0.4
G1 X10 Y30 E1.2
G1 X10 Y10 E1.2
G1 X50 Y50
; filament used [mm] = 1234.56
; filament used [g] = 3.70
; estimated printing time (normal mode) = 1h 2m 3s
; layer_height = 0.2
"""

CURA_GCODE = """;FLAVOR:Marlin
;TIME:3723
;Filament used: 1.23456m
;Layer height: 0.12
;Generated with Cura_SteamEngine 5.6.0
;LAYER_COUNT:2
M82
G92 E0
;LAYER:0
G0 X5 Y5 Z0.12
G1 X25 Y5 E1.0
G1 X25 Y25 E2.0
;LAYER:1
G0 Z0.24
G1 X5 Y25 E3.0
G92 E0
G1 X5 Y5 E1.0
"""


def test_gcode_prusa_and_cura(tmp_path):
    (tmp_path / "part.gcode").write_text(PRUSA_GCODE)
    text = readers.describe_3d_file(tmp_path / "part.gcode")
    assert "PrusaSlicer 2.7.1" in text and "1h 02m 03s" in text and "1234.56 mm" in text and "3.70 g" in text
    assert "Layer height: 0.2 mm" in text and "20 x 20 x 0.2 mm" in text and "Bed temperature: 60 C" in text
    (tmp_path / "cura.gcode").write_text(CURA_GCODE)
    text = readers.describe_3d_file(tmp_path / "cura.gcode")
    assert "Cura_SteamEngine 5.6.0" in text and "Layers: 2 (from the slicer)" in text and "1h 02m 03s" in text
    assert "Extruded filament (from the moves): 0.004 m" in text and "20 x 20 x 0.12 mm" in text


def blend_file(names: dict[bytes, list[str]], new_header: bool = False) -> bytes:
    if new_header:
        data = b"BLENDER17-01v0500"
        def block(code, body):
            return code + struct.pack("<i", 0) + struct.pack("<Q", 0x1000) + struct.pack("<q", len(body)) + struct.pack("<q", 1) + body
    else:
        data = b"BLENDER-v402"
        def block(code, body):
            return code + struct.pack("<i", len(body)) + struct.pack("<Q", 0x1000) + struct.pack("<ii", 0, 1) + body
    data += block(b"REND", b"\0" * 16)
    for code, entries in names.items():
        for name in entries:
            data += block(code + b"\0\0", b"\0" * 24 + code + name.encode() + b"\0" * 40)
    data += block(b"DNA1", b"SDNA" + b"\0" * 12)
    return data + block(b"ENDB", b"")


@pytest.mark.parametrize("new_header", [False, True])
def test_blend_header_and_names_without_blender(tmp_path, new_header):
    (tmp_path / "scene.blend").write_bytes(blend_file({b"OB": ["Cube", "Camera"], b"ME": ["Cube"], b"MA": ["Material"],
                                                       b"SC": ["Scene"]}, new_header))
    text = formats_info.describe(tmp_path / "scene.blend")
    version = "5.0" if new_header else "4.02"
    assert f"Saved by Blender {version}" in text and "64-bit" in text and "little-endian" in text
    assert "Objects (2): Cube, Camera" in text and "Materials (1): Material" in text and "Scenes (1): Scene" in text


def test_step_iges_fbx_dae_headers(tmp_path):
    (tmp_path / "part.step").write_text(
        "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('demo'),'2;1');\n"
        "FILE_NAME('bracket','2026-10-08T10:00:00',('me'),('org'),'pre','FreeCAD 1.0','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n"
        "#1=PRODUCT('Bracket','Bracket','',(#2));\n#3=MANIFOLD_SOLID_BREP('',#4);\n#5=ADVANCED_FACE('',(#6),#7,.T.);\n"
        "#8=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));\nENDSEC;\nEND-ISO-10303-21;\n")
    text = formats_info.describe(tmp_path / "part.step")
    assert "bracket" in text and "AUTOMOTIVE_DESIGN" in text and "Length unit: mm" in text and "Bracket" in text
    assert "1 solids" in text
    global_section = "1H,,1H;,7Hproduct,8Hpart.igs,6HCADsys,4H1.00,32,38,6,308,15,7Hproduct,1.,2,2HMM,1,0.01,13H261008.100000;"
    lines = ["IGES demo file".ljust(72) + "S      1"]
    for index in range(0, len(global_section), 72):
        lines.append(global_section[index:index + 72].ljust(72) + f"G{index // 72 + 1:7d}")
    lines += ["     110       1       0       0       0       0       0       000000000D      1",
              "     110       0       0       1       0                               0D      2"]
    (tmp_path / "part.igs").write_text("\n".join(lines) + "\n")
    text = formats_info.describe(tmp_path / "part.igs")
    assert "Product: product" in text and "Length unit: mm" in text and "110: 1" in text
    (tmp_path / "rig.fbx").write_text('; FBX 7.4.0 project file\nCreator: "Blender (stable FBX IO)"\n'
                                      'Model: 1, "Model::Puppet", "Mesh" {\n}\nGeometry: 2, "Geometry::Puppet", "Mesh" {\n}\n')
    text = formats_info.describe(tmp_path / "rig.fbx")
    assert "ASCII FBX, version 7.4.0" in text and "Puppet" in text and "Geometries: 1" in text
    (tmp_path / "s.dae").write_text('<?xml version="1.0"?><COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema">'
                                    '<asset><contributor><authoring_tool>Blender 4.2</authoring_tool></contributor>'
                                    '<unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>'
                                    '<library_geometries><geometry id="g" name="Cube"/></library_geometries>'
                                    '<library_visual_scenes><visual_scene id="s"><node name="Cube"/></visual_scene>'
                                    '</library_visual_scenes></COLLADA>')
    text = formats_info.describe(tmp_path / "s.dae")
    assert "Blender 4.2" in text and "Z_UP" in text and "Geometries (1): Cube" in text


# --------------------------------------------------------------------------- #
# Previews
# --------------------------------------------------------------------------- #

def test_preview_png_of_a_model_and_of_a_toolpath(tmp_path):
    from PIL import Image

    model = Model([as_part("cube", CUBE_V, CUBE_F, (0.9, 0.2, 0.2, 1.0)), as_part("lid", CUBE_V + [0, 0, 12], CUBE_F)], units="mm")
    target = render_model(model, tmp_path / "cube.png", 320, 240)
    image = Image.open(target)
    assert target.stat().st_size > 0 and image.size == (320, 240)
    pixels = np.asarray(image.convert("RGB")).reshape(-1, 3)
    assert ((pixels[:, 0] > 150) & (pixels[:, 1] < 100)).any()            # the red part is drawn
    (tmp_path / "p.gcode").write_text(PRUSA_GCODE)
    toolpath = render_file(tmp_path / "p.gcode", tmp_path / "p.png", 320, 240)
    assert toolpath.stat().st_size > 0


def test_stats_text_mentions_units_and_parts():
    text = stats_text(Model([as_part("a", CUBE_V, CUBE_F), as_part("b", CUBE_V, CUBE_F[:-1])], units="mm"))
    assert "Parts: 2" in text and "Watertight parts: 1 of 2" in text and "OPEN" in text


# --------------------------------------------------------------------------- #
# Tools and attachments
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="mesh3d"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def test_inspect_file_and_summarize_document_on_3d_files(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    binary_stl(tmp_path / "cube.stl", cube_triangles())
    context = make_context(services)
    result = asyncio.run(InspectFileTool().run({"path": str(tmp_path / "cube.stl")}, context))
    assert result.ok and "3D FILE: cube.stl" in result.output and result.files and result.files[0].suffix == ".png"
    (tmp_path / "part.gcode").write_text(PRUSA_GCODE)
    result = asyncio.run(SummarizeDocumentTool().run({"path": str(tmp_path / "part.gcode")}, context))
    assert result.ok and "PrusaSlicer" in result.output


def test_inspect_blend_lists_objects_with_blender_when_installed(services, tmp_path, monkeypatch):
    from engine.formats.mesh3d import programs
    from engine.tools.media import model3d as model3d_tools
    from engine.tools.files.inspect import InspectFileTool

    (tmp_path / "s.blend").write_bytes(blend_file({b"OB": ["Cube"]}))
    context = make_context(services)
    monkeypatch.setattr(programs, "find_blender", lambda configured="": None)
    result = asyncio.run(InspectFileTool().run({"path": str(tmp_path / "s.blend")}, context))
    assert "Objects (1): Cube" in result.output and "install Blender" in result.output
    commands = []

    async def fake_run(context, command, readable, writable, timeout_s, label):
        commands.append(command)
        info = {"objects": [{"name": "Cube", "type": "MESH", "dimensions": [2, 2, 2], "location": [0, 0, 0], "vertices": 8,
                             "faces": 6, "materials": ["Material"]}], "scenes": ["Scene"], "unit": "METERS", "scale": 1.0,
                "version": "4.2.0"}
        from types import SimpleNamespace
        return SimpleNamespace(code=0, output="Blender 4.2\nCARLEGID_JSON " + json.dumps(info))

    monkeypatch.setattr(programs, "find_blender", lambda configured="": "/opt/blender/blender")
    monkeypatch.setattr(model3d_tools, "_run_program", fake_run)
    result = asyncio.run(InspectFileTool().run({"path": str(tmp_path / "s.blend")}, context))
    assert "Blender 4.2.0 read the file" in result.output and "Cube (MESH): 2 x 2 x 2 m, 8 vertices" in result.output
    assert "--disable-autoexec" in commands[0] and "--factory-startup" in commands[0]


def test_uploaded_3d_file_gets_a_description(services, tmp_path):
    from engine.api.routes.files.files import describe_3d_upload

    conversation = services.conversations.create(title="t") if hasattr(services.conversations, "create") else None
    conversation_id = conversation["id"] if isinstance(conversation, dict) else "upload3d"
    data = binary_stl(tmp_path / "cube.stl", cube_triangles()).read_bytes()
    info = services.files.save_bytes(conversation_id, "cube.stl", data)
    described = asyncio.run(describe_3d_upload(services, info))
    assert described["description"].startswith("3D model (STL): 1 parts, 12 triangles, size 10 x 10 x 10 mm")
    other = services.files.save_bytes(conversation_id, "notes.txt", b"plain")
    assert asyncio.run(describe_3d_upload(services, other))["description"] is None
    services.settings.model3d.describe_attachments = False
    again = services.files.save_bytes(conversation_id, "cube2.stl", data)
    assert asyncio.run(describe_3d_upload(services, again))["description"] is None
