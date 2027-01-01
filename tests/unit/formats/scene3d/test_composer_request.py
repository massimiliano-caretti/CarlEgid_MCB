"""
A weak model's spec made whole (engine/formats/scene3d/completion.py and compose.water_for_swimmers), without
Blender. The case: a small model names only the swimmer (here a turtle) of a request that puts it in an aquarium on a
desk; with no water of its own it would swim in a box the size of the room, in the air, far from the camera.
  - the request completion adds what the request names and the spec lacks, with the relations it states, in Italian,
    English, French, Spanish and German; it adds nothing when the request names nothing more, never duplicates what
    the model gave (fish = goldfish, aquarium = fishbowl), keeps the model's own relations, never adds people, kit
    items or the sun of a beach request, and a colour word that is also a thing ("rosa") stays a colour;
  - a swimmer with no water goes into a bowl, added on a small round table in a room, or on the table it was put on;
  - the camera frames the swimmer's tank and the table top under it, whatever the shot: every corner of the tank is
    in the frame on every frame and the tank takes a good share of it.
"""

from __future__ import annotations

import math

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.blender_side.kits import compose_motion, shot_math
from engine.formats.scene3d.completion import complete, mentions
from engine.formats.scene3d.library import ITEMS, canonical, match_item, normalise
from engine.formats.scene3d.spec import parse_spec
from engine.tools.media.scene3d_schemas import to_spec

KITS = plans.available_kits()
REQUEST = "mi serve una scena 3d con una piccola tartaruga che nuota in un acquario sopra una scrivania"
POOR = {"setting": "room", "shot": "orbit", "objects": [{"what": "turtle", "motion": "swim", "size": 0.15}]}


def _spec(raw: dict):
    return parse_spec(to_spec(raw))[0]


def _plan(raw: dict, request: str = ""):
    spec, notes = parse_spec(to_spec(raw))
    spec, more = complete(spec, request)
    plan, plan_notes = plans.build_plan(spec, engine="eevee", device="GPU", kits=KITS)
    return plan, notes + more + plan_notes


def _step(plan: dict, kit: str) -> dict:
    return next(step["params"] for step in plan["steps"] if step["kit"] == kit)


def _objects(plan: dict) -> dict:
    return {item["key"]: item for item in _step(plan, "objects")["objects"]}


def _corners(item: dict) -> list:
    (x, y, z), (w, d, h) = item["location"], item["size"]
    return [(x + sx * w / 2, y + sy * d / 2, z + sz * h) for sx in (-1, 1) for sy in (-1, 1) for sz in (0, 1)]


def _project(cam, look, point) -> tuple[float, float]:
    """The point in the camera's view: (x, y) as tangents of the angle from the view axis."""
    f = [b - a for a, b in zip(cam, look)]
    n = math.sqrt(sum(v * v for v in f))
    f = [v / n for v in f]
    r = [f[1], -f[0], 0.0]
    rn = math.hypot(r[0], r[1])
    r = [v / rn for v in r]
    u = [r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0]]
    p = [b - a for a, b in zip(cam, point)]
    depth = sum(a * b for a, b in zip(p, f))
    return sum(a * b for a, b in zip(p, r)) / depth, sum(a * b for a, b in zip(p, u)) / depth


def _framing(plan: dict, item: dict, frames: int = 96) -> tuple[bool, float]:
    """(every corner of the item is in view on every frame, the smallest share of the frame height it takes)."""
    shot = _step(plan, "shot")
    cams, looks, lens = shot_math.plan_shot(shot["frame"], frames, shot["shot"], shot["move"], shot["lens_mm"],
                                            walls=shot.get("walls"), ceiling=shot.get("ceiling") or 0.0)
    tan_v = math.tan(shot_math.fov_v(lens) / 2)
    tan_h = tan_v * shot_math.ASPECT
    inside, share = True, 1.0
    for cam, look in zip(cams, looks):
        points = [_project(cam, look, c) for c in _corners(item)]
        inside &= all(abs(x) <= tan_h * 1.001 and abs(y) <= tan_v * 1.001 for x, y in points)
        share = min(share, (max(y for _x, y in points) - min(y for _x, y in points)) / (2 * tan_v))
    return inside, share


