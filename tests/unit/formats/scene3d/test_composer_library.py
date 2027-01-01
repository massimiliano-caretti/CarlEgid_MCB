"""
The 3D scene composer's object library, without Blender (engine/formats/scene3d/library.py, library_words.py and the
pure builders under blender_side/kits/lib_*.py):
  - free names in Italian and English (and a few more languages) find their item, with the colour, material and size
    words of the name; an unknown name becomes a simple shape with a note, never a failure; what a name asks and the
    library cannot make is noted, never dropped in silence: a detail ("con due code") is named, and a part's colour
    or material ("pinne blu", "blue fins", "gambe di metallo") leaves the whole object as it is, with a note;
  - every library item has a procedural builder and every builder an item; each builds a valid mesh of exactly the
    item's size, the same for the same seed, all of them in well under a second;
  - the installed CC0 assets (Poly Haven index) are read when present and change nothing when absent.
"""

from __future__ import annotations

import json
import math
import time

import pytest

from engine.formats.scene3d import assets as assets_mod
from engine.formats.scene3d.blender_side.kits import lib_registry
from engine.formats.scene3d.blender_side.kits.lib_parts import parts_bounds
from engine.formats.scene3d.library import ITEMS, MATERIALS, color_rgb, match_item, resolve


@pytest.mark.parametrize("name, key", [
    ("pesce rosso", "goldfish"), ("goldfish", "goldfish"), ("acquario sferico", "fishbowl"),
    ("boccia per pesci", "fishbowl"), ("tavolo rotondo", "table_round"), ("round table", "table_round"),
    ("tavolo", "table"), ("gatto grigio", "cat"), ("divano blu", "sofa"), ("lampada da terra", "lamp_floor"),
    ("macchina rossa", "car"), ("red car", "car"), ("alberi", "tree"), ("rocce", "rock"), ("cavallo", "horse"),
    ("farfalle", "butterfly"), ("palma", "palm"), ("barca", "boat"), ("pianeta", "planet"), ("luna", "moon"),
    ("tazza", "cup"), ("libro", "book"), ("candela", "candle"), ("bicicletta", "bicycle"), ("uomo", "mannequin"),
    ("une chaise", "chair"), ("ein Hund", "dog"), ("un perro", "dog"),
])
def test_free_names_find_their_item(name, key):
    assert match_item(name)[0] == key


def test_colour_material_and_size_come_from_the_name():
    vase = resolve("piccolo vaso di vetro rosso")
    assert vase.key == "vase" and vase.material == "glass" and vase.color == color_rgb("red")
    assert max(vase.size) < max(ITEMS["vase"].size)
    car = resolve("macchina", color="blu")
    assert car.key == "car" and car.color == color_rgb("blue") and car.size == ITEMS["car"].size
    big = resolve("gatto", size=1.0)
    assert math.isclose(max(big.size), 1.0, rel_tol=1e-3)
    assert color_rgb("#ff0000")[0] == pytest.approx(1.0) and color_rgb("nope") is None


def test_an_unknown_name_is_a_simple_shape_with_a_note():
    found = resolve("zorblax", color="verde")
    assert found.key == "primitive" and found.color == color_rgb("green")
    assert found.notes == ("'zorblax' is not in the object library: drawn as a simple shape",)
    assert resolve("tavolo", material="unobtainium").notes[0].startswith("material 'unobtainium' not known")


@pytest.mark.parametrize("name, key, note", [
    ("pesce rosso con tre code", "goldfish", "not made: 'con tre code' (the library's goldfish is drawn in its usual "
                                             "form)"),
    ("cat with three tails", "cat", "not made: 'with three tails' (the library's cat is drawn in its usual form)"),
    ("tavolo con un cassetto", "table", "not made: 'con un cassetto' (the library's table is drawn in its usual "
                                        "form)"),
    ("pesce rosso nell'acquario", "goldfish", "not made: 'nell acquario' (the library's goldfish is drawn in its "
                                              "usual form)"),
])
def test_a_detail_the_library_cannot_make_is_named(name, key, note):
    found = resolve(name)
    assert found.key == key and found.notes == (note,)
    assert found.color == resolve(key).color


