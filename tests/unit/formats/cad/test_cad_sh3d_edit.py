"""
sh3d_edit (engine/formats/cad/sh3d/edit.py, save.py, xml_splice.py, engine/tools/formats/sh3d_edit.py): every operation
on a synthetic home, written as a NEW "<name> (CarlEgid n).sh3d" beside it.

  - the original file is byte for byte unchanged; the copies count up and never overwrite one another;
  - every archive entry is copied unchanged except Home.xml (edited) and Home (left out, so Sweet Home 3D reads the
    edited Home.xml), ContentDigests included; an added box brings its model and icon as new numbered entries;
  - Home.xml changes only where it was edited: untouched lines, unknown attributes and quote styles stay;
  - pieces by name, "Name (2)", or id; walls by number; rooms by name or "the unnamed room of ..."; wrong names,
    bad numbers and unknown ops refuse the whole call, writing nothing;
  - the tool: summary + plan + the 3D viewer opened on the new file, the original unchanged; offered by keyword.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import zipfile
from pathlib import Path

import pytest

from engine.formats.cad.sh3d import read_home
from engine.formats.cad.sh3d.edit import EditError, apply_operations
from engine.formats.cad.sh3d.save import edit_home, new_copy_path
from engine.formats.cad.sh3d.xml_splice import Splicer

HOME_XML = """<?xml version='1.0'?>
<home version='7200' name='flat.sh3d' wallHeight='250.0' futureAttribute="keep &amp; me">
  <level id='L0' name='Ground' elevation='0' floorThickness='12' height='250' elevationIndex='0'/>
  <wall id='w0' level='L0' xStart='0' yStart='0' xEnd='400' yEnd='0' thickness='10' pattern='hatchUp'/>
  <wall id='w1' level='L0' xStart='400' yStart='0' xEnd='400' yEnd='300' thickness='10'/>
  <room level='L0' name='Living'>
    <point x='0' y='0'/><point x='400' y='0'/><point x='400' y='300'/><point x='0' y='300'/>
  </room>
  <room level='L0'>
    <point x='400' y='0'/><point x='500' y='0'/><point x='500' y='100'/><point x='400' y='100'/>
  </room>
  <pieceOfFurniture id='p1' level='L0' name='Chair' model='1/chair.obj' icon='2' x='100' y='100' width='40'
      depth='40' height='90' customFlag='yes'/>
  <pieceOfFurniture id='p2' level='L0' name='Chair' model='1/chair.obj' icon='2' x='200' y='100' width='40'
      depth='40' height='90'><texture name='Oak' image='3' width='20' height='20'/></pieceOfFurniture>
  <furnitureGroup level='L0' name='Desk set' x='300' y='200' width='100' depth='50' height='75'>
    <pieceOfFurniture id='p3' name='Desk' model='1/chair.obj' icon='2' x='300' y='200' width='100' depth='50'
        height='75'/>
  </furnitureGroup>
  <doorOrWindow id='d1' level='L0' name='Door' model='1/chair.obj' icon='2' x='100' y='0' width='90' depth='10'
      height='210'/>
