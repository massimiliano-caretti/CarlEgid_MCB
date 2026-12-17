"""
Landscapes, sequences over time and the length a request asks (engine/formats/scene3d/landscape.py, sequence.py,
storyline.py, compose_landscape.py; the Blender side's pure maths: landscape_terrain.py, compose_motion "sequence",
shot_math.headings), without Blender. The live run of 2026-12-17 (qwen3.5:4b): "voglio che mi crei un video 3d di 20
secondi renderizzato dove si vede un cavallo che corre in un bosco tra gli alberi e arriva ad un lago bellissimo tra
le montagne e li si ferma a pascolare" -> the model asked setting "forest" (refused: not a setting), then rendered
8 s of a flat meadow with 5 trees and a horse running in place.
  - the model's words map onto the declared choices before the strict check (forest, "bosco e lago", hills -> a
    meadow with hills); a word that means nothing the tool makes stays refused, with the valid choices;
  - the request's length, landscapes and sequence win over the spec, in five languages; over the limit: refused;
  - the owner's scene: 20 s, a forest that opens onto a lake among mountains, the horse runs along a route through
    the forest, slows to a walk, stops by the lake and grazes, the camera following; Cycles for the water;
  - sequences cover the clip exactly, their distance is the integral of their speed (the path is that long), the
    clips' rates keep the feet in step with that speed; the Blender side follows the same integral and keeps the
    heading while the thing stands.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from engine.formats.scene3d import forest
from engine.formats.scene3d import plan as plans
from engine.formats.scene3d import sequence as seq
from engine.formats.scene3d.assets_quaternius import RATE, STRIDE, acts_for
from engine.formats.scene3d.blender_side.kits import compose_motion, landscape_terrain, shot_math
from engine.formats.scene3d.completion import complete
from engine.formats.scene3d.engine_choice import choose
from engine.formats.scene3d.landscape import plan_land
from engine.formats.scene3d.spec import SpecError, parse_spec, setting_of
from engine.formats.scene3d.storyline import complete_story, features_in, seconds_in, sequence_in
from engine.formats.scene3d.tidy import tidy
from engine.tools.framework.arguments import check_arguments
from engine.tools.media.scene3d import Create3DSceneTool
from engine.tools.media.scene3d_schemas import choice_words, to_spec

KITS = plans.available_kits()
HORSE_CLIPS = {"clips": ["Armature|Death", "Armature|Idle", "Armature|Jump", "Armature|Run", "Armature|Walk",
                         "Armature|WalkSlow"]}
REQUEST = ("voglio che mi crei un video 3d di 20 secondi renderizzato dove si vede un cavallo che corre in un bosco "
           "tra gli alberi e arriva ad un lago bellissimo tra le montagne e li si ferma a pascolare")
QWEN = {"seconds": 8, "setting": "forest", "light": "sunset", "objects": [
    {"count": 1, "motion": "run", "of": "horse", "what": "realistic horse running"},
    {"count": 5, "motion": "sway", "of": "trees", "what": "tall trees"}], "shot": "tracking", "move": "follow",
    "quality": "high"}


def _spec(arguments: dict, request: str = REQUEST):
    spec, notes = parse_spec(to_spec(choice_words(arguments)), 60.0)
    spec, more = tidy(spec)
    spec, completed = complete(spec, request)
    spec, story = complete_story(spec, request, 60.0)
    return spec, notes + more + completed + story


def _plan(arguments: dict, request: str = REQUEST, quality: str = "standard"):
    spec, notes = _spec({**arguments, "quality": quality}, request)
    plan, more = plans.build_plan(spec, engine="cycles", device="GPU", kits=KITS)
    return spec, plan, notes + more


def _step(plan: dict, kit: str) -> dict:
    return next(step["params"] for step in plan["steps"] if step["kit"] == kit)


def _check(arguments: dict):
    tool = Create3DSceneTool()
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)


# ---- the model's words -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, setting, features", [
    ("forest", "forest", None), ("Bosco", "forest", None), ("bosco e lago tra le montagne", "forest",
                                                               ["lake", "mountains"]),
    ("lakeside", "lake", None), ("hills", "meadow", ["hills"]), ("fiume", "meadow", ["river"]),
    ("forêt", "forest", None), ("Wald mit See", "forest", ["lake"]), ("montañas", "mountains", None)])
def test_the_models_setting_words_map_onto_the_choices(said, setting, features):
    check = _check({"setting": said})
    assert not check.violations, check.violations
    assert check.arguments["setting"] == setting and check.arguments.get("features") == features


def test_a_setting_the_tool_cannot_make_stays_refused_with_the_choices():
    check = _check({"setting": "desert"})
    assert check.violations and "forest" in str(check.violations) and "meadow" in str(check.violations)
    with pytest.raises(SpecError, match="desert"):
        parse_spec({"environment": {"kind": "desert"}})


def test_motion_words_become_a_sequence():
    check = _check({"setting": "meadow", "objects": [{"what": "horse", "motion": "run then graze"}]})
    assert not check.violations, check.violations
    entry = check.arguments["objects"][0]
    assert entry["motion"] == "run" and entry["sequence"] == ["run", "graze"]
    assert setting_of("un bosco con un lago") == ("forest", ("forest", "lake"))


# ---- the request's own words ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("request_text, seconds, features, acts", [
    (REQUEST, 20.0, ["forest", "lake", "mountains"], [("run", "forest"), ("run", "lake"), ("graze", "")]),
    ("make a 20 second 3d video of a horse running through a forest until it reaches a lake among the mountains, "
     "then it stops and grazes", 20.0, ["forest", "lake", "mountains"],
     [("run", "forest"), ("run", "lake"), ("graze", "")]),
    ("une vidéo 3d de 20 secondes d'un cheval qui court dans une forêt et arrive à un lac entre les montagnes, où il "
     "s'arrête pour brouter", 20.0, ["forest", "lake", "mountains"], [("run", "forest"), ("run", "lake"),
                                                                      ("graze", "")]),
    ("un vídeo 3d de 20 segundos de un caballo que corre por un bosque y llega a un lago entre las montañas, donde se "
     "detiene a pastar", 20.0, ["forest", "lake", "mountains"], [("run", "forest"), ("run", "lake"), ("graze", "")]),
    ("ein 3D-Video von 20 Sekunden: ein Pferd läuft durch einen Wald, kommt an einen See zwischen den Bergen und "
     "bleibt dort stehen, um zu grasen", 20.0, ["forest", "lake", "mountains"],
     [("run", "forest"), ("run", "lake"), ("graze", "")]),
])
def test_the_request_gives_the_length_the_landscape_and_the_sequence(request_text, seconds, features, acts):
    assert seconds_in(request_text) == seconds
    assert features_in(request_text) == features
    assert sequence_in(request_text, "horse") == acts


def test_lengths_in_words_and_minutes_and_the_limit():
    assert seconds_in("un cane che cammina in un prato per mezzo minuto") == 30.0
    assert seconds_in("a 2 minute video of a cat") == 120.0
    assert seconds_in("un gatto che dorme") is None
    spec, _ = parse_spec({"seconds": 8, "environment": {"kind": "meadow"}})
    with pytest.raises(SpecError, match="at most 60"):
        complete_story(spec, "un video di 2 minuti di un gatto", 60.0)


def test_a_request_that_says_nothing_more_changes_nothing():
    spec, _ = parse_spec(to_spec({"setting": "meadow", "objects": [{"what": "dog", "motion": "walk"}]}))
    assert complete_story(spec, "un cane in un prato", 60.0) == (spec, [])
    assert complete_story(spec, "", 60.0) == (spec, [])


def test_what_cannot_act_gets_no_sequence():
    spec, notes = _spec(QWEN)
    trees = [obj for obj in spec.objects if "tree" in obj.name]
    assert trees and not trees[0].sequence                  # "tra gli alberi e arriva": the trees do not arrive


# ---- the owner's scene -----------------------------------------------------------------------------------------------

def test_the_owners_horse_scene_is_a_forest_lake_and_mountains_of_20_seconds():
    spec, plan, notes = _plan(QWEN)
    assert spec.seconds == 20.0 and plan["frame_end"] == 480
    assert spec.environment.kind == "forest" and spec.environment.features == ("forest", "lake", "mountains")
    land = _step(plan, "landscape")
    assert land["pools"] and land["mountains"] and land["route"] and land["flora"]["trees"]
    assert "setting" not in [step["kit"] for step in plan["steps"]]
    assert any("20 s" in n for n in notes) and any("part of the forest" in n for n in notes)
    horse = next(item for item in _step(plan, "objects")["objects"] if item["key"] == "horse")
    motion = horse["motion"]
    assert motion["kind"] == "sequence"
    assert [a["action"] for a in motion["acts"]] == ["run", "run", "walk", "graze"]
    assert [a["place"] for a in motion["acts"]][:2] == ["forest", "lake"]
    assert motion["acts"][-1]["t1"] == 20.0
    # it ends where it was placed, by the lake: its last point is the route's end, a few metres from the shore
    end = motion["path"][-1]
    assert end[:2] == pytest.approx(horse["location"][:2], abs=1e-3)
    pool = land["pools"][0]
    shore = pool["centre"][1] - pool["radii"][1]
    assert 3.0 <= shore - end[1] <= 9.0
    # the shot follows the horse, framed with room for the place round it
    shot = _step(plan, "shot")
    assert shot["subject"] == horse["id"] and shot["move"] == "follow" and shot["size_m"] < 12.0
    assert choose(plan["steps"], "standard").engine == "cycles"            # the lake's water: Cycles


def test_the_horse_never_walks_on_the_water_and_no_tree_stands_in_the_lake():
    spec, plan, _ = _plan(QWEN)
    land = _step(plan, "landscape")
    lake = plan_land(tuple(land["features"]), None, 0)
    lake.pools = tuple(type(lake.pools[0])(*p["centre"], *p["radii"]) for p in land["pools"])
    for item in _step(plan, "objects")["objects"]:
        for x, y, _z in item["motion"]["path"]:
            assert not lake.wet(x, y), (x, y)
    for kind, points in land["flora"].items():
        for x, y, *_rest in points:
            if kind == "reeds":                            # reeds stand in the shallows, never out in the lake
                assert not lake.wet(x, y) or forest.shallow(lake, x, y), (kind, x, y)
                continue
            margin = {"grass": 0.0, "pebbles": 0.0}.get(kind, 0.3)
            assert not lake.wet(x, y, margin), (kind, x, y)


def test_the_feet_keep_step_with_the_ground():
    _spec_, plan, _ = _plan(QWEN)
    horse = next(item for item in _step(plan, "objects")["objects"] if item["key"] == "horse")
    motion, length = horse["motion"], horse["size"][0]
    clip = acts_for(HORSE_CLIPS, motion, horse["size"])       # the Quaternius horse's clips (the model's own)
    for act in clip["acts"]:
        if act["hz"] > 0:
            speeds = {a["speed"] for a in motion["acts"] if a["t0"] >= act["t0"] - 1e-6 and a["t1"] <= act["t1"] + 1e-6}
            assert len(speeds) == 1
            name = act["name"].split("|")[-1].lower()
            assert act["hz"] * STRIDE[name] * length == pytest.approx(speeds.pop(), rel=1e-3)
            assert RATE[name][0] - 1e-6 <= act["hz"] <= RATE[name][1] + 1e-6
    assert clip["poses"] == [{"pose": "graze", "t0": motion["acts"][-1]["t0"], "t1": 20.0}]
    path_length = sum(math.dist(a, b) for a, b in zip(motion["path"], motion["path"][1:]))
    assert path_length == pytest.approx(seq.gone([tuple(p) for p in motion["profile"]], 20.0), rel=0.01)


def test_the_plan_is_deterministic_and_the_story_idempotent():
    spec, notes = _spec(QWEN)
    again, more = complete_story(spec, REQUEST, 60.0)
    assert again == spec and more == []
    first = _plan(QWEN)[1]
    assert first["hash"] == _plan(QWEN)[1]["hash"]


# ---- sequences ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("acts, seconds", [
    ((("run", "forest"), ("run", "lake"), ("graze", "")), 20.0), ((("walk", ""),), 8.0),
    ((("graze", ""),), 6.0), ((("run", ""), ("stop", ""), ("look", "")), 12.0), ((("walk", ""), ("run", "")), 3.0)])
def test_a_timeline_covers_the_clip_and_slows_before_it_stops(acts, seconds):
    steps = seq.timeline(acts, seconds, lambda action: 5.0 if action == "run" else 1.5)
    assert steps[0].t0 == 0.0 and steps[-1].t1 == seconds
    assert all(a.t1 == pytest.approx(b.t0) for a, b in zip(steps, steps[1:]))
    for a, b in zip(steps, steps[1:]):
        assert not (a.action == "run" and b.speed == 0.0 and seconds > 4 * seq.SLOW_DOWN)  # never dead stop
    points = seq.profile(steps)
    exact = sum((v0 + v1) / 2 * (t1 - t0) for (t0, v0), (t1, v1) in zip(points, points[1:]))
    assert seq.length(steps) == pytest.approx(exact)


def test_the_blender_side_follows_the_same_distance_and_keeps_its_heading():
    steps = seq.timeline((("run", "forest"), ("graze", "")), 10.0, lambda action: 5.0)
    plan = seq.as_plan(steps)
    total = seq.length(steps)
    motion = {"kind": "sequence", "path": [[-total, 0.0, 0.8], [0.0, 0.0, 0.8]], "start": [-total, 0.0, 0.8],
              "forward_deg": 0.0, **plan}
    fps = 24
    track = compose_motion.track(motion, 240, fps, 0.0)
    for f in (0, 48, 100, 239):
        assert compose_motion.gone(motion["profile"], f / fps) == pytest.approx(seq.gone(seq.profile(steps), f / fps))
    assert track.positions[-1][0] == pytest.approx(0.0, abs=1e-6)          # it ends where it was placed
    still = [i for i in range(240) if i / fps > steps[-1].t0 + 0.5]
    assert len({round(track.positions[i][0], 6) for i in still}) == 1       # it stands while it grazes
    assert max(abs(track.yaw[i]) for i in still) < 1e-6                     # facing the way it came
    assert track.speed[10] == pytest.approx(5.0) and track.speed[-1] == 0.0
    subject = [p for p in track.positions]
    heads = shot_math.headings(subject)
    assert heads[-1] == pytest.approx((1.0, 0.0))                           # the follow camera does not swing


# ---- the relief ----------------------------------------------------------------------------------------------------

def test_the_ground_is_flat_where_things_happen_and_the_lake_is_below_its_level():
    _spec_, plan, _ = _plan(QWEN)
    land = _step(plan, "landscape")
    route = np.array(land["route"])
    z = landscape_terrain.height(route[:, 0], route[:, 1], land)
    assert np.abs(z).max() < 0.02
    pool = land["pools"][0]
    assert landscape_terrain.height(np.array([pool["centre"][0]]), np.array([pool["centre"][1]]), land)[0] < \
        pool["level"] - 2.0
    far = landscape_terrain.height(np.array([0.0, 400.0]), np.array([2500.0, 3000.0]), land)
    assert far.max() > 300.0                                                  # the mountains rise far away
    xs, ys = landscape_terrain.axes(land, "preview")
    assert len(xs) * len(ys) < 400_000                                        # a grid Blender builds in seconds
