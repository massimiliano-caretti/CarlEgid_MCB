"""
A material asked for is honoured in the choice of an installed model (engine/formats/scene3d/assets.py
MATERIAL_TAGS / material_fit, the lookup in compose._asset_for, the Quaternius shelf), without Blender. Live
2026-12-17: Inkling asked a "round wooden table" and the scene showed Poly Haven's coffee_table_round_01, a marble top
on metal legs, because the table item is wooden by default and any round table model was taken. Now a model must say
the asked material in its name or tags (alone first: a model of that material only beats one that mixes it); with
none, the procedural item is drawn of that material. A name that asks no material keeps the old choice.
"""

from __future__ import annotations

import json

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.assets import load_index, material_fit
from engine.formats.scene3d.assets_quaternius import load_shelf
from engine.formats.scene3d.library import resolve
from engine.formats.scene3d.spec import parse_spec
from engine.tools.media.scene3d_schemas import to_spec

CC0 = "CC0 1.0 Universal"


def _model(name: str, tags: list, dims: list) -> dict:
    return {"type": "model", "name": name, "tags": tags, "categories": ["furniture"], "dimensions_m": dims,
            "files": {"gltf": "m.gltf"}}


# the three round tables of the installed Poly Haven pack, with their real tags and sizes
TABLES = {
    "coffee_table_round_01": _model("Coffee Table Round 01", ["modern", "marble", "tea", "coffee", "metal", "sleek"],
                                    [1.3013, 1.3013, 0.491]),
    "round_wooden_table_01": _model("Round Wooden Table 01", ["vintage", "wooden", "wood", "circle", "old"],
                                    [1.3993, 1.3993, 1.005]),
    "round_wooden_table_02": _model("Round Wooden Table 02", ["antique", "vintage", "wooden", "circle", "dining"],
                                    [0.7962, 0.7962, 0.746]),
    "metal_chair_01": _model("Metal Chair 01", ["chair", "metal", "steel"], [0.5, 0.5, 0.9]),
    "wooden_chair_01": _model("Wooden Chair 01", ["chair", "wood"], [0.5, 0.5, 0.9]),
}


def _index(tmp_path, assets: dict) -> str:
    root = tmp_path / "polyhaven"
    root.mkdir(parents=True)
    (root / "index.json").write_text(json.dumps({"licence": CC0, "assets": assets}), encoding="utf-8")
    return str(tmp_path)


def _objects(raw: dict, assets_dir: str) -> dict:
    plan, _notes = plans.build_plan(parse_spec(to_spec(raw))[0], engine="eevee", device="GPU", assets_dir=assets_dir)
    objects = next(s["params"]["objects"] for s in plan["steps"] if s["kit"] == "objects")
    return {o["key"]: o for o in objects if not o.get("decor")}


def test_the_material_words_of_an_asset():
    assert material_fit("", {"marble"}) == 0                       # nothing asked: any model
    assert material_fit("wood", {"marble", "metal"}) == -1          # never
    assert material_fit("wood", {"wooden", "vintage"}) == 2         # made of it alone
    assert material_fit("metal", {"marble", "metal"}) == 1          # among others


def test_a_material_word_in_the_name_or_the_spec_is_an_asked_material():
    assert resolve("round wooden table").material_asked
    assert resolve("tavolo di legno").material_asked
    assert not resolve("table ronde en bois").notes and not resolve("runder Tisch aus Holz").notes   # "of" words
    assert resolve("table", material="metal").material_asked
    assert not resolve("round table").material_asked                # its own wood, not asked
    assert resolve("round table").material == "wood"


@pytest.mark.parametrize("seed", range(4))
def test_a_round_wooden_table_is_never_the_marble_one(tmp_path, seed):
    assets = _index(tmp_path, TABLES)
    for name in ("round wooden table", "tavolo rotondo di legno", "table ronde en bois", "mesa redonda de madera",
                 "runder Tisch aus Holz"):
        table = _objects({"setting": "room", "seed": seed, "objects": [{"what": name}]}, assets)["table_round"]
        assert table["asset"]["id"].startswith("round_wooden_table_"), (name, table["asset"])


def test_the_live_inkling_spec_takes_a_wooden_round_table(tmp_path):
    raw = {"light": "lamp", "move": "orbit", "setting": "room", "shot": "orbit", "quality": "standard", "seconds": 10,
           "objects": [
               {"motion": "none", "of": "room", "what": "round wooden table", "where": "in"},
               {"motion": "none", "of": "round wooden table", "where": "on",
                "what": "spherical glass aquarium filled with water"},
               {"motion": "swim", "of": "spherical glass aquarium filled with water", "what": "red goldfish",
                "where": "in"}]}
    table = _objects(raw, _index(tmp_path, TABLES))["table_round"]
    assert table["asset"]["id"].startswith("round_wooden_table_") and table["material"] == "wood"


def test_with_no_model_of_the_asked_material_the_item_is_drawn_of_it(tmp_path):
    assets = _index(tmp_path, {"coffee_table_round_01": TABLES["coffee_table_round_01"]})
    table = _objects({"setting": "room", "objects": [{"what": "round wooden table"}]}, assets)["table_round"]
    assert table["source"] == "procedural" and table["material"] == "wood"
    plain = _objects({"setting": "room", "objects": [{"what": "round table"}]}, assets)["table_round"]
    assert plain["asset"]["id"] == "coffee_table_round_01"          # nothing asked: the old choice stays


def test_the_material_picks_among_models_of_the_same_kind(tmp_path):
    index = load_index(_index(tmp_path, TABLES))
    for seed in range(3):
        assert index.model(["chair"], seed, material="metal").id == "metal_chair_01"
        assert index.model(["chair"], seed, material="wood").id == "wooden_chair_01"
        assert index.model(["chair"], seed, material="glass") is None
    assert index.model(["round table"], 0, material="stone").id == "coffee_table_round_01"     # marble is stone


def test_a_quaternius_model_must_say_the_material_too(tmp_path):
    root = tmp_path / "quaternius"
    root.mkdir()
    models = [{"id": "quaternius_cars/Taxi", "pack": "quaternius_cars", "name": "Taxi", "tags": ["car", "taxi"],
               "file": "cars/FBX/Taxi.fbx", "format": "fbx", "animations": [], "bytes": 1}]
    packs = {"quaternius_cars": {"title": "Cars", "folder": "cars", "licence": CC0}}
    (root / "index.json").write_text(json.dumps({"format": 1, "source": "quaternius", "packs": packs,
                                                 "models": models}), encoding="utf-8")
    shelf = load_shelf(str(tmp_path))
    assert shelf is not None and shelf.named("taxi") is not None
    assert shelf.named("taxi", 0, "wood") is None                   # a wooden taxi is not this one


def test_in_the_room_in_a_room_is_no_relation_and_no_note():
    raw = {"setting": "room", "objects": [{"what": "round wooden table", "where": "in", "of": "room"},
                                          {"what": "lamp", "where": "in", "of": "the living room"}]}
    _plan, notes = plans.build_plan(parse_spec(to_spec(raw))[0], engine="eevee", device="GPU")
    assert not any("is not in the scene" in n for n in notes), notes
    raw = {"setting": "meadow", "objects": [{"what": "cow", "where": "next_to", "of": "barn"}]}
    _plan, notes = plans.build_plan(parse_spec(to_spec(raw))[0], engine="eevee", device="GPU")
    assert "cow: 'barn' is not in the scene, placed freely" in notes       # a real missing thing is still said
