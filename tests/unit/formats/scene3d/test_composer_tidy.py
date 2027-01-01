"""
A model's spec made sensible (engine/formats/scene3d/tidy.py), water and shapes asked in a name (library.py), the
water a container shows (blender_side/kits/lib_glass.py), without Blender. The ways a small model writes
one request (a duck swimming in an aquarium on a desk in a room; the scene is invented):
  - a good spec whose aquarium says "with water": a tank holds water by definition, nothing is noted as not made;
  - one object "... aquarium with water, containing one duck", swimming, `in` a coffee table: three things, the duck
    swims, the tank stands still on a round table;
  - the duck named twice with its translation, `in` nothing, and the aquarium `around` it on a path: the duck in the
    tank, the tank on the table, no false "not made" note;
  - the aquarium said again as "... aquarium on wooden desk": one tank, never a second, wooden one on the floor (a
    relation phrase in a name is two things; a thing said twice is kept once).
Each rule is general (a compound name, a motion to what can do it, `in` a table, containment written backwards, a
relation the request states, a shape asked, the item's own names asking nothing) and is tested on other words too,
in several languages.
"""

from __future__ import annotations

import json
import math

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.blender_side.kits import lib_registry
from engine.formats.scene3d.completion import complete, honour_quality
from engine.formats.scene3d.library import FILL, ITEMS, resolve
from engine.formats.scene3d.spec import parse_spec
from engine.formats.scene3d.tidy import compound, related, tidy
from engine.tools.media.scene3d_schemas import to_spec
from tests.unit.formats.scene3d.test_composer_request import _framing

REQUEST = "mi prepari un video 3d di un'anatra che nuota in un acquario sulla scrivania, in una stanza?"
WHOLE = {"light": "window", "move": "orbit", "objects": [
    {"count": 1, "motion": "none", "what": "wooden coffee table"},
    {"count": 1, "motion": "none", "of": "wooden coffee table", "where": "on", "what": "plastic aquarium with water"},
    {"count": 1, "motion": "swim", "of": "plastic aquarium with water", "where": "in", "what": "yellow duck"}],
    "quality": "standard", "seconds": 8, "setting": "room", "shot": "wide"}
CONTAINING = {"setting": "room", "light": "morning", "objects": [
    {"count": 1, "motion": "swim", "of": "coffee table", "where": "in",
     "what": "plastic aquarium with water, containing one duck"}],
    "move": "pan", "shot": "wide", "quality": "standard"}

AROUND = {"seconds": 8, "setting": "room", "light": "window", "objects": [
    {"count": 1, "motion": "swim", "what": "duck yellow duck (anatra)", "where": "in"},
    {"count": 1, "motion": "path", "of": "duck yellow duck", "what": "plastic aquarium", "where": "around"}],
    "people": [], "shot": "wide", "move": "pan", "quality": "standard"}
POOR = {"setting": "room", "objects": [{"what": "duck", "motion": "swim"}]}
# only the hero named (and the quality set high with no request for it); the table put "in" the room
HERO = {"objects": [{"count": 1, "motion": "swim", "what": "anatra (yellow duck)"}], "setting": "room",
             "light": "sunset", "quality": "high", "move": "follow", "shot": "wide"}
LAMP = {"light": "lamp", "move": "orbit", "objects": [
    {"motion": "none", "of": "room", "what": "wooden coffee table", "where": "in"},
    {"motion": "none", "of": "wooden coffee table", "what": "plastic aquarium filled with water", "where": "on"},
    {"motion": "swim", "of": "plastic aquarium filled with water", "what": "yellow duck", "where": "in"}],
    "quality": "standard", "seconds": 10, "setting": "room", "shot": "orbit"}
# the tank said twice, the second time with the desk in its name
TWICE = {"seconds": 10, "setting": "room", "light": "lamp", "objects": [
    {"count": 1, "motion": "swim", "what": "yellow duck", "where": "in"},
    {"count": 1, "motion": "none", "what": "plastic aquarium", "where": "on"},
    {"count": 1, "motion": "none", "what": "wooden desk", "where": "in"},
    {"count": 1, "motion": "none", "what": "plastic aquarium on wooden desk", "where": "in"}],
    "people": [], "shot": "orbit", "move": "orbit", "quality": "high"}