@pytest.mark.parametrize("name, key, part, colour, whole", [
    ("pesce rosso con le pinne blu", "goldfish", "fins", "blue", None),
    ("a goldfish with blue fins", "goldfish", "fins", "blue", None),
    ("gatto con la coda bianca", "cat", "tail", "white", None),
    ("un pesce blu con pinne rosse", "fish", "fins", "red", "blue"),
    ("poisson rouge aux nageoires bleues", "goldfish", "fins", "blue", None),
    ("pez con aletas azules", "fish", "fins", "blue", None),
    ("Katze mit weissem Schwanz", "cat", "tail", "white", None),
    ("pesce rosso con le pinne di colore blu", "goldfish", "fins", "blue", None),
    ("tavolo con le gambe nere", "table", "legs", "black", None),
])
def test_a_parts_colour_is_that_parts_and_never_recolours_the_whole(name, key, part, colour, whole):
    found = resolve(name)
    assert found.key == key and found.notes == ()
    assert found.variant["colors"][part] == pytest.approx(color_rgb(colour))
    if whole is None:
        assert found.color == resolve(key).color and not found.color_asked
    else:
        assert found.color == color_rgb(whole) and found.color_asked


def test_a_part_colour_the_library_has_no_part_for_is_noted():
    house = resolve("casa di pietra con il tetto rosso")
    assert house.key == "house" and house.notes == ("part colours are not supported yet: 'tetto rosso'",)
    assert house.color == resolve("house").color and not house.variant


def test_a_parts_material_never_changes_the_whole_and_plain_names_say_nothing():
    legs = resolve("tavolo con gambe di metallo")
    assert legs.material == "wood" and legs.notes == ("part materials are not supported yet: 'gambe di metallo'",)
    for name in ("pesce rosso", "acquario sferico", "acquario a forma sferica", "tavolo rotondo", "small round table",
                 "cubo di legno", "lampada da terra", "pesci gialli", "divano blu", "wooden table", "glass vase",
                 "goldfish swimming", "un bel gatto", "pesce di colore rosso", "mesa circular", "round table"):
        assert resolve(name).notes == (), name
    assert resolve("glass vase").key == "vase" and resolve("acquario a forma sferica").key == "fishbowl"


def test_every_item_has_a_builder_and_every_builder_an_item():
    drawn_by_kits = {key for key, item in ITEMS.items() if item.kit}         # gulls and MakeHuman people
    assert drawn_by_kits == {"gull", "runner", "walker", "cyclist"}
    assert set(ITEMS) - drawn_by_kits == set(lib_registry.BUILDERS)
    assert {item.material for item in ITEMS.values()} <= set(MATERIALS)


@pytest.mark.parametrize("key", sorted(lib_registry.BUILDERS))
def test_every_builder_makes_a_valid_mesh_of_the_items_size(key):
    item = ITEMS[key]
    parts = lib_registry.build_parts(key, item.size, (0.5, 0.4, 0.3), item.material, 7, None, item.water)
    assert parts
    for part in parts:
        verts, faces = part.mesh
        assert verts and all(len(v) == 3 and all(math.isfinite(c) for c in v) for v in verts)
        assert all(len(f) >= 3 and all(0 <= i < len(verts) for i in f) for f in faces)
    (x0, y0, z0), (x1, y1, z1) = parts_bounds(parts)
    assert (x1 - x0, y1 - y0, z1 - z0) == pytest.approx(item.size, rel=1e-3, abs=1e-4)
    assert z0 == pytest.approx(0.0, abs=1e-4)                       # the origin is at the bottom
    again = lib_registry.build_parts(key, item.size, (0.5, 0.4, 0.3), item.material, 7, None, item.water)
    assert [p.mesh for p in again] == [p.mesh for p in parts]       # the same seed, the same object


def _signed_volume(mesh) -> float:
    verts, faces = mesh
    total = 0.0
    for face in faces:
        a = verts[face[0]]
        for i in range(1, len(face) - 1):
            b, c = verts[face[i]], verts[face[i + 1]]
            total += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                      + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
    return total


