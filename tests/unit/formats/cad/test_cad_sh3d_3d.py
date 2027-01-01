"""
Sweet Home 3D homes in 3D (engine/formats/cad/sh3d/scene3d.py, walls3d.py, furniture3d.py, obj.py): a synthetic .sh3d
with four joined walls, a door and a window, a room, a piece with its own OBJ + MTL model (two materials, a concave
face), a floor texture, a turned and mirrored piece with a modelRotation, a coloured window and a piece without a model.

  - the GLB parses (CarlEgid's own glTF reader) with one node per wall group, room floor and piece, named;
  - the door and the window cut real holes in their walls (a ray through the opening meets no wall, beside it does);
  - pieces are normalised, scaled, turned, mirrored and lifted the way Sweet Home 3D places them;
  - MTL colours, the piece colour overriding them (glass keeps its opacity), a concave OBJ face not filled;
  - a mtllib climbing out of the model folder is never followed; the triangle budget simplifies big models;
  - GET /api/files/{id}/model.glb converts an uploaded .sh3d (and caches it); inspect_file offers the 3D viewer;
  - the browser viewer (node): parseGLB groups the primitives of one node into one part of the list.
"""

from __future__ import annotations

import json
import math
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest

from engine.formats.cad.sh3d import read_home
from engine.formats.cad.sh3d.furniture3d import place
from engine.formats.cad.sh3d.model import Piece
from engine.formats.cad.sh3d.obj import parse_obj, relative_entry
from engine.formats.cad.sh3d.scene3d import build_scene3d, cached_home_glb, home_glb

HOME_XML = """<?xml version='1.0'?>
<home version='7200' name='flat.sh3d' wallHeight='250.0'>
  <wall id='w0' wallAtStart='w3' wallAtEnd='w1' xStart='0' yStart='0' xEnd='400' yEnd='0' thickness='10'/>
  <wall id='w1' wallAtStart='w0' wallAtEnd='w2' xStart='400' yStart='0' xEnd='400' yEnd='300' thickness='10'/>
  <wall id='w2' wallAtStart='w1' wallAtEnd='w3' xStart='400' yStart='300' xEnd='0' yEnd='300' thickness='10'
      height='250' heightAtEnd='300'/>
  <wall id='w3' wallAtStart='w2' wallAtEnd='w0' xStart='0' yStart='300' xEnd='0' yEnd='0' thickness='10'/>
  <room name='Living'>
    <texture attribute='floorTexture' name='Red tiles' image='9' width='30' height='30'/>
    <point x='0' y='0'/><point x='400' y='0'/><point x='400' y='300'/><point x='200' y='150'/><point x='0' y='300'/>
  </room>
  <doorOrWindow name='Door' x='100' y='0' width='90' depth='10' height='210'/>
  <doorOrWindow name='Window' x='400' y='150' angle='1.5707964' width='100' depth='10' height='120' elevation='90'
      color='FF0000FF' model='2/window.obj'/>
  <pieceOfFurniture name='Table' x='200' y='100' width='120' depth='60' height='75' model='1/table.obj'/>
  <pieceOfFurniture name='Table' x='300' y='200' width='120' depth='60' height='75' angle='1.5707964'
      elevation='10' model='1/table.obj' modelMirrored='true' modelRotation='1 0 0 0 0 -1 0 1 0'/>
  <pieceOfFurniture name='Chest' x='50' y='250' width='80' depth='40' height='90' color='FF336699'/>
  <pieceOfFurniture name='Hidden' x='50' y='50' width='10' depth='10' height='10' visible='false'/>
</home>
"""

# A table: 2 x 1 x 3 units, two materials; a concave notched face (8 corners) as its back
TABLE_OBJ = """# table
mtllib table.mtl
mtllib ../../outside.mtl
v 0 0 0
v 2 0 0
v 2 1 0
v 0 1 0
v 0 0 3
v 2 0 3
v 2 1 3
v 0 1 3
usemtl wood
f 1 2 3 4
f 5 6 7 8
usemtl steel
f 1 2 6 5
f 4 3 7 8
"""
TABLE_MTL = "newmtl wood\nKd 0.6 0.4 0.2\nnewmtl steel\nKd 0.5 0.5 0.5\n"
WINDOW_OBJ = """mtllib window.mtl
v 0 0 0
v 1 0 0
v 1 1 0
v 0 1 0
v 0 0 0.1
v 1 0 0.1
v 1 1 0.1
v 0 1 0.1
usemtl frame
f 1 2 6 5
usemtl glass
f 1 2 3 4
"""
WINDOW_MTL = "newmtl frame\nKd 1 1 1\nnewmtl glass\nKd 0.8 0.9 1\nd 0.3\n"