SPECS = {"around": AROUND, "containing": CONTAINING, "poor": POOR, "whole": WHOLE, "hero": HERO, "lamp": LAMP,
         "twice": TWICE}


def _spec(raw: dict):
    return parse_spec(to_spec(raw))[0]


def _tool_path(raw: dict, request: str = REQUEST, assets_dir: str = ""):
    """What create_3d_scene does before Blender: parse, tidy, complete, plan."""
    spec, notes = parse_spec(to_spec(raw))
    spec, tidied = tidy(spec)
    spec, completed = complete(spec, request)
    plan, more = plans.build_plan(spec, engine="eevee", device="GPU", assets_dir=assets_dir)
    return spec, plan, notes + tidied + completed + more


def _step(plan: dict, kit: str) -> dict:
    return next(step["params"] for step in plan["steps"] if step["kit"] == kit)


def _objects(plan: dict) -> dict:
    """The person's objects by key; the room's dressing (decor, dressing.py) is left aside."""
    return {item["key"]: item for item in _step(plan, "objects")["objects"] if not item.get("decor")}


# ---- the specs

def test_one_compound_object_gives_the_duck_swimming_in_the_tank_on_a_round_table():
    spec, plan, notes = _tool_path(CONTAINING)
    names = [(o.name, o.where, o.of, o.motion) for o in spec.objects]
    assert names == [("plastic aquarium with water", "on", "coffee table", "none"),
                     ("duck", "in", "plastic aquarium with water", "swim"), ("coffee table", "", "", "none")]
    objects = _objects(plan)
    tank, duck, table = objects["aquarium"], objects["duck"], objects["table_round"]
    assert set(objects) == {"aquarium", "duck", "table_round"}
    assert tank["relation"] == "on" and tank["support"] == table["id"] and "motion" not in tank
    assert duck["relation"] == "in" and duck["support"] == tank["id"] and duck["motion"]["kind"] == "swim"
    assert plan["summary"]["hero"] == duck["id"]
    shot = _step(plan, "shot")
    frame = shot["frame"]
    assert shot["move"] == "pan" and max(frame[3] - frame[0], frame[4] - frame[1], frame[5] - frame[2]) < 1.0
    inside, share = _framing(plan, tank)
    assert inside and share >= 0.33                                   # the tank is the subject, the pan keeps it
    assert not any("not made" in n for n in notes)
    assert "plastic aquarium with water: cannot swim; the duck in it does" in notes


@pytest.mark.parametrize("name", sorted(SPECS))
def test_every_spec_gives_the_duck_swimming_in_the_tank_on_a_table_and_no_false_note(name):
    _spec_, plan, notes = _tool_path(SPECS[name])
    objects = _objects(plan)
    tank, duck = objects["aquarium"], objects["duck"]
    table = objects.get("table_round") or objects["table"]
    assert tank["relation"] == "on" and tank["support"] == table["id"] and "motion" not in tank, name
    assert tank["location"][2] == pytest.approx(table["location"][2] + table["size"][2], abs=1e-3)
    assert duck["relation"] == "in" and duck["support"] == tank["id"] and duck["motion"]["kind"] == "swim"
    inside, share = _framing(plan, tank)
    assert inside and share >= 0.33, (name, share)                     # the tank is the camera's subject
    assert not any("not made" in n or "what?" in n for n in notes), (name, notes)


def test_the_tank_around_the_duck_is_the_duck_in_the_tank_put_on_the_table_the_request_names():
    spec, plan, notes = _tool_path(AROUND)
    assert [(o.name, o.where, o.of, o.motion) for o in spec.objects] == [
        ("duck yellow duck (anatra)", "in", "plastic aquarium", "swim"),
        ("plastic aquarium", "on", "table", "none"), ("table", "", "", "none")]
    assert "placed as your request says: plastic aquarium on the table" in notes


