"""
The Quaternius packs in the 3D scene composer, without Blender (engine/formats/scene3d/assets_quaternius.py, the
lookup in compose.py, compose_motion.foot_steps):
  - no index (or one that is not CC0) changes nothing: the same plan, byte for byte;
  - a library item takes the model named for it (a horse the Horse, a dog the Pug, a fish one of the three fish), at
    its real length with the model's own proportions, turned to go along +X; the goldfish stays procedural;
  - the same rules as Poly Haven: a material asked for, or a colour on a model that cannot take it, keeps the
    procedural builder, and so does a thing the layout needs exact surfaces of; a car's paint and a fish's colours
    take the colour asked for; the choice is the same for the same seed;
  - names the library does not know (a barn, a windmill, a taxi) take a model in metres at its real size;
  - the clip: swim for a swimmer (faster when it swims faster), walk, slow walk or run by the speed, idle when
    still; a rig without a walk clip steps its feet without sliding;
  - a roaming hero stays in the shot, a whale has room to swim, the camera stays under the water.
"""

from __future__ import annotations

import json
import math

import pytest

from engine.formats.scene3d import assets_quaternius as quaternius
from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.assets_quaternius import clip_for, load_shelf
from engine.formats.scene3d.blender_side.kits.compose_motion import Track, foot_steps, track
from engine.formats.scene3d.library import ITEMS, color_rgb, match_item
from engine.formats.scene3d.spec import parse_spec

KITS = plans.available_kits()
CC0 = "CC0 1.0 Universal (public domain dedication)"
FARM = ["Armature|Death", "Armature|Idle", "Armature|Jump", "Armature|Run", "Armature|Walk", "Armature|WalkSlow"]
SMALL = ["Armature|Idle", "Armature|Jump"]


def _model(pack: str, stem: str, name: str, tags, folder: str, fmt: str = "fbx", clips=(), size=None) -> dict:
    model = {"id": f"{pack}/{stem}", "pack": pack, "name": name, "tags": list(tags),
             "file": f"{folder}/{'FBX' if fmt == 'fbx' else 'glTF'}/{stem}.{fmt}", "format": fmt,
             "animations": list(clips), "bytes": 1000}
    if size:
        model["approx_size_m"] = size
    return model


MODELS = [
    _model("quaternius_fish", "Fish1", "Fish 1", ["fish", "animated"], "animated_fish", clips=["Armature|Swim"]),
    _model("quaternius_fish", "Fish2", "Fish 2", ["fish", "animated"], "animated_fish", clips=["Armature|Swim"]),
    _model("quaternius_fish", "Fish3", "Fish 3", ["fish", "animated"], "animated_fish", clips=["Armature|Swim"]),
    _model("quaternius_fish", "Shark", "Shark", ["shark", "fish"], "animated_fish", clips=["Armature|Swim"]),
    _model("quaternius_fish", "Whale", "Whale", ["whale"], "animated_fish", clips=["Armature|Swim"]),
    _model("quaternius_farm_animals", "Horse", "Horse", ["horse"], "animated_farm_animals", clips=FARM),
    _model("quaternius_farm_animals", "Cow", "Cow", ["cow"], "animated_farm_animals", clips=FARM),
    _model("quaternius_farm_animals", "Pug", "Pug", ["pug", "dog"], "animated_farm_animals", clips=SMALL),
    _model("quaternius_cars", "NormalCar1", "Normal car 1", ["car"], "cars"),
    _model("quaternius_cars", "SportsCar", "Sports car", ["car"], "cars"),
    _model("quaternius_cars", "Taxi", "Taxi", ["car", "taxi"], "cars"),
    _model("quaternius_cars", "Cop", "Cop", ["car", "police"], "cars"),
    _model("quaternius_farm_buildings", "BigBarn", "Big barn", ["barn"], "farm_buildings"),
    _model("quaternius_farm_buildings", "Windmill", "Windmill", ["windmill"], "farm_buildings"),
    _model("quaternius_stylized_nature", "CommonTree_1", "Common tree 1", ["tree"], "stylized_nature_megakit",
           "gltf", size=[4.311, 4.578, 7.265]),
    _model("quaternius_stylized_nature", "TwistedTree_1", "Twisted tree 1", ["tree"], "stylized_nature_megakit",
           "gltf", size=[13.5, 11.5, 16.7]),
    _model("quaternius_ultimate_nature", "CommonTree_Snow_1", "Common tree snow 1", ["tree", "snow"],
           "ultimate_nature"),
    _model("quaternius_ultimate_nature", "Rock_1", "Rock 1", ["rock"], "ultimate_nature"),
]