def make_home(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Home", b"\xac\xed\x00\x05")
        archive.writestr("Home.xml", HOME_XML)
        archive.writestr("ContentDigests", "x")
        archive.writestr("1/table.obj", TABLE_OBJ)
        archive.writestr("1/table.mtl", TABLE_MTL)
        archive.writestr("outside.mtl", "newmtl wood\nKd 0 1 0\n")
        archive.writestr("2/window.obj", WINDOW_OBJ)
        archive.writestr("2/window.mtl", WINDOW_MTL)
        archive.writestr("9", red_png())
    return path


def red_png() -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), (204, 0, 0)).save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def home_file(tmp_path):
    return make_home(tmp_path / "flat.sh3d")


def glb_json(data: bytes) -> dict:
    assert data[:4] == b"glTF" and struct.unpack_from("<I", data, 8)[0] == len(data)
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20:20 + length])


def nodes_by_name(scene) -> dict:
    return {name: primitives for name, primitives in scene.nodes}


def bounds(primitives) -> tuple[np.ndarray, np.ndarray]:
    points = np.concatenate([vertices for vertices, _, _ in primitives])
    return points.min(axis=0), points.max(axis=0)


def ray_hits(primitives, origin, direction, reach: float = 100.0) -> int:
    """Triangles a ray crosses within `reach` of its origin (Moller-Trumbore)."""
    hits = 0
    origin, direction = np.asarray(origin, float), np.asarray(direction, float)
    for vertices, faces, _ in primitives:
        a, b, c = vertices[faces[:, 0]], vertices[faces[:, 1]], vertices[faces[:, 2]]
        e1, e2 = b - a, c - a
        p = np.cross(direction, e2)
        det = np.einsum("ij,ij->i", e1, p)
        ok = np.abs(det) > 1e-9
        inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
        s = origin - a
        u = np.einsum("ij,ij->i", s, p) * inv
        q = np.cross(s, e1)
        v = (q @ direction) * inv
        t = np.einsum("ij,ij->i", e2, q) * inv
        hits += int(np.sum(ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0) & (t < reach)))
    return hits


# --------------------------------------------------------------------------- #
# The GLB and its nodes
# --------------------------------------------------------------------------- #

def test_glb_has_named_nodes_for_walls_floors_and_pieces(home_file):
    from engine.formats.mesh3d.gltf import read_gltf

    data, scene = home_glb(home_file)
    document = glb_json(data)
    names = [node["name"] for node in document["nodes"]]
    assert names == ["Walls", "Floor · Living", "Door", "Window", "Table", "Table (2)", "Chest"]
    assert document["asset"]["extras"]["source_format"] == "SH3D"
    assert scene.modelled == 3 and scene.boxes == 2                    # door and chest have no model
    # CarlEgid's own glTF reader: metres, Y up, the walls 4 m x 3 m (+ the thickness) and up to 3 m high
    target = home_file.with_suffix(".glb")
    target.write_bytes(data)
    model = read_gltf(target)
    walls = [part for part in model.parts if part.name.startswith("Walls")]
    low = np.min([part.vertices.min(axis=0) for part in walls], axis=0)
    high = np.max([part.vertices.max(axis=0) for part in walls], axis=0)
    assert low == pytest.approx([-0.05, 0.0, -0.05], abs=1e-4)
    assert high == pytest.approx([4.05, 3.0, 3.05], abs=1e-4)        # the sloping wall reaches 3 m at its end


def test_door_and_window_cut_holes(home_file):
    scene = build_scene3d(read_home(home_file), zipfile.ZipFile(home_file))
    walls = nodes_by_name(scene)["Walls"]
    # The door: 90 cm wide at x = 100 on the wall y = 0, 210 cm high
    assert ray_hits(walls, (100, 100, -50), (0, 0, 1)) == 0
    assert ray_hits(walls, (100, 236, -50), (0, 0, 1)) == 2           # above the door: wall, front and back
    assert ray_hits(walls, (200, 100, -50), (0, 0, 1)) == 2           # beside it: wall
    # The window: on the wall x = 400, 100 cm wide at y = 150, from 90 to 210 cm
    assert ray_hits(walls, (350, 150, 150), (1, 0, 0)) == 0
    assert ray_hits(walls, (350, 50, 150), (1, 0, 0)) == 2            # below the window sill
    assert ray_hits(walls, (350, 150, 60), (1, 0, 0)) == 2


def test_sloping_wall_follows_its_heights(home_file):
    scene = build_scene3d(read_home(home_file), None)
    walls = nodes_by_name(scene)["Walls"]
    # Wall w2 runs from x = 400 (250 cm) to x = 0 (300 cm): at x = 200 it is 275 cm high
    assert ray_hits(walls, (200, 274, 350), (0, 0, -1)) == 2
    assert ray_hits(walls, (200, 276, 350), (0, 0, -1)) == 0