def test_the_duck_alone_gets_the_tank_and_the_table_from_the_request_and_standard_quality():
    spec, plan, notes = _tool_path(HERO)
    assert [(o.name, o.where, o.of) for o in spec.objects] == [
        ("anatra (yellow duck)", "in", "aquarium"), ("aquarium", "on", "table"), ("table", "", "")]
    assert "added from your request: aquarium, table" in notes
    gated, said = honour_quality(spec, REQUEST)
    assert (gated.quality, gated.resolution, gated.size) == ("standard", "standard", (1280, 720))
    assert said == ["high quality was not asked in the request: made at standard quality (much faster); ask for "
                    "high quality to get it"]


@pytest.mark.parametrize("asked", ["in alta qualità", "qualità massima", "in 4K", "high quality please",
                                   "cinematic", "en haute qualité", "en máxima calidad", "in höchster Qualität",
                                   "alla migliore qualità possibile"])
def test_high_quality_stays_only_when_the_request_asks_for_it(asked):
    spec = _tool_path(HERO)[0]
    assert honour_quality(spec, f"{REQUEST} {asked}") == (spec, [])
    assert honour_quality(spec, "") == (spec, [])                          # a direct call: its arguments stand
    assert honour_quality(spec, REQUEST, default="high") == (spec, [])     # the installation's own default
    plain = _spec({"setting": "room", "resolution": "high", "objects": [{"what": "duck"}]})
    assert honour_quality(plain, REQUEST)[0].resolution == "standard"
    assert honour_quality(_spec(POOR), REQUEST) == (_spec(POOR), [])       # nothing high: nothing to say


def test_the_tank_said_twice_is_one_plastic_tank_on_the_wooden_desk_with_the_duck_in_it():
    spec, plan, notes = _tool_path(TWICE)
    assert [(o.name, o.where, o.of) for o in spec.objects] == [
        ("yellow duck", "in", "plastic aquarium"), ("plastic aquarium", "on", "wooden desk"),
        ("wooden desk", "in", "")]
    placed = [o for o in _step(plan, "objects")["objects"] if not o.get("decor")]
    assert sorted(o["key"] for o in placed) == ["aquarium", "duck", "table"]           # one tank, never a wooden one
    objects = _objects(plan)
    tank, duck, table = objects["aquarium"], objects["duck"], objects["table"]
    assert tank["material"] == "plastic" and table["material"] == "wood"
    assert (tank["relation"], tank["support"]) == ("on", table["id"])
    assert (duck["relation"], duck["support"]) == ("in", tank["id"]) and duck["motion"]["kind"] == "swim"
    assert "said twice: kept one plastic aquarium" in notes
    assert not any("not made" in n for n in notes), notes


@pytest.mark.parametrize("name, parts", [
    ("plastic aquarium on wooden desk", ("plastic aquarium", "on", "wooden desk", 1, False)),
    ("un vaso di vetro sul tavolo di legno", ("vaso di vetro", "on", "tavolo di legno", 1, False)),
    ("un gatto sotto il tavolo", ("gatto", "under", "tavolo", 1, False)),
    ("a dog next to the sofa", ("dog", "next_to", "sofa", 1, False)),
    ("un vase en verre sur la table en bois", ("vase en verre", "on", "table en bois", 1, False)),
    ("un gato debajo de la mesa", ("gato", "under", "mesa", 1, False)),
    ("eine Vase aus Glas auf dem Tisch aus Holz", ("vase aus glas", "on", "tisch aus holz", 1, False)),
    ("un tavolo con sopra due vasi", ("tavolo", "on", "vasi", 2, True)),
    ("a duck in an aquarium on a desk", ("duck", "in", "aquarium", 1, False)),
])
def test_a_relation_phrase_in_a_name_is_two_things(name, parts):
    found = related(name)
    assert found is not None and (found[:4] + (found[5],)) == parts, found


@pytest.mark.parametrize("name", ["a picture on the wall", "goldfish in red", "mesa baja", "a bowl in a bowl",
                                  "vaso in vetro", "un vase en verre", "pesce rosso", "lampada da terra"])
def test_a_name_with_no_second_thing_is_never_split(name):
    assert related(name) is None


