"""
A weak model's spec made whole (engine/formats/scene3d/completion.py and compose.water_for_swimmers), without
Blender. The live run of 2026-12-17: "creami un animazione 3d di un pesce rosso che sta dentro un acquario a forma
sferica su un tavolo in una sala" -> qwen3.5:4b called create_3d_scene with setting room, shot orbit and only
[goldfish, swim]; the fish swam in a box the size of the room, in the air, and the camera showed an empty room.
  - the request completion adds what the request names and the spec lacks, with the relations it states, in Italian,
    English, French, Spanish and German; it adds nothing when the request names nothing more, never duplicates what
    the model gave (fish = goldfish, aquarium = fishbowl), keeps the model's own relations, never adds people, kit
    items or the sun of a beach request, and a colour word that is also a thing ("rosa") stays a colour;
  - a swimmer with no water goes into a bowl, added on a small round table in a room, or on the table it was put on;
  - the camera frames the goldfish's bowl and the table top under it, whatever the shot: every corner of the bowl is
    in the frame on every frame and the bowl takes a good share of it.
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
REQUEST = ("creami un animazione 3d di un pesce rosso che sta dentro un acquario a forma sferica su un tavolo in una "
           "sala")
POOR = {"setting": "room", "shot": "orbit", "objects": [{"what": "goldfish", "motion": "swim"}]}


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


# ---- the live case

def test_the_live_case_ends_with_the_fish_in_the_bowl_on_the_table():
    plan, notes = _plan(POOR, REQUEST)
    assert "added from your request: fishbowl, table" in notes
    objects = _objects(plan)
    fish, bowl, table = objects["goldfish"], objects["fishbowl"], objects["table"]
    assert table["location"][2] == 0.0 and table["support"] == ""
    assert bowl["relation"] == "on" and bowl["support"] == table["id"]
    assert bowl["location"][2] == pytest.approx(table["size"][2], abs=1e-3)
    assert fish["relation"] == "in" and fish["support"] == bowl["id"]
    centre, radius = bowl["inner"]["centre"], bowl["inner"]["radius"]
    for x, y, z in compose_motion.track(fish["motion"], 192, 24.0).positions:     # in the water on every frame
        assert math.dist((x, y, z), centre) + max(fish["size"]) / 2 <= radius + 1e-6
        assert z + fish["size"][2] / 2 <= bowl["inner"]["water"] + 1e-6
    assert plan["summary"]["objects"] == ["1 goldfish (swim) in the fishbowl", "1 fishbowl on the table", "1 table"]


@pytest.mark.parametrize("shot, least", [("orbit", 0.5), ("tracking", 0.5), ("low", 0.5), ("wide", 0.33),
                                         ("aerial", 0.33)])
def test_the_camera_frames_the_bowl_whatever_the_shot(shot, least):
    plan, _ = _plan({**POOR, "shot": shot}, REQUEST)
    frame = _step(plan, "shot")["frame"]
    assert max(frame[3] - frame[0], frame[4] - frame[1], frame[5] - frame[2]) < 0.8   # the bowl, not the room
    inside, share = _framing(plan, _objects(plan)["fishbowl"])
    assert inside and share >= least, (shot, share)


def test_the_live_spec_without_the_request_still_gets_its_bowl_on_a_table():
    plan, notes = _plan(POOR)
    assert "added for the swimmer's water: fishbowl, small round table" in notes
    assert "goldfish: put in the fishbowl (it needs water)" in notes
    objects = _objects(plan)
    fish, bowl, table = objects["goldfish"], objects["fishbowl"], objects["table_round"]
    assert fish["support"] == bowl["id"] and bowl["support"] == table["id"] and table["support"] == ""
    assert max(table["size"]) < 1.0                                                  # a small round table
    inside, share = _framing(plan, bowl)
    assert inside and share >= 0.4


def test_a_swimmer_put_on_a_table_gets_its_bowl_there():
    plan, _ = _plan({"setting": "room", "objects": [{"what": "pesce rosso", "where": "on", "of": "tavolo"},
                                                    {"what": "tavolo"}]})
    objects = _objects(plan)
    assert objects["fishbowl"]["support"] == objects["table"]["id"]
    assert objects["goldfish"]["support"] == objects["fishbowl"]["id"]
    assert "table_round" not in objects


def test_swimmers_in_water_settings_or_a_glass_get_no_bowl():
    for raw in ({"setting": "underwater", "objects": [{"what": "pesce rosso", "motion": "swim"}]},
                {"setting": "beach", "objects": [{"what": "delfino", "motion": "swim"}]},
                {"setting": "room", "objects": [{"what": "goldfish", "where": "in", "of": "glass"},
                                                {"what": "glass"}]}):
        plan, notes = _plan(raw)
        assert "fishbowl" not in _objects(plan) and not any("swimmer" in n for n in notes), raw


def test_a_small_swimmer_in_the_sea_stays_in_a_view_its_size():
    plan, _ = _plan({"setting": "underwater", "objects": [{"what": "pesce rosso", "motion": "swim"}]})
    frame = _step(plan, "shot")["frame"]
    assert max(frame[3] - frame[0], frame[4] - frame[1]) < 1.2
    shark, _ = _plan({"setting": "underwater", "objects": [{"what": "squalo", "motion": "swim"}]})
    frame = _step(shark, "shot")["frame"]
    assert max(frame[3] - frame[0], frame[4] - frame[1]) >= 7.0                       # unchanged for big ones


# ---- the request completion

@pytest.mark.parametrize("request_text, added, relations", [
    (REQUEST, ["fishbowl", "table"], {"goldfish": ("in", "fishbowl"), "fishbowl": ("on", "table")}),
    ("un pesce rosso dentro un acquario sferico su un tavolo rotondo", ["fishbowl", "round table"],
     {"goldfish": ("in", "fishbowl"), "fishbowl": ("on", "round table")}),
    ("un pesce rosso nell'acquario sul tavolo", ["aquarium", "table"],
     {"goldfish": ("in", "aquarium"), "aquarium": ("on", "table")}),
    ("un tavolo in sala con sopra una boccia con un pesce rosso", ["table", "fishbowl"],
     {"fishbowl": ("on", "table"), "goldfish": ("in", "fishbowl")}),
    ("a goldfish swimming in a round bowl on a wooden table in a living room", ["fishbowl", "wooden table"],
     {"goldfish": ("in", "fishbowl"), "fishbowl": ("on", "wooden table")}),
    ("a goldfish inside an aquarium next to a sofa", ["aquarium", "sofa"],
     {"goldfish": ("in", "aquarium"), "aquarium": ("next_to", "sofa")}),
    ("un poisson rouge dans un bocal sur une table", ["fishbowl", "table"],
     {"goldfish": ("in", "fishbowl"), "fishbowl": ("on", "table")}),
    ("un pez dorado en una pecera redonda sobre una mesa", ["fishbowl", "table"],
     {"goldfish": ("in", "fishbowl"), "fishbowl": ("on", "table")}),
    ("ein Goldfisch im Goldfischglas auf einem Tisch", ["fishbowl", "table"],
     {"goldfish": ("in", "fishbowl"), "fishbowl": ("on", "table")}),
    ("un gatto sotto il tavolo e una lampada accanto al divano", ["cat", "table", "lamp", "sofa"],
     {"cat": ("under", "table"), "lamp": ("next_to", "sofa")}),
    ("un pesce rosso in una sala e un tavolo", ["table"], {}),
])
def test_the_request_completion_adds_what_is_named(request_text, added, relations):
    spec, notes = complete(_spec(POOR), request_text)
    names = [obj.name for obj in spec.objects]
    assert names == ["goldfish"] + added
    assert notes[0] == f"added from your request: {', '.join(added)}"
    for obj in spec.objects:
        key = match_item(obj.name)[0]
        where = relations.get(key) or relations.get(obj.name)
        assert (obj.where, obj.of) == (where or ("", "")), (request_text, obj)


@pytest.mark.parametrize("request_text", [
    "creami un'animazione 3d di un pesce rosso che nuota", "a 3D video of a goldfish", "", "fammi un video 3d",
    "un pesce rosa che nuota", "an orange goldfish swimming", "un pesce palla che nuota"])
def test_the_completion_adds_nothing_when_the_request_names_nothing_more(request_text):
    spec = _spec(POOR)
    assert complete(spec, request_text) == (spec, [])


def test_the_completion_never_duplicates_and_keeps_the_models_choices():
    spec = _spec({"setting": "room", "objects": [{"what": "pesce", "where": "in", "of": "acquario"},
                                                 {"what": "acquario", "where": "on", "of": "tavolino"},
                                                 {"what": "tavolino"}]})
    assert complete(spec, REQUEST) == (spec, [])          # fish = goldfish, aquarium = round bowl, round table = table
    spec = _spec({"setting": "room", "objects": [{"what": "goldfish", "where": "next_to", "of": "sofa"},
                                                 {"what": "sofa"}]})
    done, notes = complete(spec, REQUEST)
    assert done.objects[0] == spec.objects[0] and notes == ["added from your request: fishbowl, table",
                                                            "placed as your request says: fishbowl on the table"]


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
    request = ("fammi un video 3D di maratoneti e ciclisti che corrono sulla spiaggia, mare mosso, sole, nuvole e "
               "qualche gabbiano")
    spec = _spec({"waves": 0.8, "people": [{"kind": "runner", "count": 6}]})
    assert complete(spec, request) == (spec, [])
    assert complete(_spec(POOR), "un uomo guarda un pesce rosso nella sua casa") == (_spec(POOR), [])


def test_mentions_read_shapes_colours_and_compounds():
    keys = lambda text: [m.key for m in mentions(normalise(text))]            # noqa: E731
    assert keys("un acquario a forma di sfera su un tavolo rotondo") == ["fishbowl", "table_round"]
    assert keys("un acquario sferico") == ["fishbowl"] and keys("un acquario") == ["aquarium"]
    assert keys("a round aquarium") == ["fishbowl"] and keys("a spherical fish tank") == ["fishbowl"]
    assert keys("un pesce rosa") == ["fish"] and keys("an orange goldfish") == ["goldfish"]
    assert keys("a glass vase") == ["vase"] and keys("un pesce palla") == []


def test_every_item_has_a_name_that_resolves_back_to_it():
    for key in ITEMS:
        if key != "primitive":
            assert match_item(canonical(key))[0] == key, key
