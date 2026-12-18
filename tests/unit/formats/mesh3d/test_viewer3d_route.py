"""
GET /api/files/{file_id}/model.glb (engine/api/routes/files/files.py): any mesh file of a chat as one GLB for the web 3D
viewer, per user.

  - the owner of the chat gets a GLB (metres, Y up, the part colours) of an uploaded STL and 3MF; a binary STL
    without units is read as millimetres and the GLB says the units were not stated (asset.extras.units_known);
  - another signed-in user and a guest get 404 for the same file id (the route never reveals the file exists),
    while the owner keeps access; an unknown id is 404; a file that is not a mesh is 400; a broken mesh is 400;
  - model_glb_bytes keeps a Y-up file Y up and converts the units of a Z-up file.
"""

from __future__ import annotations

import json
import struct

import numpy as np
import pytest
from fastapi.testclient import TestClient

from engine.formats.mesh3d import scene as sc
from engine.formats.mesh3d.mesh import Model, as_part


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def register(client, username):
    response = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase", "display_name": username})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def glb_document(data: bytes) -> tuple[dict, bytes]:
    assert data[:4] == b"glTF"
    length = struct.unpack_from("<I", data, 12)[0]
    document = json.loads(data[20:20 + length])
    binary = data[20 + length + 8:]
    return document, binary


def cube_stl(tmp_path, size=(10.0, 20.0, 30.0)) -> bytes:
    scene = sc.build_scene({"parts": [{"shape": "box", "size": list(size), "position": [0, 0, size[2] / 2]}]})
    data = sc.write_stl(scene.model(), tmp_path / "cube.stl").read_bytes()
    return b"exported by some CAD".ljust(80, b" ") + data[80:]        # a header that names no unit


def upload(client, headers, chat_id, name, data):
    response = client.post("/api/files/upload", data={"conversation_id": chat_id}, files={"file": (name, data)}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_owner_gets_a_glb_and_other_users_are_refused(client, tmp_path):
    owner = register(client, "anna")
    other = register(client, "bruno")
    chat = client.post("/api/conversations", json={}, headers=owner).json()
    info = upload(client, owner, chat["id"], "cube.stl", cube_stl(tmp_path))

    response = client.get(f"/api/files/{info['id']}/model.glb", headers=owner)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "model/gltf-binary"
    assert response.headers["x-content-type-options"] == "nosniff"
    document, binary = glb_document(response.content)
    assert document["asset"]["extras"] == {"units_known": False, "source_format": "STL", "source_units": ""}
    accessor = document["accessors"][0]
    # 10 x 20 x 30 mm, Z up -> metres, Y up: x 0.01, y (height) 0.03, z (depth) 0.02
    size = np.array(accessor["max"]) - np.array(accessor["min"])
    assert size == pytest.approx([0.01, 0.03, 0.02], rel=1e-5)

    # Another user, a guest: 404 (nothing revealed); the owner still reaches it
    assert client.get(f"/api/files/{info['id']}/model.glb", headers=other).status_code == 404
    assert client.get(f"/api/files/{info['id']}/model.glb").status_code == 404
    assert client.get(f"/api/files/{info['id']}/model.glb", headers=owner).status_code == 200
    assert client.get("/api/files/ffffffffffffffffffffffffffffffff/model.glb", headers=owner).status_code == 404


def test_3mf_keeps_the_part_colours_and_errors_are_clear(client, tmp_path):
    owner = register(client, "carla")
    chat = client.post("/api/conversations", json={}, headers=owner).json()
    scene = sc.build_scene({"parts": [{"name": "base", "shape": "box", "size": [20, 20, 4], "color": "#ff0000"},
                                      {"name": "peg", "shape": "cylinder", "radius": 3, "height": 10,
                                       "position": [0, 0, 7], "color": "#0000ff"}]})
    data = sc.write_3mf(scene.model(), tmp_path / "toy.3mf", "toy").read_bytes()
    info = upload(client, owner, chat["id"], "toy.3mf", data)
    response = client.get(f"/api/files/{info['id']}/model.glb", headers=owner)
    assert response.status_code == 200, response.text
    document, _ = glb_document(response.content)
    assert [node["name"] for node in document["nodes"]] == ["base", "peg"]
    colours = [m["pbrMetallicRoughness"]["baseColorFactor"] for m in document["materials"]]
    assert colours[0][:3] == pytest.approx([1, 0, 0]) and colours[1][:3] == pytest.approx([0, 0, 1])
    assert document["asset"]["extras"]["units_known"] is True

    text = upload(client, owner, chat["id"], "notes.txt", b"hello")
    assert client.get(f"/api/files/{text['id']}/model.glb", headers=owner).status_code == 400
    broken = upload(client, owner, chat["id"], "broken.obj", b"this is not a mesh\n")
    assert client.get(f"/api/files/{broken['id']}/model.glb", headers=owner).status_code == 400


def test_model_glb_bytes_axes_and_units():
    faces = np.array([[0, 1, 2]])
    y_up = Model([as_part("t", [[0, 0, 0], [1, 0, 0], [0, 2, 0]], faces, (0.2, 0.4, 0.6, 1.0))], units="m", up_axis="Y")
    document, binary = glb_document(sc.model_glb_bytes(y_up))
    points = np.frombuffer(binary[:36], dtype=np.float32).reshape(3, 3)
    assert points.tolist() == [[0, 0, 0], [1, 0, 0], [0, 2, 0]]                      # already Y up, metres
    z_up = Model([as_part("t", [[0, 0, 0], [10, 0, 0], [0, 0, 20]], faces)], units="cm", up_axis="Z")
    document, binary = glb_document(sc.model_glb_bytes(z_up))
    points = np.frombuffer(binary[:36], dtype=np.float32).reshape(3, 3)
    assert np.allclose(points, [[0, 0, 0], [0.1, 0, 0], [0, 0.2, 0]])   # cm -> m, Z up -> Y up
    assert document["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"] == pytest.approx([0.72, 0.72, 0.72, 1.0])