def _install(tmp_path, licence: str = CC0, models=None):
    root = tmp_path / "quaternius"
    root.mkdir(exist_ok=True)
    packs = {m["pack"]: {"title": m["pack"], "folder": m["file"].split("/")[0], "licence": licence}
             for m in (models or MODELS)}
    (root / "index.json").write_text(json.dumps({"format": 1, "source": "quaternius", "packs": packs,
                                                 "models": models or MODELS}), encoding="utf-8")
    return str(tmp_path)


def _plan(raw: dict, assets_dir: str = ""):
    spec, notes = parse_spec({"seed": 3, "seconds": 4, **raw})
    plan, more = plans.build_plan(spec, engine="eevee", device="GPU", assets_dir=assets_dir, kits=KITS)
    return plan, notes + more


def _step(plan: dict, kit: str) -> dict:
    return next(step["params"] for step in plan["steps"] if step["kit"] == kit)


def _objects(plan: dict) -> dict:
    return {item["id"]: item for item in _step(plan, "objects")["objects"]}


MEADOW = {"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo", "motion": "walk"},
                                                          {"what": "mucche", "count": 2}, {"what": "cane"}]}


def test_without_the_index_nothing_changes(tmp_path):
    bare, bare_notes = _plan(MEADOW)
    assert load_shelf(str(tmp_path)) is None and load_shelf("") is None
    same, notes = _plan(MEADOW, str(tmp_path))                            # an assets folder without the packs
    assert same["steps"] == bare["steps"] and same["summary"] == bare["summary"] and notes == bare_notes
    other = tmp_path / "other"
    other.mkdir()
    _install(other, licence="CC-BY 4.0")                                  # a pack that is not CC0 is never used
    assert load_shelf(str(other)) is None
    assert _plan(MEADOW, str(other))[0]["steps"] == bare["steps"]


def test_animals_take_their_animated_model_at_their_real_size(tmp_path):
    plan, notes = _plan(MEADOW, _install(tmp_path))
    objects = _objects(plan)
    horse, cow, dog = objects["horse_1_1"], objects["cow_2_1"], objects["dog_3_1"]
    assert horse["source"] == "asset" and horse["asset"]["id"] == "quaternius_farm_animals/Horse"
    assert horse["asset"]["pack"] == "quaternius" and horse["asset"]["turn_deg"] == 90.0
    assert horse["asset"]["files"] == {"fbx": "animated_farm_animals/FBX/Horse.fbx"}
    x, y, z = quaternius.EXTENTS["quaternius_farm_animals/Horse"]
    assert horse["size"][0] == pytest.approx(ITEMS["horse"].size[0])              # its real length...
    assert horse["size"][2] / horse["size"][0] == pytest.approx(z / y, rel=1e-3)   # ...and the model's proportions
    assert cow["asset"]["id"].endswith("/Cow") and dog["asset"]["id"].endswith("/Pug")
    assert dog["size"][0] == pytest.approx(0.6)                                    # a pug is a small dog
    assert {"quaternius_farm_animals/Horse", "quaternius_farm_animals/Pug"} <= set(plan["summary"]["assets"])
    assert notes == ["horse: its walk would pass through the cow: it goes another way"]    # the validator


def test_the_goldfish_stays_procedural_and_fish_come_from_the_pack(tmp_path):
    assets = _install(tmp_path)
    plan, _ = _plan({"environment": {"kind": "room"}, "objects": [
        {"what": "pesce rosso", "where": "in", "of": "acquario sferico", "motion": "swim"},
        {"what": "acquario sferico", "where": "on", "of": "tavolo"}, {"what": "tavolo"}]}, assets)
    assert _objects(plan)["goldfish_1_1"]["source"] == "procedural"
    plan, _ = _plan({"environment": {"kind": "underwater"}, "objects": [
        {"what": "squalo", "motion": "swim"}, {"what": "pesci", "count": 3, "motion": "swim"}]}, assets)
    objects = _objects(plan)
    assert objects["shark_1_1"]["asset"]["id"].endswith("/Shark")
    assert objects["fish_2_1"]["asset"]["id"].split("/")[1] in ("Fish1", "Fish2", "Fish3")
    assert len({objects[f"fish_2_{n}"]["asset"]["id"] for n in (1, 2, 3)}) == 1     # one model for one entry