# ---- the case

def test_a_spec_with_the_swimmer_alone_ends_with_it_in_the_tank_on_the_table():
    plan, notes = _plan(POOR, REQUEST)
    assert "added from your request: aquarium, table" in notes
    objects = _objects(plan)
    turtle, tank, table = objects["turtle"], objects["aquarium"], objects["table"]
    assert table["location"][2] == 0.0 and table["support"] == ""
    assert tank["relation"] == "on" and tank["support"] == table["id"]
    assert tank["location"][2] == pytest.approx(table["size"][2], abs=1e-3)
    assert turtle["relation"] == "in" and turtle["support"] == tank["id"]
    low, high = tank["inner"]["min"], tank["inner"]["max"]
    half = max(turtle["size"]) / 2
    for x, y, z in compose_motion.track(turtle["motion"], 192, 24.0).positions:   # in the water on every frame
        assert all(a <= at - half + 1e-6 and at + half <= b + 1e-6 for a, at, b in zip(low[:2], (x, y), high[:2]))
        assert low[2] <= z and z + turtle["size"][2] / 2 <= tank["inner"]["water"] + 1e-6
    assert plan["summary"]["objects"] == ["1 turtle (swim) in the aquarium", "1 aquarium on the table", "1 table"]


@pytest.mark.parametrize("shot, least", [("orbit", 0.5), ("tracking", 0.5), ("low", 0.5), ("wide", 0.33),
                                         ("aerial", 0.33)])
def test_the_camera_frames_the_tank_whatever_the_shot(shot, least):
    plan, _ = _plan({**POOR, "shot": shot}, REQUEST)
    frame = _step(plan, "shot")["frame"]
    assert max(frame[3] - frame[0], frame[4] - frame[1], frame[5] - frame[2]) < 1.0   # the tank, not the room
    inside, share = _framing(plan, _objects(plan)["aquarium"])
    assert inside and share >= least, (shot, share)


@pytest.mark.parametrize("raw, name, water", [
    (POOR, "turtle", "aquarium"),                                                    # too big for a bowl
    ({"setting": "studio", "objects": [{"what": "goldfish", "motion": "swim"}]}, "goldfish", "fishbowl")])
def test_a_swimmer_without_the_request_still_gets_its_water_on_a_table(raw, name, water):
    plan, notes = _plan(raw)
    assert f"added for the swimmer's water: {water}, small round table" in notes
    assert f"{name}: put in the {water} (it needs water)" in notes
    objects = _objects(plan)
    swimmer, bowl, table = objects[name], objects[water], objects["table_round"]
    assert swimmer["support"] == bowl["id"] and bowl["support"] == table["id"] and table["support"] == ""
    assert max(table["size"]) < 1.0                                                  # a small round table
    inside, share = _framing(plan, bowl)
    assert inside and share >= 0.4


def test_a_swimmer_put_on_a_piece_of_furniture_gets_its_bowl_there():
    plan, _ = _plan({"setting": "studio", "objects": [{"what": "pesce rosso", "where": "on", "of": "mensola"},
                                                      {"what": "mensola"}]})
    objects = _objects(plan)
    assert objects["fishbowl"]["support"] == objects["shelf"]["id"]
    assert objects["goldfish"]["support"] == objects["fishbowl"]["id"]
    assert "table_round" not in objects


def test_swimmers_in_water_settings_or_a_glass_get_no_bowl():
    for raw in ({"setting": "underwater", "objects": [{"what": "pesce rosso", "motion": "swim"}]},
                {"setting": "beach", "objects": [{"what": "delfino", "motion": "swim"}]},
                {"setting": "room", "objects": [{"what": "turtle", "where": "in", "of": "glass"},
                                                {"what": "glass"}]}):
        plan, notes = _plan(raw)
        assert not {"fishbowl", "aquarium"} & set(_objects(plan)) and not any("swimmer" in n for n in notes), raw