</home>
"""
CHAIR_OBJ = "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 1\nf 1 2 3\nf 1 3 4\n"


def make_home(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Home", b"\xac\xed\x00\x05old java copy")
        archive.writestr("Home.xml", HOME_XML)
        archive.writestr("ContentDigests", "ContentDigests-Version: 1.0\n\nName: 1/chair.obj\nSHA-1-Digest: x\n")
        archive.writestr("1/", b"")
        archive.writestr("1/chair.obj", CHAIR_OBJ)
        archive.writestr("2", b"icon png")
        archive.writestr("3", b"texture jpg")
    return path


@pytest.fixture
def home_file(tmp_path):
    return make_home(tmp_path / "flat.sh3d")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def edited_xml(path: Path) -> str:
    return zipfile.ZipFile(path).read("Home.xml").decode()


# --------------------------------------------------------------------------- #
# The new file
# --------------------------------------------------------------------------- #

def test_copy_beside_the_original_which_never_changes(home_file):
    before = digest(home_file)
    first, log = edit_home(home_file, [{"op": "move", "piece": "Chair", "dx": 15}])
    assert first.name == "flat (CarlEgid 1).sh3d" and first.parent == home_file.parent
    assert log == ["moved 'Chair': x 115"]
    second, _ = edit_home(first, [{"op": "rename_room", "room": "Living", "name": "Lounge"}])
    third, _ = edit_home(home_file, [{"op": "rotate", "piece": "Desk", "angle": 30}])
    assert second.name == "flat (CarlEgid 2).sh3d" and third.name == "flat (CarlEgid 3).sh3d"
    assert digest(home_file) == before
    assert digest(first) != digest(second)
    assert new_copy_path(home_file).name == "flat (CarlEgid 4).sh3d"


def test_entries_copied_unchanged_and_home_left_out(home_file):
    target, _ = edit_home(home_file, [{"op": "add_piece", "x": 50, "y": 60, "width": 30, "depth": 20, "height": 40,
                                       "color": "#ff0000", "name": "Trunk"}])
    original, copy = zipfile.ZipFile(home_file), zipfile.ZipFile(target)
    names = copy.namelist()
    assert "Home" not in names and names[0] == "Home.xml"
    for name in ("ContentDigests", "1/", "1/chair.obj", "2", "3"):
        assert copy.read(name) == original.read(name)
    new = sorted(set(names) - set(original.namelist()))
    assert new == ["4", "5"]                                     # the box model and its icon, numbered on
    assert copy.read("4").startswith(b"# A box made by CarlEgid") and copy.read("5")[:4] == b"\x89PNG"
    trunk = next(piece for piece in read_home(target).pieces if piece.name == "Trunk")
    assert (trunk.model, trunk.color, trunk.level) == ("4", 0xFFFF0000, "L0")
    assert (trunk.x, trunk.y, trunk.width, trunk.depth, trunk.height) == (50, 60, 30, 20, 40)


def test_xml_changes_only_where_edited(home_file):
    target, _ = edit_home(home_file, [{"op": "move", "piece": "Chair (2)", "x": 250},
                                      {"op": "wall", "wall": 2, "height": 300}])
    before, after = HOME_XML.splitlines(), edited_xml(target).splitlines()
    changed = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(before) == len(after) and len(changed) == 2
    assert changed[0][1] == "  <wall id='w1' level='L0' xStart='400' yStart='0' xEnd='400' yEnd='300' thickness='10' height='300'/>"
    assert changed[1][1] == "  <pieceOfFurniture id='p2' level='L0' name='Chair' model='1/chair.obj' icon='2' x='250' y='100' width='40'"
    assert 'futureAttribute="keep &amp; me"' in after[1] and "customFlag='yes'" in edited_xml(target)


# --------------------------------------------------------------------------- #
# Operations
# --------------------------------------------------------------------------- #

def test_every_operation(home_file):
    target, log = edit_home(home_file, [
        {"op": "move", "piece": "p1", "x": 120, "y": 130, "elevation": 5},
        {"op": "rotate", "piece": "Chair", "by": 90},
        {"op": "rotate", "piece": "Chair", "by": 45},
        {"op": "resize", "piece": "Desk", "scale": 2},
        {"op": "color", "piece": "Chair (2)", "color": "blue"},
        {"op": "add_piece", "copy_of": "Desk", "x": 10, "y": 20, "name": "Desk copy", "angle": 90},
        {"op": "remove_piece", "piece": "Door"},
        {"op": "rename_room", "room": "the unnamed room of 1.0 m²", "name": "Closet"},
        {"op": "wall", "wall": "w0", "thickness": 15, "height": 260, "height_at_end": 280},
        {"op": "add_wall", "x_start": 0, "y_start": 300, "x_end": 400, "y_end": 300, "thickness": 12},
    ])
    home = read_home(target)
    pieces = {piece.name: piece for piece in home.pieces}
    assert len(log) == 10 and "Door" not in pieces
    first = next(piece for piece in home.pieces if piece.catalog_id == "" and piece.x == 120)
    assert (first.y, first.elevation) == (130, 5) and first.angle == pytest.approx(math.radians(135))
    assert pieces["Desk"].width == 200 and pieces["Desk"].height == 150
    chairs = [piece for piece in home.pieces if piece.name == "Chair"]
    assert chairs[1].color == 0xFF2F6FD0 and "<texture name='Oak'" not in edited_xml(target)
    copy = pieces["Desk copy"]
    assert (copy.x, copy.y, copy.level, copy.width) == (10, 20, "L0", 200)       # level of its group, new size
    assert copy.angle == pytest.approx(math.pi / 2)
    assert [room.name for room in home.rooms] == ["Living", "Closet"]
    assert (home.walls[0].thickness, home.walls[0].height, home.walls[0].height_at_end) == (15, 260, 280)
    assert len(home.walls) == 3 and home.walls[2].level == "L0" and home.walls[2].thickness == 12
    ids = [element for element in edited_xml(target).split("id='")[1:]]
    assert len({chunk.split("'")[0] for chunk in ids}) == len(ids)                # every id unique


@pytest.mark.parametrize("operation, message", [
    ({"op": "move", "piece": "Sofa", "x": 1}, "no piece called 'Sofa'"),
    ({"op": "move", "piece": "Cha", "x": 1}, r"matches several pieces: Chair, Chair \(2\)"),
    ({"op": "move", "piece": "Desk"}, "move needs"),
    ({"op": "move", "piece": "Desk", "x": "far"}, "must be a number"),
    ({"op": "move", "piece": "Desk", "x": 1e9}, "out of range"),
    ({"op": "resize", "piece": "Desk", "width": -3}, "at least"),
    ({"op": "wall", "wall": 9, "height": 100}, "no wall '9'"),
    ({"op": "rename_room", "room": "Kitchen", "name": "x"}, "no room 'Kitchen'"),
    ({"op": "color", "piece": "Desk", "color": "not-a-colour"}, "not understood"),
    ({"op": "add_piece", "copy_of": "Door", "x": 1, "y": 1}, "doors and windows are not copied"),
    ({"op": "explode"}, "unknown op 'explode'"),
])
def test_bad_operations_write_nothing(home_file, operation, message):
    with pytest.raises(EditError, match=message):
        edit_home(home_file, [{"op": "rename_room", "room": "Living", "name": "Lounge"}, operation])
    assert sorted(path.name for path in home_file.parent.iterdir()) == ["flat.sh3d"]


def test_splicer_keeps_untouched_bytes():
    text = "<home a='1'>\n  <wall id='w' x=\"1\" note='a &gt; b'/>\n</home>"
    splicer = Splicer(text)
    wall = splicer.root.children[0]
    assert wall.get("note") == "a > b"
    splicer.set(wall, "x", 2.5)
    splicer.set(wall, "note", None)
    assert splicer.text() == "<home a='1'>\n  <wall id='w' x=\"2.5\"/>\n</home>"
    assert apply_operations(text, [{"op": "wall", "wall": 1, "height": 3}], set()).xml == (
        "<home a='1'>\n  <wall id='w' x=\"1\" note='a &gt; b' height='3'/>\n</home>")


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

def test_tool_writes_the_copy_and_opens_the_viewer(services, home_file):
    from engine.tools.formats.sh3d_edit import Sh3dEditTool
    from tests.unit.formats.cad.test_cad_sh3d_wiring import _context

    before = digest(home_file)
    result = asyncio.run(Sh3dEditTool().run({"path": str(home_file), "operations": [
        {"op": "move", "piece": "Desk", "dy": 10}]}, _context(services)))
    assert result.ok, result.output
    assert "Edited copy written:" in result.output and "Done: moved 'Desk': y 210" in result.output
    assert "Furniture" in result.output or "furniture" in result.output                 # the new summary
    assert [path.suffix for path in result.files] == [".sh3d", ".png", ".svg"]
    assert result.preview["preview_kind"] == "model3d" and result.preview["file_name"] == "flat (CarlEgid 1).sh3d"
    assert digest(home_file) == before
    refused = asyncio.run(Sh3dEditTool().run({"path": str(home_file), "operations": "[{\"op\": \"nope\"}]"},
                                             _context(services)))
    assert not refused.ok and "nothing written" in refused.output


def test_offered_only_for_sweet_home_requests():
    from engine.agents.tool_choice.tool_selector.keywords import KEYWORD_ONLY_TOOLS, KEYWORD_TOOLS

    assert "sh3d_edit" in KEYWORD_ONLY_TOOLS
    assert any("sh3d_edit" in tools for _, tools in KEYWORD_TOOLS)