def test_a_chain_in_one_name_is_three_things_and_the_material_stays_with_its_thing():
    spec, notes = tidy(_spec({"setting": "room", "objects": [
        {"what": "a duck in a plastic aquarium on a wooden desk", "motion": "swim"}]}))
    assert [(o.name, o.where, o.of) for o in spec.objects] == [
        ("duck", "in", "plastic aquarium"), ("plastic aquarium", "on", "wooden desk"), ("wooden desk", "", "")]
    assert tidy(spec) == (spec, [])
    spec, _ = tidy(_spec({"setting": "room", "objects": [{"what": "un tavolo con sopra un vaso"}]}))
    assert [(o.name, o.where, o.of) for o in spec.objects] == [("tavolo", "", ""), ("vaso", "on", "tavolo")]


@pytest.mark.parametrize("objects, kept", [
    ([{"what": "duck"}, {"what": "duck", "where": "in", "of": "aquarium"}, {"what": "aquarium"}], 1),
    ([{"what": "cat", "where": "on", "of": "sofa"}, {"what": "sofa"}, {"what": "cat", "where": "on", "of": "sofa"}],
     1),
])
def test_a_thing_said_twice_is_kept_once_with_its_place(objects, kept):
    spec, notes = tidy(_spec({"setting": "room", "objects": objects}))
    name = objects[0]["what"]
    mine = [o for o in spec.objects if o.name == name]
    assert len(mine) == kept and mine[0].where and any(n.startswith("said twice") for n in notes)


@pytest.mark.parametrize("objects", [
    [{"what": "chair", "where": "next_to", "of": "table"}, {"what": "chair", "where": "next_to", "of": "sofa"},
     {"what": "table"}, {"what": "sofa"}],                                   # two places: two chairs
    [{"what": "box", "where": "on", "of": "box"}, {"what": "box"}],          # a box on a box: two boxes
    [{"what": "duck", "count": 2}, {"what": "duck", "count": 3}],            # counts asked
    [{"what": "red cat"}, {"what": "cat"}], [{"what": "glass vase"}, {"what": "vase"}],   # details asked
    [{"what": "zorblax"}, {"what": "zorblax"}],                              # unknown names are never one thing
])
def test_things_that_differ_are_never_merged(objects):
    spec, notes = tidy(_spec({"setting": "room", "objects": objects}))
    assert len(spec.objects) == len(objects) and not any(n.startswith("said twice") for n in notes)


def test_a_whole_spec_says_nothing_about_water():
    _spec_, plan, notes = _tool_path(WHOLE)
    assert not any("water" in n for n in notes), notes
    objects = _objects(plan)
    assert objects["aquarium"]["support"] == objects["table_round"]["id"]
    assert objects["duck"]["support"] == objects["aquarium"]["id"]


def test_tidy_is_idempotent():
    for raw in SPECS.values():
        once, _ = tidy(_spec(raw))
        assert tidy(once) == (once, [])


# ---- 1. compound names

@pytest.mark.parametrize("name, outer, held, count", [
    ("plastic aquarium with water, containing one duck", "plastic aquarium with water", "duck", 1),
    ("a jar holding three apples", "a jar", "apples", 3),
    ("an aquarium with two ducks inside", "an aquarium", "ducks", 2),
    ("una boccia con dentro una mela", "una boccia", "mela", 1),
    ("un acquario che contiene due anatre", "un acquario", "anatre", 2),
    ("un bocal contenant une pomme", "un bocal", "pomme", 1),
    ("a table holding a vase", "a table", "vase", 1),
])
def test_a_compound_name_is_split(name, outer, held, count):
    assert compound(name) == (outer, held, count)


@pytest.mark.parametrize("name", ["duck", "plastic aquarium with water", "a duck containing a table",
                                  "a cat holding a fish", "a bowl containing a zorblax", "vaso con acqua"])
def test_one_thing_is_never_split(name):
    assert compound(name) is None


