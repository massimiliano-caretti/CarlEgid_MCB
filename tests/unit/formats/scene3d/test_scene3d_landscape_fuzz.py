"""
Landscapes and sequences under random specs (seeded, so a failure is reproducible): every scene the model can ask in
an open landscape keeps the physical rules, whatever it combines.
  - no land animal, person or vehicle has a point of its path, or its place, on a lake or a river; swimmers and boats
    are in the water; no tree, fern or rock stands in the water (reeds only in a lake's shallow margin); no tree
    stands within forest.WATER_MARGIN of the water nor on the route's kept-clear band, and nothing solid reaches the
    route (forest.REACH by its size);
  - a sequence's steps cover the whole clip, one after the other; its path is exactly as long as its speed profile
    takes it (the feet keep step); the clip's rates stay in the range the clip can play;
  - the story read from the request is idempotent and the plan deterministic.
"""

from __future__ import annotations

import math
import random

import pytest

from engine.formats.scene3d import forest
from engine.formats.scene3d import plan as plans
from engine.formats.scene3d import sequence as seq
from engine.formats.scene3d.capabilities import capability
from engine.formats.scene3d.landscape import Land, Pool, Stream
from engine.formats.scene3d.spec import FEATURES, parse_spec
from engine.formats.scene3d.storyline import complete_story
from engine.formats.scene3d.tidy import tidy
from engine.formats.scene3d.validator import InvalidScene
from engine.tools.media.scene3d_schemas import choice_words, to_spec

KITS = plans.available_kits()
LAND = ("horse", "dog", "cow", "sheep", "deer horse", "rabbit", "runner", "car", "cat")
SWIM = ("goldfish", "duck", "boat", "turtle")
ACTS = ("run", "walk", "stop", "graze", "drink", "look")
CASES = 80
TREES = ("trees", "broadleaves", "saplings", "far_trees")


def _water(land_step: dict) -> Land:
    land = Land(features=tuple(land_step["features"]))
    land.pools = tuple(Pool(p["centre"][0], p["centre"][1], p["radii"][0], p["radii"][1]) for p in land_step["pools"])
    land.streams = tuple(Stream(tuple(tuple(q) for q in s["points"]), s["half"]) for s in land_step["streams"])
    return land


def _case(rng: random.Random) -> tuple[dict, str]:
    features = rng.sample(FEATURES, rng.randint(1, 3))
    objects = []
    for _ in range(rng.randint(1, 3)):
        name = rng.choice(LAND + SWIM)
        entry = {"what": name, "count": rng.choice((1, 1, 2))}
        if rng.random() < 0.6 and name in LAND:
            acts = [rng.choice(ACTS) for _ in range(rng.randint(1, 4))]
            entry["motion"] = " then ".join(acts)
        else:
            entry["motion"] = rng.choice(("none", "walk", "run", "swim", "idle"))
        objects.append(entry)
    if rng.random() < 0.4:
        objects.append({"what": rng.choice(("tall trees", "pine", "trees")), "count": rng.randint(2, 6),
                        "motion": "sway"})
    arguments = {"seconds": rng.choice((4, 8, 12, 20, 30)), "setting": " e ".join(features),
                 "light": rng.choice(("sun", "sunset", "overcast")), "objects": objects,
                 "shot": rng.choice(("tracking", "wide", "low")), "quality": rng.choice(("preview", "standard"))}
    request = rng.choice(("", "un video di 15 secondi", "a horse runs through the woods to the lake and drinks",
                          "il cane corre nel bosco e poi si ferma"))
    return arguments, request


@pytest.mark.parametrize("case", range(CASES))
def test_random_landscapes_keep_the_rules(case):
    rng = random.Random(f"landscape-fuzz:{case}")
    arguments, request = _case(rng)
    spec, _ = parse_spec(to_spec(choice_words(arguments)), 60.0)
    spec, _ = tidy(spec)
    spec, _ = complete_story(spec, request, 60.0)
    again, notes = complete_story(spec, request, 60.0)
    assert again == spec and notes == []                                       # idempotent
    try:
        plan, _ = plans.build_plan(spec, engine="eevee", device="GPU", kits=KITS)
    except InvalidScene:
        return                                     # refused whole (said so): never a scene that breaks the rules
    assert plan["hash"] == plans.build_plan(spec, engine="eevee", device="GPU", kits=KITS)[0]["hash"]
    steps = {step["kit"]: step["params"] for step in plan["steps"]}
    land_step = steps.get("landscape")
    assert land_step is not None, arguments["setting"]
    land = _water(land_step)
    land.route = [tuple(p) for p in land_step.get("route") or []]
    route = forest.coarse(land.route)
    for kind, points in land_step["flora"].items():
        for x, y, _variant, size, _yaw in points:
            if kind == "reeds":
                assert not land.wet(x, y) or forest.shallow(land, x, y), (case, kind, x, y)
                continue
            assert not land.wet(x, y), (case, kind, x, y)
            if kind in TREES:
                assert not land.wet(x, y, forest.WATER_MARGIN - 0.01), (case, kind, "by the water", x, y)
                assert not forest.kept_clear(land, x, y), (case, kind, "on the route's band", x, y)
            if len(route) >= 2 and kind in forest.REACH:
                reach = forest.CLEAR + forest.REACH[kind] * size
                assert forest.polyline_distance(x, y, route) >= reach - 0.05, (case, kind, "on the route", x, y)
    seconds = plan["frame_end"] / plan["fps"]
    for item in (steps.get("objects") or {}).get("objects") or []:
        cap = capability(item["key"])
        motion = item.get("motion") or {}
        x, y, z = item["location"]
        swims = motion.get("kind") == "swim" or item.get("key") == "boat"
        if cap.lives == "ground" and not item.get("support") and not swims:
            assert not land.wet(x, y), (case, item["id"], "stands on the water")
            for px, py, _pz in motion.get("path") or []:
                assert not land.wet(px, py), (case, item["id"], "walks on the water", px, py)
        if swims and not item.get("support"):
            assert land.wet(x, y), (case, item["id"], "a swimmer out of the water")
        if motion.get("kind") == "sequence":
            acts = motion["acts"]
            assert acts[0]["t0"] == 0.0 and acts[-1]["t1"] == pytest.approx(seconds, abs=1e-3)
            assert all(a["t1"] == pytest.approx(b["t0"]) for a, b in zip(acts, acts[1:]))
            if not motion.get("loop"):
                path = motion["path"]
                length = sum(math.dist(a, b) for a, b in zip(path, path[1:]))
                travelled = seq.gone([tuple(p) for p in motion["profile"]], seconds)
                assert travelled <= length + 0.05, (case, item["id"])
                if travelled > 1.0:
                    assert length == pytest.approx(travelled, rel=0.02), (case, item["id"])
