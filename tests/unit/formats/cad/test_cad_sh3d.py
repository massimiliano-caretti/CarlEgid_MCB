"""
Sweet Home 3D homes (engine/formats/cad/sh3d): read from Home.xml only (two levels, rooms, round and straight walls,
doors, furniture in groups), measured (shoelace areas, perimeters, the room each piece stands in), drawn (PNG + SVG),
recognised by name and by content, and refused safely (pre-5.3 files, malformed zips, oversized entries, entity
declarations). All files are synthetic, built in tmp_path.
"""

from __future__ import annotations

import math
import zipfile
from pathlib import Path

import pytest

from engine.formats.cad import cad_kind, sh3d
from engine.formats.cad.sh3d.model import Wall, point_in_polygon, polygon_area

HOME_XML = """<?xml version='1.0'?>
<home version='7200' name='test.sh3d' wallHeight='250.0'>
  <compass x='-100' y='50' diameter='100' northDirection='1.5707964' longitude='0.2' latitude='0.8' timeZone='UTC'/>
  <level id='level0' name='Ground' elevation='0' floorThickness='12' height='250' elevationIndex='0'/>
  <level id='level1' name='First' elevation='262' floorThickness='12' height='240' elevationIndex='0'/>
  <pieceOfFurniture level='level0' name='Bed' catalogId='x#bed' x='150' y='100' width='140' depth='200' height='50'/>
  <pieceOfFurniture level='level0' name='Wardrobe' x='450' y='100' width='100' depth='60' height='200'
      angle='1.5707964'/>
  <doorOrWindow level='level0' name='Door' catalogId='x#door' x='150' y='0' width='90' depth='20' height='210'
      wallThickness='1'><sash xAxis='0' yAxis='1' width='1' startAngle='0' endAngle='-1.5707964'/></doorOrWindow>
  <doorOrWindow level='level0' name='Pane' x='500' y='200' width='80' depth='20' height='120' elevation='90'
      angle='1.5707964'/>
  <furnitureGroup level='level1' name='Desk set' x='100' y='100' width='120' depth='60' height='75'>
    <pieceOfFurniture name='Desk' x='100' y='100' width='120' depth='60' height='75'/>
    <pieceOfFurniture name='Chair' x='100' y='140' width='45' depth='45' height='90'/>
  </furnitureGroup>
  <pieceOfFurniture level='level1' name='Plant' x='900' y='900' width='30' depth='30' height='80'/>
  <wall id='w0' level='level0' xStart='0' yStart='0' xEnd='500' yEnd='0' thickness='20'/>
  <wall id='w1' level='level0' xStart='500' yStart='0' xEnd='500' yEnd='400' thickness='20' height='270'/>
  <wall id='w2' level='level0' xStart='500' yStart='400' xEnd='0' yEnd='400' thickness='10'
      arcExtent='3.1415927'/>
  <wall id='w3' level='level1' xStart='0' yStart='0' xEnd='300' yEnd='0' thickness='15'/>
  <room level='level0' name='Bedroom' areaVisible='true'>
    <point x='0' y='0'/><point x='300' y='0'/><point x='300' y='400'/><point x='0' y='400'/>
  </room>
  <room level='level0' name='Closet'>
    <point x='300' y='0'/><point x='500' y='0'/><point x='500' y='400'/><point x='300' y='400'/>
  </room>
  <room level='level1' name='Study'>
    <point x='0' y='0'/><point x='300' y='0'/><point x='300' y='300'/><point x='0' y='300'/>
  </room>
  <label level='level0' x='50' y='50'><text>North side</text></label>
</home>
"""