def test_a_small_swimmer_in_the_sea_stays_in_a_view_its_size():
    plan, _ = _plan({"setting": "underwater", "objects": [{"what": "pesce rosso", "motion": "swim"}]})
    frame = _step(plan, "shot")["frame"]
    assert max(frame[3] - frame[0], frame[4] - frame[1]) < 1.2
    shark, _ = _plan({"setting": "underwater", "objects": [{"what": "squalo", "motion": "swim"}]})
    frame = _step(shark, "shot")["frame"]
    assert max(frame[3] - frame[0], frame[4] - frame[1]) >= 7.0                       # unchanged for big ones


# ---- the request completion

@pytest.mark.parametrize("hero, request_text, added, relations", [
    ("turtle", REQUEST, ["aquarium", "table"], {"turtle": ("in", "aquarium"), "aquarium": ("on", "table")}),
    ("apple", "una mela verde in una boccia sopra un tavolo rotondo", ["fishbowl", "round table"],
     {"apple": ("in", "fishbowl"), "fishbowl": ("on", "round table")}),
    ("turtle", "una tartaruga nell'acquario sulla mensola", ["aquarium", "shelf"],
     {"turtle": ("in", "aquarium"), "aquarium": ("on", "shelf")}),
    ("apple", "uno scaffale in sala con sopra una boccia con una mela", ["shelf", "fishbowl"],
     {"fishbowl": ("on", "shelf"), "apple": ("in", "fishbowl")}),
    ("apple", "an apple lying in a round bowl on a wooden desk in a living room", ["fishbowl", "wooden table"],
     {"apple": ("in", "fishbowl"), "fishbowl": ("on", "wooden table")}),
    ("turtle", "a turtle inside an aquarium next to a bookcase", ["aquarium", "shelf"],
     {"turtle": ("in", "aquarium"), "aquarium": ("next_to", "shelf")}),
    ("apple", "une pomme dans un bocal sur une table", ["fishbowl", "table"],
     {"apple": ("in", "fishbowl"), "fishbowl": ("on", "table")}),
    ("apple", "una manzana en una pecera redonda sobre una mesa", ["fishbowl", "table"],
     {"apple": ("in", "fishbowl"), "fishbowl": ("on", "table")}),
    ("apple", "ein Apfel im Goldfischglas auf einem Tisch", ["fishbowl", "table"],
     {"apple": ("in", "fishbowl"), "fishbowl": ("on", "table")}),
    ("turtle", "un gatto sotto il tavolo e una lampada accanto al divano", ["cat", "table", "lamp", "sofa"],
     {"cat": ("under", "table"), "lamp": ("next_to", "sofa")}),
    ("turtle", "una tartaruga in una sala e un tavolo", ["table"], {}),
])
def test_the_request_completion_adds_what_is_named(hero, request_text, added, relations):
    spec, notes = complete(_spec({**POOR, "objects": [{"what": hero}]}), request_text)
    names = [obj.name for obj in spec.objects]
    assert names == [hero] + added
    assert notes[0] == f"added from your request: {', '.join(added)}"
    for obj in spec.objects:
        key = match_item(obj.name)[0]
        where = relations.get(key) or relations.get(obj.name)
        assert (obj.where, obj.of) == (where or ("", "")), (request_text, obj)


@pytest.mark.parametrize("request_text", [
    "creami un'animazione 3d di una tartaruga che nuota", "a 3D video of a turtle", "", "fammi un video 3d",
    "una tartaruga rosa che nuota", "a green turtle swimming", "un pesce palla che nuota"])
def test_the_completion_adds_nothing_when_the_request_names_nothing_more(request_text):
    spec = _spec(POOR)
    assert complete(spec, request_text) == (spec, [])