@pytest.mark.parametrize("key, part", [("goldfish", "body"), ("ball", "ball"), ("cat", "body"), ("rock", "rock")])
def test_closed_bodies_face_outwards(key, part):
    item = ITEMS[key]
    parts = {p.name: p for p in lib_registry.build_parts(key, item.size, (0.5, 0.5, 0.5), item.material, 1)}
    assert _signed_volume(parts[part].mesh) > 0


def test_the_whole_library_builds_fast():
    began = time.process_time()                                     # CPU time: a busy machine is not a slow library
    for key in lib_registry.BUILDERS:
        item = ITEMS[key]
        lib_registry.build_parts(key, item.size, (0.5, 0.5, 0.5), item.material, 3, None, item.water)
    assert time.process_time() - began < 1.5                        # measured about 0.05 s


def _fake_index(folder, licence="CC0 1.0 Universal"):
    root = folder / "polyhaven"
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.json").write_text(json.dumps({"source": "polyhaven", "licence": licence, "resolution": "1k",
                                                 "assets": {
        "WoodenChair_01": {"type": "model", "name": "Wooden Chair 01", "categories": ["furniture", "seating"],
                           "tags": ["chair", "wood"], "dimensions_m": [0.5, 0.55, 0.9],
                           "files": {"gltf": "models/WoodenChair_01/WoodenChair_01_1k.gltf"}},
        "teapot_01": {"type": "model", "name": "Ceramic Teapot", "categories": ["props"], "tags": ["teapot", "kitchen"],
                      "dimensions_m": [0.25, 0.16, 0.18], "files": {"gltf": "models/teapot_01/teapot_01_1k.gltf"}},
        "kloppenheim_06": {"type": "hdri", "name": "Kloppenheim 06", "categories": ["outdoor", "skies"],
                           "tags": ["sunset", "field"], "files": {"hdr": "hdris/kloppenheim_06.hdr"}},
        "moonless_golf": {"type": "hdri", "name": "Moonless Golf", "categories": ["outdoor", "skies"],
                          "tags": ["night", "clear"],
                          "files": {"hdr": "hdris/moonless_golf.hdr"}},
        "wood_floor_deck": {"type": "texture", "name": "Wood Floor Deck", "categories": ["wood", "floor"],
                            "tags": ["planks"], "files": {"diffuse": "textures/wood_floor_deck/diff.jpg",
                                                          "normal": "textures/wood_floor_deck/nor.jpg"}},
        "broken": {"type": "model", "name": "chair without files", "tags": ["chair"], "files": {}},
    }}), encoding="utf-8")
    return folder


def test_the_poly_haven_index_is_read_when_present(tmp_path):
    index = assets_mod.load_index(str(_fake_index(tmp_path)))
    chair = index.model(["chair"], 0)
    assert chair.id == "WoodenChair_01" and chair.dims == (0.5, 0.55, 0.9)
    assert chair.as_plan() == {"pack": "polyhaven", "id": "WoodenChair_01", "kind": "model", "dims": [0.5, 0.55, 0.9],
                               "files": {"gltf": "models/WoodenChair_01/WoodenChair_01_1k.gltf"}}
    assert index.model(["teapot"]).id == "teapot_01" and index.model(["spaceship"]) is None
    assert index.hdri("sunset", "meadow").id == "kloppenheim_06"
    assert index.hdri("sun", "meadow").id == "kloppenheim_06"         # a night sky never stands in for the day
    assert index.hdri("night").id == "moonless_golf"
    assert index.texture("floor_wood").files["diffuse"].endswith("diff.jpg") and index.texture("brick") is None


def test_without_the_index_or_with_another_licence_nothing_is_used(tmp_path):
    assert assets_mod.load_index("") is None and assets_mod.load_index(str(tmp_path / "none")) is None
    assert assets_mod.load_index(str(_fake_index(tmp_path / "other", licence="CC-BY 4.0"))) is None
    (tmp_path / "bad" / "polyhaven").mkdir(parents=True)
    (tmp_path / "bad" / "polyhaven" / "index.json").write_text("{not json", encoding="utf-8")
    assert assets_mod.load_index(str(tmp_path / "bad")) is None
