"""Regression tests of the 3D readers' defects found by the review of 2026-10-29."""

import json
import zipfile

import pytest

from engine.formats.mesh3d import mesh, readers
from engine.formats.mesh3d.readers import MeshError, read_model

TRIANGLE = ('<object id="0" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>'
            '<vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh>'
            '</object>')


def _3mf(path, depth: int, fan: int, leaf: str = TRIANGLE):
    objects = [leaf]
    for level in range(1, depth + 1):
        components = "".join(f'<component objectid="{level - 1}"/>' for _ in range(fan))
        objects.append(f'<object id="{level}" type="model"><components>{components}</components></object>')
    document = ('<?xml version="1.0"?><model unit="millimeter" '
                'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                f'<resources>{"".join(objects)}</resources><build><item objectid="{depth}"/></build></model>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("3D/3dmodel.model", document)
    return path


def test_3mf_component_fan_out_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(readers.common, "MAX_GLTF_PARTS", 50)
    assert len(read_model(_3mf(tmp_path / "ok.3mf", 1, 40)).parts) == 40
    with pytest.raises(MeshError, match="mesh instances"):
        read_model(_3mf(tmp_path / "fan.3mf", 3, 10))
    # objects without meshes fan out too
    with pytest.raises(MeshError, match="too many times"):
        read_model(_3mf(tmp_path / "empty.3mf", 4, 10, '<object id="0" type="model"/>'))


def test_3mf_component_triangles_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(readers.common, "MAX_TRIANGLES", 20)
    with pytest.raises(MeshError, match="triangles"):
        read_model(_3mf(tmp_path / "many.3mf", 1, 30))


def _gltf(path, document):
    path.write_text(json.dumps(document))
    return path


def test_gltf_instances_count_towards_the_triangle_cap(tmp_path, monkeypatch):
    import base64

    import numpy as np

    monkeypatch.setattr(readers.common, "MAX_TRIANGLES", 100)
    data = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]] * 10, dtype="<f4").tobytes()
    document = {"asset": {"version": "2.0"},
                "buffers": [{"byteLength": len(data),
                             "uri": "data:application/octet-stream;base64," + base64.b64encode(data).decode()}],
                "bufferViews": [{"buffer": 0, "byteLength": len(data)}],
                "accessors": [{"bufferView": 0, "componentType": 5126, "count": 30, "type": "VEC3"}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
                "nodes": [{"mesh": 0} for _ in range(20)], "scenes": [{"nodes": list(range(20))}]}
    with pytest.raises(MeshError, match="triangles"):
        read_model(_gltf(tmp_path / "fan.gltf", document))


def test_gltf_accessor_without_buffer_view_is_refused(tmp_path):
    document = {"asset": {"version": "2.0"}, "accessors": [{"componentType": 5126, "count": 2_000_000, "type": "VEC3"}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}]}
    with pytest.raises(MeshError, match="bufferView"):
        read_model(_gltf(tmp_path / "zeros.gltf", document))


def test_ply_counts_beyond_the_file_are_refused(tmp_path):
    path = tmp_path / "e.ply"
    path.write_bytes(b"ply\nformat ascii 1.0\nelement vertex 3000000\nproperty float x\nproperty float y\n"
                     b"property float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n"
                     b"0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n")
    with pytest.raises(MeshError, match="do not fit"):
        read_model(path)


def test_ply_element_without_properties_is_skipped(tmp_path):
    path = tmp_path / "junk.ply"
    path.write_bytes(b"ply\nformat ascii 1.0\nelement junk 50\nelement vertex 3\nproperty float x\nproperty float y\n"
                     b"property float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n"
                     b"0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n")
    assert read_model(path).parts[0].faces.tolist() == [[0, 1, 2]]


def test_off_integer_face_colours(tmp_path):
    path = tmp_path / "a.off"
    path.write_text("OFF\n4 2 0\n0 0 0\n1 0 0\n0 1 0\n0 0 1\n3 0 1 2 255 0 0\n3 0 1 3 0 255 0\n")
    assert read_model(path).parts[0].faces.tolist() == [[0, 1, 2], [0, 1, 3]]
    path.write_text("OFF\n4 2 0\n0 0 0\n1 0 0\n0 1 0\n0 0 1\n3 0 1 2 1.0 0.0 0.0 1.0\n3 0 1 3\n")
    assert read_model(path).parts[0].faces.tolist() == [[0, 1, 2], [0, 1, 3]]


def test_coff_with_rgb_vertices(tmp_path):
    path = tmp_path / "b.off"
    path.write_text("COFF\n4 1 0\n0 0 0 1 2 3\n1 0 0 4 5 6\n0 1 0 7 8 9\n0 0 1 1 1 1\n3 0 1 2\n")
    part = read_model(path).parts[0]
    assert part.vertices.tolist() == [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]]
    assert part.faces.tolist() == [[0, 1, 2]]
    path.write_text("COFF\n3 1 0\n0 0 0 1 1 1 1\n1 0 0 1 1 1 1\n0 1 0 1 1 1 1\n3 0 1 2\n")
    assert read_model(path).parts[0].vertices.tolist() == [[0, 0, 0], [1, 0, 0], [0, 1, 0]]


def test_gltf_names_still_exported_from_readers():
    from engine.formats.mesh3d import gltf

    assert readers.read_gltf is gltf.read_gltf and readers._accessor is gltf._accessor
    assert mesh.MAX_TRIANGLES > 0
