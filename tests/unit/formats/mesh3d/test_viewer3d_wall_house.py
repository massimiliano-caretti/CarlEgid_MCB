"""
Walls with doors and windows, roofs, and a house end to end (engine/formats/mesh3d/primitives.py wall / roof,
engine/formats/mesh3d/scene.py, engine/tools/media/model3d.py):

  - a wall with openings is ONE watertight, consistently oriented mesh; its volume is the full wall minus the openings;
    a segment through the centre of an opening crosses no triangle (a real hole), one through the wall crosses two;
  - the openings survive the rotation and placement of the scene (a side wall rotated 90 degrees);
  - invalid openings (overlapping, outside the wall, touching) are refused with a readable message;
  - gable and hip roofs are closed solids with the exact volume (prism, pyramid, hip);
  - create_3d_model builds a house (floor slab, 4 walls with a door and windows, gable roof, chimney): STL + GLB +
    PNG preview, the door is a hole in the printed STL, every part watertight, the model on the bed (z = 0), and a
    "model3d" card (Open in 3D viewer) naming the GLB by its id in the chat; with model3d.open_viewer the same
    information is a preview the right panel opens at once, and the text the model reads is identical either way.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest

from engine.formats.mesh3d import primitives as prim
from engine.formats.mesh3d import scene as sc
from engine.formats.mesh3d.mesh import as_part, part_stats
from engine.formats.mesh3d.readers import read_model


def segment_hits(triangles: np.ndarray, start, end) -> int:
    """How many triangles the segment start -> end crosses (Moller-Trumbore, both sides)."""
    origin = np.asarray(start, dtype=np.float64)
    direction = np.asarray(end, dtype=np.float64) - origin
    v0, v1, v2 = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    p = np.cross(direction, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = origin - v0
    u = np.einsum("ij,ij->i", s, p) * inv
    q = np.cross(s, e1)
    v = (q @ direction) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= 1)
    return int(hit.sum())


def stats(vertices, faces):
    return part_stats(as_part("p", vertices, faces))


# --------------------------------------------------------------------------- #
# Wall primitive
# --------------------------------------------------------------------------- #

DOOR = (40.0, 0.0, 20.0, 35.0)              # offset, bottom, width, height
WINDOW = (8.0, 25.0, 14.0, 14.0)
WINDOW_2 = (75.0, 25.0, 14.0, 14.0)


@pytest.mark.parametrize("openings", [[], [DOOR], [WINDOW], [DOOR, WINDOW, WINDOW_2], [(40.0, 0.0, 20.0, 60.0)],
                                      [(0.0, 20.0, 15.0, 20.0)], [(85.0, 40.0, 15.0, 20.0)]])
def test_wall_is_one_watertight_mesh_with_the_openings_removed(openings):
    length, height, thickness = 100.0, 60.0, 4.0
    vertices, faces = prim.wall(length, height, thickness, openings)
    result = stats(vertices, faces)
    assert result.watertight and result.manifold and result.oriented and not result.inverted
    assert result.degenerate == 0
    expected = length * height * thickness - sum(w * h * thickness for _, _, w, h in openings)
    assert result.volume == pytest.approx(expected, rel=1e-9)
    # The frame is the full wall, centred
    assert np.allclose(vertices.min(axis=0), [-50, -2, -30]) and np.allclose(vertices.max(axis=0), [50, 2, 30])


def test_a_segment_through_an_opening_crosses_nothing_and_one_through_the_wall_crosses_two():
    vertices, faces = prim.wall(100.0, 60.0, 4.0, [DOOR, WINDOW])
    triangles = vertices[faces]
    for offset, bottom, width, tall in (DOOR, WINDOW):
        x = offset + width / 2 - 50.0
        z = bottom + tall / 2 - 30.0
        assert segment_hits(triangles, (x, -10, z), (x, 10, z)) == 0
        # the edge of the hole is a face too: a segment along X inside the opening meets its two jambs
        assert segment_hits(triangles, (x - width, 0, z), (x + width, 0, z)) >= 2
    assert segment_hits(triangles, (20, -10, 0), (20, 10, 0)) == 2           # solid wall: front and back face


def test_openings_are_validated():
    with pytest.raises(prim.ShapeError, match="overlap or touch"):
        prim.wall(100, 60, 4, [(10, 10, 20, 20), (25, 15, 20, 20)])
    with pytest.raises(prim.ShapeError, match="overlap or touch"):
        prim.wall(100, 60, 4, [(10, 10, 20, 20), (30, 30, 10, 10)])          # corner to corner
    with pytest.raises(prim.ShapeError, match="does not fit"):
        prim.wall(100, 60, 4, [(90, 10, 20, 20)])
    with pytest.raises(prim.ShapeError, match="no wall"):
        prim.wall(100, 60, 4, [(0, 0, 100, 60)])
    with pytest.raises(sc.SceneError, match="opening 1 width"):
        sc.build_scene({"parts": [{"shape": "wall", "length": 50, "openings": [{"offset": 5, "height": 10}]}]})
    with pytest.raises(sc.SceneError, match="openings must be a list"):
        sc.build_scene({"parts": [{"shape": "wall", "openings": "door"}]})


def test_scene_wall_accepts_center_and_keeps_the_hole_after_rotation():
    scene = sc.build_scene({"parts": [{"name": "side", "shape": "wall", "length": 80, "height": 50, "thickness": 3,
                                       "position": [40, 0, 25], "rotation": [0, 0, 90],
                                       "openings": [{"center": 40, "bottom": 20, "width": 16, "height": 12}]}]})
    part = scene.parts[0]
    assert part.params["openings"][0]["offset"] == pytest.approx(32)
    assert part.thickness == pytest.approx(3)
    triangles = part.vertices[part.faces]
    # Rotated 90 degrees: the wall runs along Y at x = 40; the window centre is at y = 0, z = 26
    assert segment_hits(triangles, (30, 0, 26), (50, 0, 26)) == 0
    assert segment_hits(triangles, (30, 20, 26), (50, 20, 26)) == 2
    assert part_stats(as_part("side", part.vertices, part.faces)).watertight


# --------------------------------------------------------------------------- #
# Roof primitive
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("length, width, style, volume", [
    (100, 80, "gable", 100 * 80 * 30 / 2),
    (80, 80, "hip", 80 * 80 * 30 / 3),                                 # square base: a pyramid
    (100, 80, "hip", 80 * 30 / 2 * 20 + 80 * 80 * 30 / 3),               # ridge 20 long: prism + the two hip ends
    (60, 90, "hip", 60 * 30 / 2 * 30 + 60 * 60 * 30 / 3),                # ridge along Y
])
def test_roofs_are_closed_solids_with_the_exact_volume(length, width, style, volume):
    vertices, faces = prim.roof(length, width, 30, style)
    result = stats(vertices, faces)
    assert result.watertight and result.oriented and not result.inverted
    assert result.volume == pytest.approx(volume)
    assert np.allclose(vertices.max(axis=0) - vertices.min(axis=0), [length, width, 30])


def test_roof_in_a_scene_and_unknown_style():
    scene = sc.build_scene({"parts": [{"shape": "roof", "size": [106, 86, 30], "style": "gable", "position": [0, 0, 78]}]})
    assert scene.parts[0].params == {"shape": "roof", "size": [106.0, 86.0, 30.0], "style": "gable"}
    assert scene.parts[0].vertices[:, 2].min() == pytest.approx(63)
    with pytest.raises(sc.SceneError, match="unknown style"):
        sc.build_scene({"parts": [{"shape": "roof", "style": "dome"}]})


# --------------------------------------------------------------------------- #
# A house through the tool
# --------------------------------------------------------------------------- #

HOUSE = {"name": "house", "parts": [
    {"name": "floor", "shape": "box", "size": [100, 80, 3], "position": [0, 0, 1.5], "color": "gray"},
    {"name": "front wall", "shape": "wall", "length": 100, "height": 60, "thickness": 3, "position": [0, -38.5, 33],
     "color": "beige", "openings": [{"offset": 42, "bottom": 0, "width": 16, "height": 35},
                                    {"offset": 10, "bottom": 25, "width": 14, "height": 14},
                                    {"offset": 76, "bottom": 25, "width": 14, "height": 14}]},
    {"name": "back wall", "shape": "wall", "length": 100, "height": 60, "thickness": 3, "position": [0, 38.5, 33],
     "color": "beige", "openings": [{"offset": 20, "bottom": 25, "width": 14, "height": 14}]},
    {"name": "left wall", "shape": "wall", "length": 74, "height": 60, "thickness": 3, "position": [-48.5, 0, 33],
     "rotation": [0, 0, 90], "color": "beige", "openings": [{"center": 37, "bottom": 25, "width": 14, "height": 14}]},
    {"name": "right wall", "shape": "wall", "length": 74, "height": 60, "thickness": 3, "position": [48.5, 0, 33],
     "rotation": [0, 0, 90], "color": "beige"},
    {"name": "roof", "shape": "roof", "size": [106, 86, 30], "style": "gable", "position": [0, 0, 78], "color": "red"},
    {"name": "chimney", "shape": "box", "size": [8, 8, 20], "position": [25, 15, 88], "color": "brown"},
]}


def make_context(services, conversation_id):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_create(services, arguments, conversation_id):
    from engine.tools.media.model3d import Create3DModelTool

    context = make_context(services, conversation_id)
    return asyncio.run(Create3DModelTool().run(arguments, context)), context


def test_house_end_to_end(services):
    chat = services.conversations.create_conversation(title="house")
    result, context = run_create(services, {"scene": HOUSE, "formats": ["stl", "glb"]}, chat["id"])
    assert result.ok, result.output
    names = {path.name for path in result.files}
    assert names == {"house.stl", "house.glb", "house_preview.png"}
    assert "wall" in result.output and "watertight parts: 7 of 7" in result.output

    stl = read_model(context.workspace / "outputs" / "house.stl")
    triangles = stl.triangles()
    assert triangles[:, :, 2].min() == pytest.approx(0, abs=1e-4)            # on the bed
    # The STL is printed on the bed centre (110, 110): the door centre is at x 110, z 3 + 17.5
    door_z = 3 + 17.5
    assert segment_hits(triangles, (110, 110 - 45, door_z), (110, 110 - 35, door_z)) == 0
    assert segment_hits(triangles, (110 - 30, 110 - 45, door_z), (110 - 30, 110 - 35, door_z)) == 2   # wall beside it

    glb = read_model(context.workspace / "outputs" / "house.glb")
    assert [p.name for p in glb.parts] == [p["name"] for p in HOUSE["parts"]]
    assert all(part_stats(p).watertight for p in glb.parts)

    card = result.cards[0]
    assert card["kind"] == "model3d" and card["format"] == "glb" and card["name"] == "house"
    registered = services.files.get(card["file_id"])
    assert registered["conversation_id"] == chat["id"] and Path(registered["path"]).name == "house.glb"
    assert Path(services.files.get(card["preview_id"])["path"]).name == "house_preview.png"
    assert result.preview is None


def test_the_viewer_card_or_preview_never_changes_what_the_model_reads(services):
    chat = services.conversations.create_conversation(title="cube")
    cube = {"name": "cube", "parts": [{"shape": "box", "size": 10}]}
    card_result, context = run_create(services, {"scene": cube, "formats": ["stl"]}, chat["id"])
    # Deletion guard (I59): a second create never replaces the first delivery (it would be cube_2.stl); to compare
    # the two settings on the very same names, the first call's files are taken away as the user could do
    for made in (context.workspace / "outputs").glob("cube*"):
        made.unlink()
    services.settings.model3d.open_viewer = True
    try:
        open_result, _ = run_create(services, {"scene": cube, "formats": ["stl"]}, chat["id"])
    finally:
        services.settings.model3d.open_viewer = False
    assert card_result.output == open_result.output
    assert card_result.cards[0]["format"] == "stl" and card_result.preview is None
    assert open_result.cards is None
    assert open_result.preview["kind"] == "preview" and open_result.preview["preview_kind"] == "model3d"
    assert open_result.preview["file_id"] == card_result.cards[0]["file_id"]      # same chat, same file: same row


def test_no_card_without_a_mesh_format(services):
    chat = services.conversations.create_conversation(title="script")
    result, _ = run_create(services, {"scene": {"parts": [{"shape": "box"}]}, "formats": ["blender"]}, chat["id"])
    assert result.ok and result.cards is None and result.preview is None


def test_blender_script_carries_walls_and_roofs_as_flat_meshes(services):
    scene = sc.build_scene(HOUSE)
    script = sc.blender_script(scene, sc.ground_offset(scene))
    assert '"shape": "wall"' in script and '"shape": "roof"' in script and '"vertices"' in script
    assert 'shape not in ("box", "extrude", "wall", "roof")' in script


def test_inspect_file_on_a_3d_file_gives_the_viewer_card(services, tmp_path):
    from engine.tools.media.model3d import inspect_3d

    chat = services.conversations.create_conversation(title="inspect")
    scene = sc.build_scene({"parts": [{"shape": "box", "size": 10}]})
    path = sc.write_stl(scene.model(), tmp_path / "part.stl")
    context = make_context(services, chat["id"])
    result = asyncio.run(inspect_3d(path, context))
    card = result.cards[0]
    info = services.files.get(card["file_id"])
    assert info["path"] == str(path) and info["origin"] == "inspected" and info["conversation_id"] == chat["id"]
    assert card["preview_id"]
    # Inside an archive (temporary copy, no preview): no card
    assert asyncio.run(inspect_3d(path, context, preview=False)).cards is None


def test_tool_description_teaches_the_house_and_stays_honest():
    from engine.tools.media.model3d import Create3DModelTool

    description = Create3DModelTool.description
    for word in ("wall", "openings", "roof", "gable", "House", "door", "chimney", "simple solids"):
        assert word in description
    assert len(description) < 2600


def test_settings_default_keeps_the_card(isolated_settings):
    assert isolated_settings.model3d.open_viewer is False