def make_sh3d(path: Path, entries: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return path


@pytest.fixture
def home_file(tmp_path):
    return make_sh3d(tmp_path / "house.sh3d", {"Home": b"\xac\xed\x00\x05", "Home.xml": HOME_XML,
                                               "ContentDigests": "x", "0": b"texture"})


def test_levels_rooms_walls_and_pieces_are_measured(home_file):
    home = sh3d.read_home(home_file)
    data = sh3d.summary(home)
    assert [level["name"] for level in data["levels"]] == ["Ground", "First"]
    ground, first = data["levels"]
    assert ground["elevation_m"] == 0 and first["elevation_m"] == 2.62 and first["height_m"] == 2.4
    assert ground["floor_area_m2"] == 20.0 and first["floor_area_m2"] == 9.0         # 12 + 8 m², 9 m²
    rooms = {room["name"]: room for room in data["rooms"]}
    assert rooms["Bedroom"]["area_m2"] == 12.0 and rooms["Bedroom"]["perimeter_m"] == 14.0
    assert rooms["Study"]["level"] == "First"
    walls = data["walls"]
    # 5 + 4 + a half circle of diameter 5 m (pi x 2.5) + 3
    assert walls["count"] == 4 and walls["round"] == 1
    assert walls["total_length_m"] == pytest.approx(12 + math.pi * 2.5, abs=0.01)
    assert walls["thickness_m"] == [0.1, 0.15, 0.2] and walls["height_m"] == [2.5, 2.7]
    furniture = {piece["name"]: piece for piece in data["furniture"]}
    assert furniture["Bed"]["room"] == "Bedroom" and furniture["Bed"]["width_m"] == 1.4
    assert furniture["Wardrobe"]["room"] == "Closet"
    assert furniture["Desk"]["level"] == "First" and furniture["Desk"]["group"] == "Desk set"
    assert furniture["Chair"]["room"] == "Study"                       # inherits the group's level
    assert furniture["Plant"]["room"] is None
    openings = {item["name"]: item for item in data["doors_windows"]}
    # the compass turns north a quarter turn clockwise: the plan's top is west, its right side north
    assert openings["Door"]["kind"] == "door" and openings["Door"]["where"] == "in the west wall of Bedroom"
    assert openings["Pane"]["kind"] == "window" and openings["Pane"]["where"] == "in the north wall of Closet"
    assert data["compass"]["north_deg_clockwise_from_plan_top"] == 90.0
    assert data["compass"]["latitude_deg"] == pytest.approx(math.degrees(0.8), abs=1e-3)
    assert data["format"].endswith("version 7.2)")
    assert data["other"] == {"labels": 1, "furniture_groups": 1}


def test_text_and_one_line_description(home_file):
    text = sh3d.describe_home(sh3d.read_home(home_file))
    assert "Bedroom [Ground]: 12 m², perimeter 14 m" in text
    assert "- Bed: 1.4 x 2 x 0.5 m, in Bedroom, level Ground" in text
    assert "north 90° clockwise" in text
    assert "Doors and windows (2; north from the home's compass):" in text
    assert "- Door: 0.9 x 0.2 x 2.1 m, door in the west wall of Bedroom" in text
    line = sh3d.short_description(home_file)
    assert line == ("Sweet Home 3D home: 2 levels, 3 rooms (29.0 m²), 4 walls, 2 doors/windows, "
                    "5 pieces of furniture")


def test_plan_is_drawn_as_png_and_svg(home_file, tmp_path):
    from PIL import Image

    home = sh3d.read_home(home_file)
    png = sh3d.render_png(home, tmp_path / "out" / "plan.png", width=800)
    with Image.open(png) as image:
        assert image.width == 800 and image.height > 400            # two panels stacked
    svg = sh3d.render_svg(home, tmp_path / "out" / "plan.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg") and "Bedroom" in svg and "12.00 m²" in svg
    assert "<title>D1 Door: in the west wall of Bedroom</title>" in svg and ">W1</text>" in svg
    assert ">Bed</text>" in svg and "rotate(90.0)" in svg                 # names inside, turned with the piece
    assert "1 Plant" not in svg
    from xml.etree import ElementTree
    ElementTree.fromstring(svg)                                      # well formed


def test_recognised_by_extension_and_by_content(home_file, tmp_path):
    assert cad_kind(home_file) == "sh3d"
    renamed = make_sh3d(tmp_path / "copy.zip", {"Home.xml": HOME_XML})
    assert cad_kind(renamed) == "sh3d"
    other = make_sh3d(tmp_path / "other.zip", {"readme.txt": "x"})
    assert cad_kind(other) is None
    office = make_sh3d(tmp_path / "doc.docx", {"Home.xml": HOME_XML})
    assert not sh3d.is_sh3d_file(office)                             # other zip formats are never sniffed


def test_file_saved_before_5_3_is_told_to_be_re_saved(tmp_path):
    old = make_sh3d(tmp_path / "old.sh3d", {"Home": b"\xac\xed\x00\x05sr\x00", "0": b"model"})
    with pytest.raises(sh3d.OldSh3dFile, match="older than 5.3"):
        sh3d.read_home(old)
    assert "re-save" in sh3d.short_description(old)
    raw = tmp_path / "raw.sh3d"
    raw.write_bytes(b"\xac\xed\x00\x05sr\x00")                      # a bare Java stream: never deserialised
    with pytest.raises(sh3d.OldSh3dFile):
        sh3d.read_home(raw)


def test_malformed_and_hostile_files_are_refused(tmp_path):
    broken = tmp_path / "broken.sh3d"
    broken.write_bytes(b"PK\x03\x04 not really a zip")
    with pytest.raises(sh3d.Sh3dError):
        sh3d.read_home(broken)
    empty = make_sh3d(tmp_path / "empty.sh3d", {"notes.txt": "x"})
    with pytest.raises(sh3d.Sh3dError, match="no Home.xml"):
        sh3d.read_home(empty)
    bad_xml = make_sh3d(tmp_path / "bad.sh3d", {"Home.xml": "<home><wall"})
    with pytest.raises(sh3d.Sh3dError, match="malformed"):
        sh3d.read_home(bad_xml)
    bomb = ("<?xml version='1.0'?><!DOCTYPE home [<!ENTITY a 'aaaaaaaa'><!ENTITY b '&a;&a;&a;&a;'>]>"
            "<home name='&b;'/>")
    with pytest.raises(sh3d.Sh3dError, match="entity"):
        sh3d.read_home(make_sh3d(tmp_path / "bomb.sh3d", {"Home.xml": bomb}))
    wrong_root = make_sh3d(tmp_path / "root.sh3d", {"Home.xml": "<plan/>"})
    with pytest.raises(sh3d.Sh3dError, match="no <home>"):
        sh3d.read_home(wrong_root)


def test_oversized_entry_and_file_are_refused(tmp_path):
    padded = HOME_XML.replace("<home ", "<home " + " " * 5000, 1)
    big = make_sh3d(tmp_path / "big.sh3d", {"Home.xml": padded})
    with pytest.raises(sh3d.Sh3dError, match="too large"):
        sh3d.read_home(big, max_xml_bytes=4096)
    with pytest.raises(sh3d.Sh3dError, match="larger than"):
        sh3d.read_home(big, max_bytes=100)
    # a highly compressed huge entry is stopped by the archive budget before anything is read
    bomb = make_sh3d(tmp_path / "zipbomb.sh3d", {"Home.xml": HOME_XML, "1": b"\0" * (40 * 1024 * 1024)})
    with pytest.raises(sh3d.Sh3dError, match="ratio|refused"):
        sh3d.read_home(bomb)


def test_openings_without_compass_take_the_plan_top_as_north(tmp_path):
    xml = HOME_XML.replace(HOME_XML[HOME_XML.index("  <compass"):HOME_XML.index("  <level")], "")
    home = sh3d.read_home(make_sh3d(tmp_path / "n.sh3d", {"Home.xml": xml}))
    text = sh3d.describe_home(home)
    assert "the top of the plan is taken as north" in text and "door in the north wall of Bedroom" in text
    assert "window in the east wall of Closet" in text


def test_geometry_helpers():
    square = [(0, 0), (100, 0), (100, 100), (0, 100)]
    assert polygon_area(square) == 10_000 and polygon_area(square[::-1]) == 10_000
    assert point_in_polygon((50, 50), square) and not point_in_polygon((150, 50), square)
    straight = Wall((0, 0), (300, 400), 10)
    assert straight.length == 500 and len(straight.outline()) == 4
    quarter = Wall((0, 0), (100, 100), 10, arc_extent=math.pi / 2)
    assert quarter.length == pytest.approx(math.pi / 2 * 100, rel=1e-6)
    line = quarter.centre_line()
    assert line[0] == pytest.approx((0, 0), abs=1e-6) and line[-1] == pytest.approx((100, 100), abs=1e-6)