def test_the_choice_is_the_same_for_the_same_seed(tmp_path):
    shelf = load_shelf(_install(tmp_path))
    size = ITEMS["fish"].size
    picks = [shelf.for_item("fish", size, seed)[0].id for seed in range(6)]
    assert picks == [shelf.for_item("fish", size, seed)[0].id for seed in range(6)]
    assert len(set(picks)) == 3                                           # the seed spreads the three fish
    raw = {"environment": {"kind": "underwater"}, "objects": [{"what": "pesci", "count": 4, "motion": "swim"}]}
    assert _plan(raw, str(tmp_path))[0] == _plan(raw, str(tmp_path))[0]


def test_a_colour_or_a_material_asked_for_keeps_the_builder_unless_the_model_takes_it(tmp_path):
    assets = _install(tmp_path)
    plan, _ = _plan({"environment": {"kind": "meadow"}, "objects": [
        {"what": "cavallo bianco"}, {"what": "cavallo di legno"}, {"what": "cavallo"}]}, assets)
    objects = _objects(plan)
    assert objects["horse_1_1"]["source"] == "procedural"                 # a white horse: the model is brown
    assert objects["horse_2_1"]["source"] == "procedural"                 # a wooden horse
    assert objects["horse_3_1"]["source"] == "asset"
    plan, _ = _plan({"environment": {"kind": "road"}, "objects": [
        {"what": "macchina rossa", "motion": "drive"}, {"what": "macchina"}]}, assets)
    red, plain = _objects(plan)["car_1_1"]["asset"], _objects(plan)["car_2_1"]["asset"]
    assert red["paint"] == list(color_rgb("red")) and red["wheels"] is True    # red even though red is the default
    assert "paint" not in plain and plain["id"].split("/")[1] in ("NormalCar1", "SportsCar")
    plan, _ = _plan({"environment": {"kind": "underwater"}, "objects": [
        {"what": "pesci gialli", "count": 2, "motion": "swim"}]}, assets)
    assert _objects(plan)["fish_1_1"]["asset"]["tint"] == list(color_rgb("yellow"))


def test_exact_surfaces_keep_the_builder_and_sizes_must_be_alike(tmp_path):
    assets = _install(tmp_path)
    plan, _ = _plan({"environment": {"kind": "meadow"}, "objects": [
        {"what": "albero"}, {"what": "cane", "where": "under", "of": "albero"}]}, assets)
    assert _objects(plan)["tree_1_1"]["source"] == "procedural"           # something under it: the builder's room
    plan, _ = _plan({"environment": {"kind": "meadow"}, "objects": [{"what": "albero"}]}, assets)
    tree = _objects(plan)["tree_1_1"]
    assert tree["asset"]["id"].endswith("/CommonTree_1")                  # not the 16 m twisted tree, not snowy
    assert tree["size"] == [4.311, 4.578, 7.265] and tree["asset"]["turn_deg"] == 0.0


def test_names_the_library_does_not_know_take_a_model_in_metres(tmp_path):
    assets = _install(tmp_path)
    plan, notes = _plan({"environment": {"kind": "meadow"}, "objects": [
        {"what": "fienile"}, {"what": "mulino a vento"}, {"what": "zorblax"}]}, assets)
    objects = _objects(plan)
    assert objects["primitive_1_1"]["asset"]["id"] == "quaternius_farm_buildings/BigBarn"
    assert objects["primitive_1_1"]["size"] == list(quaternius.EXTENTS["quaternius_farm_buildings/BigBarn"])
    assert objects["primitive_2_1"]["asset"]["id"].endswith("/Windmill")
    assert objects["primitive_3_1"]["source"] == "procedural"
    assert "fienile: Quaternius model quaternius_farm_buildings/BigBarn (CC0)" in notes
    assert "1 'fienile' (Quaternius quaternius_farm_buildings/BigBarn)" in plan["summary"]["objects"]
    shelf = load_shelf(assets)
    assert shelf.named("taxi")[0].id.endswith("/Taxi")
    assert shelf.for_item("car", ITEMS["car"].size, 0, "auto della polizia")[0].id.endswith("/Cop")


@pytest.mark.parametrize("name, key", [
    ("balena", "whale"), ("razza manta", "manta_ray"), ("maiale", "pig"), ("lama", "llama"), ("zebre", "zebra"),
    ("carlino", "dog"), ("a pug", "dog"), ("whales", "whale"), ("cochon", "pig"),
])
def test_the_new_animals_have_words(name, key):
    assert match_item(name)[0] == key


