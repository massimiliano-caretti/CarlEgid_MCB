"""
3D readers, previews and writers against hostile or odd input (code review): each case read memory outside a buffer,
hung, expanded entities hidden in UTF-16, kept infinite coordinates or wrote a broken file.
"""

from __future__ import annotations

import json
import struct
import time
import zipfile

import numpy as np
import pytest

from engine.formats.mesh3d import formats_info, readers, scene
from engine.formats.mesh3d.mesh import as_part, part_stats
from tests.unit.formats.mesh3d.test_media3d_mesh import gltf_document


def test_infinite_vertices_lose_their_triangles():
    part = as_part("p", [[0, 0, 0], [1, 0, 0], [0, 1, 0], [np.inf, 0, 0], [0, np.nan, 0]],
                   [[0, 1, 2], [0, 1, 3], [2, 4, 1]])
    stats = part_stats(part)
    assert part.faces.tolist() == [[0, 1, 2]] and stats.triangles == 1
    assert stats.degenerate == 0 and stats.area == pytest.approx(0.5)


def test_an_unused_far_vertex_does_not_weld_the_part_away():
    from tests.unit.formats.mesh3d.test_media3d_mesh import CUBE_F, CUBE_V

    far = np.vstack([CUBE_V, [[1e12, 1e12, 1e12]]])
    assert part_stats(as_part("cube", far, CUBE_F)).volume == pytest.approx(part_stats(as_part("c", CUBE_V, CUBE_F)).volume)


def _glb(document: dict, data: bytes) -> bytes:
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    data += b"\0" * (-len(data) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(data)) + struct.pack("<II", len(text), 0x4E4F534A)
            + text + struct.pack("<II", len(data), 0x004E4942) + data)


def test_gltf_accessor_beyond_its_buffer_is_refused(tmp_path):
    document, data = gltf_document()
    document["accessors"][0]["count"] = 10_000_000              # strided over a 96-byte buffer: memory beyond it
    document["bufferViews"][0]["byteStride"] = 16
    (tmp_path / "bad.glb").write_bytes(_glb(document, data))
    with pytest.raises(readers.MeshError, match="beyond its buffer"):
        readers.read_model(tmp_path / "bad.glb")
    document["accessors"][0]["count"] = -1
    (tmp_path / "negative.glb").write_bytes(_glb(document, data))
    with pytest.raises(readers.MeshError, match="count"):
        readers.read_model(tmp_path / "negative.glb")


def test_gltf_node_cycles_are_followed_once(tmp_path):
    document, data = gltf_document()
    document["nodes"] = [{"name": "a", "children": [1, 1, 0]}, {"name": "b", "mesh": 0, "children": [0, 1, 1]}]
    (tmp_path / "loop.glb").write_bytes(_glb(document, data))
    started = time.monotonic()
    model = readers.read_model(tmp_path / "loop.glb")
    assert time.monotonic() - started < 5 and len(model.parts) == 1


def test_3mf_entities_hidden_in_utf16_are_refused(tmp_path):
    xml = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE m [<!ENTITY a "aaaa">]><model>&a;</model>'
    with zipfile.ZipFile(tmp_path / "utf16.3mf", "w") as archive:
        archive.writestr("3D/3dmodel.model", xml.encode("utf-16"))
    with pytest.raises(readers.MeshError, match="DOCTYPE"):
        readers.read_model(tmp_path / "utf16.3mf")


def test_3mf_written_with_quotes_in_part_names_reads_back(tmp_path):
    built = scene.build_scene({"parts": [{"name": 'my "best" box\nline two', "shape": "box"}]})
    path = scene.write_3mf(built.model(), tmp_path / "q.3mf", title='a "title"')
    model = readers.read_model(path)
    assert model.parts[0].name == 'my "best" box line two'


def test_obj_triangle_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(readers.common, "MAX_TRIANGLES", 10)
    lines = ["v 0 0 0", "v 1 0 0", "v 0 1 0"] + ["f 1 2 3"] * 20
    (tmp_path / "many.obj").write_text("\n".join(lines) + "\n")
    with pytest.raises(readers.MeshError, match="triangles"):
        readers.read_model(tmp_path / "many.obj")


def test_iges_global_section_is_parsed_in_linear_time():
    text = "1H,,1H;,4Hpart," + "x," * 200_000 + ";"
    started = time.monotonic()
    parameters = formats_info._iges_parameters(text)
    assert time.monotonic() - started < 5
    assert parameters[:3] == [",", ";", "part"] and len(parameters) == 200_004


def test_gcode_keeps_only_the_maximum_temperatures(tmp_path):
    path = tmp_path / "print.gcode"
    path.write_text("M104 S200\nM104 S215\nM140 S60\nG1 X1 Y1 Z0.2 E1\nG1 X2 Y2 Z0.4 E2\n")
    text = formats_info.gcode_info(path)
    assert "Nozzle temperature: 215 C" in text and "Bed temperature: 60 C" in text


def test_dae_with_a_bad_count_is_described(tmp_path):
    path = tmp_path / "m.dae"
    path.write_text('<COLLADA><library_geometries><geometry id="g"><mesh><triangles count="many"/>'
                    '<triangles count="12"/></mesh></geometry></library_geometries></COLLADA>')
    assert "Polygons declared: 12" in formats_info.dae_info(path)


def test_preview_of_many_huge_triangles_is_bounded(tmp_path):
    from engine.formats.mesh3d.mesh import Model
    from engine.formats.mesh3d.preview import render_model

    rng = np.random.default_rng(1)
    triangles = rng.uniform(-1, 1, (3000, 3, 3)) * np.array([1.0, 1.0, 0.01])
    model = Model([as_part("big", triangles.reshape(-1, 3), np.arange(9000).reshape(-1, 3))])
    started = time.monotonic()
    render_model(model, tmp_path / "p.png", 320, 240)
    assert time.monotonic() - started < 60


def test_scene_outline_point_limit():
    points = [[np.cos(a), np.sin(a)] for a in np.linspace(0, 2 * np.pi, scene.MAX_OUTLINE_POINTS + 5)]
    with pytest.raises(scene.SceneError, match="points"):
        scene.build_scene({"parts": [{"shape": "extrude", "points": points, "height": 2}]})