def test_a_split_never_adds_what_the_scene_has():
    spec, notes = tidy(_spec({"setting": "room", "objects": [{"what": "aquarium containing a duck"},
                                                             {"what": "anatra", "motion": "swim"}]}))
    assert [(o.name, o.where, o.of) for o in spec.objects] == [("aquarium", "", ""), ("anatra", "in", "aquarium")]


# ---- 2. what an `of` names

def test_an_of_naming_a_missing_thing_adds_it_once_and_a_shape_reaches_the_thing():
    spec, notes = tidy(_spec({"setting": "room", "objects": [
        {"what": "vase", "where": "on", "of": "round table"}, {"what": "lamp", "where": "on", "of": "round table"}]}))
    assert [o.name for o in spec.objects] == ["vase", "lamp", "round table"]
    spec, notes = tidy(_spec({"setting": "room", "objects": [{"what": "table"},
                                                             {"what": "vase", "where": "on", "of": "round table"}]}))
    assert spec.objects[0].name == "round table" and notes == ["table made round, as 'round table' says"]
    spec, _ = tidy(_spec({"setting": "room", "objects": [{"what": "dog", "where": "next_to", "of": "man"}]}))
    assert [o.name for o in spec.objects] == ["dog"]                    # never a person


# ---- 3. relations

def test_in_a_support_is_on_it_and_what_cannot_fly_is_never_above():
    spec, _ = tidy(_spec({"setting": "room", "objects": [
        {"what": "book", "where": "in", "of": "shelf"}, {"what": "shelf"},
        {"what": "vaso", "where": "above", "of": "tavolo"}, {"what": "tavolo"},
        {"what": "bird", "where": "above", "of": "tavolo"}, {"what": "fish", "where": "in", "of": "acquario"},
        {"what": "acquario"}]}))
    where = {o.name: o.where for o in spec.objects}
    assert where["book"] == "on" and where["vaso"] == "on" and where["bird"] == "above" and where["fish"] == "in"


@pytest.mark.parametrize("raw, held, holder", [
    ({"what": "ciotola", "where": "around", "of": "mela"}, "mela", "ciotola"),
    ({"what": "acquario", "where": "in", "of": "anatra"}, "anatra", "acquario"),
    ({"what": "bocal", "where": "around", "of": "pomme"}, "pomme", "bocal"),
    ({"what": "acuario", "where": "around", "of": "pato"}, "pato", "acuario"),
    ({"what": "Glaskugel", "where": "around", "of": "Apfel"}, "Apfel", "Glaskugel"),
    ({"what": "jar", "where": "around", "of": "apple"}, "apple", "jar"),
])
def test_containment_written_backwards_is_turned_round(raw, held, holder):
    spec, notes = tidy(_spec({"setting": "room", "objects": [raw, {"what": raw["of"]}]}))
    got = {o.name: (o.where, o.of) for o in spec.objects}
    assert got[holder] == ("", "") and got[held] == ("in", holder) and notes


def test_the_container_takes_the_place_its_contents_had():
    spec, _ = tidy(_spec({"setting": "room", "objects": [
        {"what": "duck", "where": "on", "of": "desk"}, {"what": "aquarium", "where": "around", "of": "duck"},
        {"what": "desk"}]}))
    got = {o.name: (o.where, o.of) for o in spec.objects}
    assert got["duck"] == ("in", "aquarium") and got["aquarium"] == ("on", "desk")


@pytest.mark.parametrize("raw", [
    {"what": "table", "where": "around", "of": "cat"},            # a table holds nothing inside
    {"what": "glass", "where": "around", "of": "dog"},            # a dog does not fit in a glass
    {"what": "fishbowl", "where": "around", "of": "vase"},        # a container is never put in another so
    {"what": "vase", "where": "in", "of": "table"},               # a table holds things: on it, never turned round
])
def test_containment_that_is_not_backwards_stays(raw):
    spec, _ = tidy(_spec({"setting": "room", "objects": [raw, {"what": raw["of"]}]}))
    assert spec.objects[1].where == ""


# ---- 4. motions