def test_concave_room_floor(home_file):
    scene = build_scene3d(read_home(home_file), zipfile.ZipFile(home_file))
    vertices, faces, rgba = nodes_by_name(scene)["Floor · Living"][0]
    assert rgba == pytest.approx((0.8, 0.0, 0.0, 1.0), abs=0.01)       # the mean colour of its floor texture
    a, b, c = vertices[faces[:, 0]], vertices[faces[:, 1]], vertices[faces[:, 2]]
    area = np.abs(np.cross(b - a, c - a)[:, 1]).sum() / 2
    assert area == pytest.approx(400 * 300 - 400 * 150 / 2)           # the notch is not floored
    assert ray_hits([(vertices, faces, None)], (200, 50, 250), (0, 1, 0)) == 0   # inside the notch


# --------------------------------------------------------------------------- #
# Pieces
# --------------------------------------------------------------------------- #

def test_piece_is_normalised_scaled_and_placed(home_file):
    scene = build_scene3d(read_home(home_file), zipfile.ZipFile(home_file))
    nodes = nodes_by_name(scene)
    low, high = bounds(nodes["Table"])
    assert low == pytest.approx([140, 0, 70]) and high == pytest.approx([260, 75, 130])
    # Turned by 90 degrees, lifted by 10 cm: width along z, depth along x; the rotation keeps the box
    low, high = bounds(nodes["Table (2)"])
    assert low == pytest.approx([270, 10, 140]) and high == pytest.approx([330, 85, 260])
    low, high = bounds(nodes["Chest"])
    assert low == pytest.approx([10, 0, 230]) and high == pytest.approx([90, 90, 270])
    assert nodes["Chest"][0][2] == pytest.approx((0.2, 0.4, 0.6, 1.0))


def test_model_rotation_mirror_and_angle_like_sweet_home_3d():
    vertices = np.array([[0, 0, 0], [2, 0, 0], [0, 1, 0], [0, 0, 3], [2, 1, 3]], float)
    marker = np.array([[2, 0, 0]], float)                              # the model's +x end
    base = dict(name="p", x=0, y=0, width=100, depth=50, height=80)
    placed = place(np.vstack([vertices, marker]), Piece(**base), 0)
    assert placed[-1][0] == pytest.approx(50)                          # +x end at +width / 2
    mirrored = place(np.vstack([vertices, marker]), Piece(**base, mirrored=True), 0)
    assert mirrored[-1][0] == pytest.approx(-50)
    turned = place(np.vstack([vertices, marker]), Piece(**base, angle=math.pi / 2), 0)
    # angle turns +x towards +plan y: the marker (50, 0, -25) goes to (25, 0, 50) (its bottom at elevation 0)
    assert turned[-1] == pytest.approx([25, 0, 50])
    # modelRotation (row-major) applied before the normalisation: the model's z (3 long) becomes its height
    rotated = place(vertices, Piece(**base, model_rotation=(1, 0, 0, 0, 0, -1, 0, 1, 0)), 0)
    assert rotated.min(axis=0) == pytest.approx([-50, 0, -25]) and rotated.max(axis=0) == pytest.approx([50, 80, 25])
    # level elevation + elevation: the bottom of the box
    lifted = place(vertices, Piece(**base, elevation=20), 250)
    assert lifted[:, 1].min() == pytest.approx(270)


def test_material_colours_and_piece_colour(home_file):
    scene = build_scene3d(read_home(home_file), zipfile.ZipFile(home_file))
    nodes = nodes_by_name(scene)
    colours = sorted(tuple(round(c, 3) for c in rgba) for _, _, rgba in nodes["Table"])
    assert colours == [(0.5, 0.5, 0.5, 1.0), (0.6, 0.4, 0.2, 1.0)]  # its MTL; never the green of ../../outside.mtl
    window = sorted(tuple(round(c, 3) for c in rgba) for _, _, rgba in nodes["Window"])
    assert window == [(0.0, 0.0, 1.0, 0.3), (0.0, 0.0, 1.0, 1.0)]   # blue, the glass still see-through


def test_concave_obj_face_is_not_filled():
    obj = "v 0 0 0\nv 3 0 0\nv 3 2 0\nv 2 2 0\nv 2 1 0\nv 1 1 0\nv 1 2 0\nv 0 2 0\nf 1 2 3 4 5 6 7 8\n"
    model = parse_obj(obj.encode(), 1000)
    faces = model.groups[0][1]
    a, b, c = (model.vertices[faces[:, k]] for k in range(3))
    assert np.abs(np.cross(b - a, c - a)[:, 2]).sum() / 2 == pytest.approx(3 * 2 - 1)   # the notch stays open