def test_the_completion_never_duplicates_and_keeps_the_models_choices():
    spec = _spec({"setting": "room", "objects": [{"what": "mela", "where": "in", "of": "boccia"},
                                                 {"what": "boccia", "where": "on", "of": "tavolino"},
                                                 {"what": "tavolino"}]})
    asked = "una mela dentro un acquario sopra un tavolo"
    assert complete(spec, asked) == (spec, [])                      # aquarium = round bowl, round table = table
    spec = _spec({"setting": "underwater", "objects": [{"what": "pesce"}]})
    assert complete(spec, "un pesce rosso tra le alghe") == (spec, [])                              # fish = goldfish
    spec = _spec({"setting": "room", "objects": [{"what": "turtle", "where": "next_to", "of": "sofa"},
                                                 {"what": "sofa"}]})
    done, notes = complete(spec, REQUEST)
    assert done.objects[0] == spec.objects[0] and notes == ["added from your request: aquarium, table",
                                                            "placed as your request says: aquarium on the table"]


@pytest.mark.parametrize("request_text", [
    "un gatto sulla sedia", "a cat on the chair", "un chat sur la chaise", "un gato sobre la silla",
    "eine Katze auf dem Stuhl", "il gatto sopra una sedia vicino al tavolo"])
@pytest.mark.parametrize("cat", [{"what": "gatto"}, {"what": "cat", "where": "on"},             # none, no `of`
                                 {"what": "cat", "where": "in", "of": "zorblax"},                # names nothing
                                 {"what": "cat", "where": "on", "of": "mela"}])                  # far too small
def test_a_relation_the_request_states_fills_one_missing_or_impossible(request_text, cat):
    spec, notes = complete(_spec({"setting": "room", "objects": [cat, {"what": "sedia"}, {"what": "mela"}]}),
                           request_text)
    assert (spec.objects[0].where, spec.objects[0].of) == ("on", "sedia"), (request_text, cat)
    assert any(n.startswith("placed as your request says: ") for n in notes)


def test_a_sound_relation_of_the_model_stays_and_no_loop_is_made():
    spec = _spec({"setting": "room", "objects": [{"what": "cat", "where": "under", "of": "chair"},
                                                 {"what": "chair"}]})
    assert complete(spec, "a cat on the chair") == (spec, [])
    spec = _spec({"setting": "room", "objects": [{"what": "cat", "where": "next_to", "of": "dog"}, {"what": "dog"}]})
    assert complete(spec, "a dog next to the cat") == (spec, [])        # the dog by the cat by the dog: no


def test_the_completion_never_adds_people_kits_or_the_sky():
    request = ("un filmato 3D di un porto con qualche ciclista e due passanti, onde calme, sole basso, una nuvola e "
               "tre gabbiani")
    spec = _spec({"waves": 0.2, "people": [{"kind": "walker", "count": 2}]})
    assert complete(spec, request) == (spec, [])
    assert complete(_spec(POOR), "un uomo guarda una tartaruga davanti alla sua casa") == (_spec(POOR), [])


def test_mentions_read_shapes_colours_and_compounds():
    keys = lambda text: [m.key for m in mentions(normalise(text))]            # noqa: E731
    assert keys("un acquario a forma di sfera accanto a un tavolo rotondo") == ["fishbowl", "table_round"]
    assert keys("un acquario sferico") == ["fishbowl"] and keys("un acquario") == ["aquarium"]
    assert keys("a round aquarium") == ["fishbowl"] and keys("a spherical fish tank") == ["fishbowl"]
    assert keys("un pesce rosa") == ["fish"] and keys("an orange goldfish") == ["goldfish"]
    assert keys("a glass vase") == ["vase"] and keys("un pesce palla") == []


def test_every_item_has_a_name_that_resolves_back_to_it():
    for key in ITEMS:
        if key != "primitive":
            assert match_item(canonical(key))[0] == key, key