@pytest.mark.parametrize("raw, moved, still", [
    ({"objects": [{"what": "acquario", "motion": "swim"}, {"what": "anatra", "where": "in", "of": "acquario"}]},
     "anatra", "acquario"),
    ({"objects": [{"what": "table", "motion": "walk"}, {"what": "cat", "where": "on", "of": "table"}]},
     "cat", "table"),
    ({"objects": [{"what": "vase", "motion": "fly"}, {"what": "flower", "where": "in", "of": "vase"}]}, "", "vase"),
    ({"objects": [{"what": "car", "motion": "swim"}]}, "", "car"),
])
def test_a_motion_goes_to_what_can_do_it_or_is_dropped(raw, moved, still):
    spec, notes = tidy(_spec({"setting": "room", **raw}))
    motions = {o.name: o.motion for o in spec.objects}
    assert motions[still] == "none" and notes
    if moved:
        assert motions[moved] == raw["objects"][0]["motion"]
    else:
        assert all(m == "none" for m in motions.values())


# ---- water in a name

@pytest.mark.parametrize("name, key", [("round fish tank with water", "fishbowl"),
                                       ("fishbowl full of water", "fishbowl"), ("acquario pieno d'acqua", "aquarium"),
                                       ("vaso con acqua", "vase"), ("a glass filled with water", "glass"),
                                       ("un bocal rempli d'eau", "fishbowl")])
def test_water_in_a_container_is_made_never_noted(name, key):
    found = resolve(name)
    assert found.key == key and found.notes == ()
    assert found.water == (ITEMS[key].water or FILL)


@pytest.mark.parametrize("name, key", [
    ("red goldfish fish (poisson rouge)", "goldfish"), ("goldfish goldfish", "goldfish"), ("red fish gold", "fish"),
    ("acquario aquarium (boccia)", "aquarium"), ("round aquarium (acquario tondo)", "fishbowl"),
    ("tavolo table (mesa)", "table"), ("gatto cat (chat)", "cat"), ("dog (Hund)", "dog"), ("vase (vaso)", "vase"),
])
def test_the_items_own_names_repeated_or_translated_ask_nothing(name, key):
    found = resolve(name)
    assert found.key == key and found.notes == (), (name, found.notes)


@pytest.mark.parametrize("name, words", [
    ("goldfish with three tails (pesce rosso)", "three tails"), ("pesce rosso con le corna", "corna"),
    ("goldfish (kingyo)", "kingyo"), ("fish goldfish cat", "cat"),
])
def test_a_real_detail_beside_the_names_is_still_noted(name, words):
    assert any(words in n for n in resolve(name).notes), resolve(name).notes


def test_water_on_what_holds_none_is_still_noted():
    assert any("not made" in n for n in resolve("a table with water").notes)


def test_a_swimmer_in_a_dry_vase_gets_water_and_stays_under_it():
    _spec_, plan, _ = _tool_path({"setting": "room", "objects": [
        {"what": "turtle", "where": "in", "of": "vase", "motion": "swim"}, {"what": "vase"}]}, "")
    objects = _objects(plan)
    vase, turtle = objects["vase"], objects["turtle"]
    assert vase["water"] == FILL and vase["inner"]["water"] == pytest.approx(
        vase["location"][2] + FILL * vase["size"][2], abs=1e-3)
    assert turtle["motion"]["region"]["zmax"] <= vase["inner"]["water"]


# ---- shapes

@pytest.mark.parametrize("name, key, check", [
    ("tavolo quadrato", "table", lambda s: s[0] == pytest.approx(s[1])),
    ("square table", "table", lambda s: s[0] == pytest.approx(s[1])),
    ("long table", "table", lambda s: s[0] == pytest.approx(1.5 * ITEMS["table"].size[0])),
    ("mesa redonda", "table_round", lambda s: s[0] == s[1]),
    ("tavolo ovale", "table_round", lambda s: s[0] > s[1]),
    ("square round table", "table", lambda s: s[0] == pytest.approx(s[1])),
    ("tappeto rettangolare", "rug", lambda s: s[0] > s[1]),
])
def test_a_shape_asked_is_made(name, key, check):
    found = resolve(name)
    assert found.key == key and check(found.size) and found.notes == (), (name, found)