def test_entries_never_leave_the_archive():
    assert relative_entry("1/table.obj", "table.mtl") == "1/table.mtl"
    assert relative_entry("1/table.obj", "../table.mtl") == "table.mtl"
    assert relative_entry("1/table.obj", "../../x.mtl") is None
    assert relative_entry("1/table.obj", "/etc/passwd") is None
    assert relative_entry("1/table.obj", "C:\\x.mtl") is None


def test_triangle_budget_simplifies(home_file, tmp_path):
    # A dense model: a 120 x 120 grid (28 800 triangles) for the table
    n = 120
    rows = [f"v {i / n} {math.sin(i * j / 50) * 0.1} {j / n}" for i in range(n + 1) for j in range(n + 1)]
    faces = []
    for i in range(n):
        for j in range(n):
            a = i * (n + 1) + j + 1
            faces.append(f"f {a} {a + 1} {a + n + 2} {a + n + 1}")
    dense = make_home(tmp_path / "dense.sh3d")
    with zipfile.ZipFile(dense, "a") as archive:
        archive.writestr("3/dense.obj", "\n".join(rows + faces))
    text = HOME_XML.replace("model='1/table.obj'/>", "model='3/dense.obj'/>")
    rebuilt = tmp_path / "dense2.sh3d"
    with zipfile.ZipFile(dense) as source, zipfile.ZipFile(rebuilt, "w") as target:
        for info in source.infolist():
            target.writestr(info.filename, text if info.filename == "Home.xml" else source.read(info))
    full = build_scene3d(read_home(rebuilt), zipfile.ZipFile(rebuilt))
    capped = build_scene3d(read_home(rebuilt), zipfile.ZipFile(rebuilt), max_triangles=5_000)
    assert full.triangles > 28_000
    assert capped.triangles <= 5_000 and capped.simplified >= 1
    assert "Table" in nodes_by_name(capped)


def test_cache_reuses_the_conversion(home_file, tmp_path):
    cache = tmp_path / "cache"
    first = cached_home_glb(home_file, cache, "abc")
    assert len(list(cache.glob("*.glb"))) == 1
    assert cached_home_glb(home_file, cache, "abc") == first


# --------------------------------------------------------------------------- #
# Wiring
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_route_converts_an_uploaded_home(client, home_file):
    response = client.post("/api/auth/register", json={"username": "anna", "password": "segreta123-test-passphrase",
                                                       "display_name": "anna"})
    owner = {"Authorization": f"Bearer {response.json()['token']}"}
    chat = client.post("/api/conversations", json={}, headers=owner).json()
    info = client.post("/api/files/upload", data={"conversation_id": chat["id"]},
                       files={"file": ("flat.sh3d", home_file.read_bytes())}, headers=owner).json()
    response = client.get(f"/api/files/{info['id']}/model.glb", headers=owner)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "model/gltf-binary"
    assert [node["name"] for node in glb_json(response.content)["nodes"]][:2] == ["Walls", "Floor · Living"]
    assert client.get(f"/api/files/{info['id']}/model.glb").status_code == 404     # a guest: nothing revealed


def test_inspect_offers_the_3d_viewer(services, home_file):
    import asyncio

    from engine.tools.files.inspect import InspectFileTool
    from tests.unit.formats.cad.test_cad_sh3d_wiring import _context

    result = asyncio.run(InspectFileTool().run({"path": str(home_file)}, _context(services)))
    assert result.ok
    assert sorted(f.suffix for f in result.files) == [".png", ".svg"]          # the 2D plan stays
    card = (result.cards or [None])[0] or result.preview
    assert card and card["file_name"] == "flat.sh3d" and card["format"] == "sh3d" and card.get("preview_id")


# --------------------------------------------------------------------------- #
# The browser viewer
# --------------------------------------------------------------------------- #

def test_viewer_groups_the_primitives_of_a_piece(home_file):
    import shutil

    if shutil.which("node") is None:
        pytest.skip("node not available")
    from tests.unit.formats.mesh3d.test_viewer3d_interface import run_node

    target = home_file.with_suffix(".glb")
    target.write_bytes(home_glb(home_file)[0])
    out = run_node(f"""
import {{ readFileSync }} from "node:fs";
const m = await import("__JS__/utils/mesh3d.js");
const v = await import("__JS__/components/model3d_viewer.js");
const b = readFileSync({json.dumps(str(target))});
const scene = m.prepareScene(m.parseGLB(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength)));
console.log(JSON.stringify({{ groups: [...new Set(scene.parts.map((p) => p.group))].length,
  labels: [...new Set(scene.parts.map((p) => p.label))], mesh: v.isMeshFileName("casa.SH3D") }}));
""")
    assert out["groups"] == 7 and out["mesh"] is True
    assert out["labels"] == ["Walls", "Floor · Living", "Door", "Window", "Table", "Table (2)", "Chest"]