def test_the_clip_follows_the_motion_and_the_speed():
    fish = {"clips": ["Armature|Swim"]}
    slow = clip_for(fish, {"kind": "swim", "speed": 0.1, "phase": 0.0}, (0.26, 0.04, 0.09))
    fast = clip_for(fish, {"kind": "swim", "speed": 0.5, "phase": 0.0}, (0.26, 0.04, 0.09))
    assert slow["name"] == "Armature|Swim" and slow["hz"] < fast["hz"] <= quaternius.RATE["swim"][1]
    assert clip_for(fish, {"kind": "idle"}, (0.26, 0.04, 0.09))["hz"] == quaternius.RATE["swim"][0]
    horse, size = {"clips": FARM}, (2.3, 0.64, 1.72)
    walk = clip_for(horse, {"kind": "walk", "speed": 2.0, "phase": math.pi}, size)
    assert walk["name"] == "Armature|Walk" and walk["phase"] == 0.5
    assert walk["hz"] == pytest.approx(2.0 / (quaternius.STRIDE["walk"] * 2.3), rel=1e-3)
    assert clip_for(horse, {"kind": "walk", "speed": 0.4}, size)["name"] == "Armature|WalkSlow"
    assert clip_for(horse, {"kind": "run", "speed": 5.2}, size)["name"] == "Armature|Run"
    assert clip_for(horse, {"kind": "idle", "speed": 2.0}, size) == {"name": "Armature|Idle", "hz": 0.0,
                                                                      "phase": 0.0}
    assert clip_for(horse, None, size)["name"] == "Armature|Idle"
    pug = clip_for({"clips": SMALL}, {"kind": "walk", "speed": 1.0}, (0.6, 0.25, 0.45))
    assert pug["name"] == "Armature|Idle" and pug["gait"] == {"stride": 0.42, "duty": 0.6}
    assert clip_for({"clips": []}, {"kind": "walk", "speed": 1.0}, size) is None


def test_the_planned_clip_is_in_the_plan(tmp_path):
    objects = _objects(_plan(MEADOW, _install(tmp_path))[0])
    assert objects["horse_1_1"]["asset"]["clip"]["name"] == "Armature|Walk"
    assert objects["cow_2_1"]["asset"]["clip"]["name"] == "Armature|Idle"
    assert objects["cow_2_1"]["asset"]["clip"]["phase"] != objects["cow_2_2"]["asset"]["clip"]["phase"]
    assert "clip" not in objects["horse_1_1"]["asset"]["clips"]


def test_feet_step_back_as_fast_as_the_body_goes_and_rest_when_it_stops():
    fps, speed, stride = 24.0, 1.2, 0.6
    moving = Track(positions=[(speed * i / fps, 0.0, 0.0) for i in range(96)], speed=[speed] * 96, moving=True)
    steps = foot_steps(moving, fps, stride)
    down = [(a, b) for a, b in zip(steps, steps[1:]) if a[1] == 0.0 and b[1] == 0.0 and b[0] < a[0]]
    assert len(down) > 30
    for a, b in down:                                                     # on the ground: no slide
        assert (a[0] - b[0]) * fps == pytest.approx(speed, rel=1e-6)
    assert max(u for _f, u in steps) > 0.0 and max(abs(f) for f, _u in steps) <= stride * 0.6 / 2 + 1e-9
    still = Track(positions=[(0.0, 0.0, 0.0)] * 24, speed=[0.0] * 24, moving=False)
    assert foot_steps(still, fps, stride) == [(0.0, 0.0)] * 24
    other = foot_steps(moving, fps, stride, phase=0.5)
    assert other != steps                                                 # the diagonal pair is half a cycle on


def test_a_roaming_hero_stays_in_the_shot_and_a_whale_has_room(tmp_path):
    plan, _ = _plan({"environment": {"kind": "underwater"}, "objects": [{"what": "squalo", "motion": "swim"}]})
    shark = _objects(plan)["shark_1_1"]
    frame, region = _step(plan, "shot")["frame"], shark["motion"]["region"]
    assert frame[0] <= region["min"][0] and frame[3] >= region["max"][0]
    assert _step(plan, "shot")["ceiling"] < 8.0                           # under the water surface
    positions = track(shark["motion"], 96, 24.0).positions
    assert min(p[0] for p in positions) >= frame[0] - 1e-6 and max(p[0] for p in positions) <= frame[3] + 1e-6
    plan, _ = _plan({"environment": {"kind": "underwater"}, "objects": [{"what": "balena", "motion": "swim"}]})
    region = _objects(plan)["whale_1_1"]["motion"]["region"]
    assert region["max"][0] - region["min"][0] > 1.0 and region["max"][1] - region["min"][1] > 1.0