def test_a_shape_the_library_cannot_make_is_noted():
    assert any("not made" in n for n in resolve("square dog").notes)


def _index(tmp_path, assets: dict) -> str:
    root = tmp_path / "polyhaven"
    root.mkdir(parents=True)
    (root / "index.json").write_text(json.dumps({"licence": "CC0 1.0 Universal", "assets": assets}), encoding="utf-8")
    return str(tmp_path)


def _model(name: str, tags: list, dims: list) -> dict:
    return {"type": "model", "name": name, "tags": tags, "dimensions_m": dims, "files": {"gltf": "m.gltf"}}


def test_a_round_table_takes_only_a_round_model_else_its_own(tmp_path):
    rect = {"small_wooden_table_01": _model("Small Wooden Table 01", ["table", "wood"], [0.92, 0.44, 0.53]),
            "CoffeeTable_01": _model("Coffee Table 01", ["table", "coffee"], [1.0, 0.95, 0.6])}
    only_rect = _index(tmp_path / "a", rect)
    for name in ("round table", "tavolino", "tavolo rotondo"):
        _s, plan, _ = _tool_path({"setting": "room", "objects": [{"what": name}]}, "", only_rect)
        table = _objects(plan)["table_round"]
        assert table["source"] == "procedural", name                  # never the rectangular one
    both = _index(tmp_path / "b", {**rect, "round_wooden_table_02": _model("Round Wooden Table 02", ["circle"],
                                                                           [0.8, 0.8, 0.75])})
    _s, plan, _ = _tool_path({"setting": "room", "objects": [{"what": "round table"}]}, "", both)
    assert _objects(plan)["table_round"]["asset"]["id"] == "round_wooden_table_02"
    _s, plan, _ = _tool_path({"setting": "room", "objects": [{"what": "square table"}]}, "", both)
    assert _objects(plan)["table"]["source"] == "procedural"             # no model says square


# ---- the Blender side's water and oval table

@pytest.mark.parametrize("key", ["fishbowl", "aquarium"])
def test_a_tank_shows_its_surface_meniscus_and_waterline(key):
    item = ITEMS[key]
    parts = {p.name: p for p in lib_registry.build_parts(key, item.size, (0.8, 0.8, 0.8), item.material, 1, None,
                                                         item.water)}
    assert {"water", "surface", "meniscus"} <= set(parts)
    line = parts["glass"].shade["waterline"]
    assert line == pytest.approx(item.water * item.size[2], abs=1e-4)
    surface_z = [v[2] for v in parts["surface"].mesh[0]]
    assert min(surface_z) == pytest.approx(line, abs=0.002)            # just under the rim, at the water's top
    assert max(surface_z) < item.size[2]


@pytest.mark.parametrize("key", ["vase", "glass", "jar", "bowl"])
def test_a_vessel_asked_with_water_is_filled(key):
    item = ITEMS[key]
    dry = {p.name for p in lib_registry.build_parts(key, item.size, (0.8, 0.8, 0.8), "glass", 1, None, 0.0)}
    wet = {p.name: p for p in lib_registry.build_parts(key, item.size, (0.8, 0.8, 0.8), "glass", 1, None, FILL)}
    assert "water" not in dry and {"water", "surface", "meniscus"} <= set(wet)
    top = max(v[2] for v in wet["water"].mesh[0])
    assert top == pytest.approx(FILL * item.size[2], abs=1e-3)
    radius = max(math.hypot(v[0], v[1]) for v in wet["water"].mesh[0])
    assert radius < item.size[0] / 2                                    # inside the wall


def test_an_oval_table_is_drawn_oval():
    size = resolve("tavolo ovale").size
    parts = {p.name: p for p in lib_registry.build_parts("table_round", size, (0.5, 0.3, 0.2), "wood", 1)}
    xs = [v[0] for v in parts["top"].mesh[0]]
    ys = [v[1] for v in parts["top"].mesh[0]]
    assert max(xs) - min(xs) == pytest.approx(size[0], rel=0.02)
    assert max(ys) - min(ys) == pytest.approx(size[1], rel=0.02)
