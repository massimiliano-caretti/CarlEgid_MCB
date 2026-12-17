"""
How a landscape reads, checked without Blender (the pure halves of the kits):
  - the follow shot keeps the hero a readable share of the frame's height (wider while the scene opens, about a third
    while it runs, a little less once it rests), with a lens in range and the camera no further than the open band;
  - a grazing animal's neck brings the muzzle down to the grass and never under the ground (graze.reach_down), for
    a long neck and a short one;
  - large things in the open (five or nine tall trees in a meadow, on a road, on a beach) are all placed: the stage
    grows with what it holds (layout.grown) instead of leaving them out;
  - the forest is planned fast enough for the engine's event loop (forest.flora vectorised).
"""

from __future__ import annotations

import math
import time

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.blender_side.kits import compose_motion, graze, shot_follow
from engine.formats.scene3d.completion import complete
from engine.formats.scene3d.landscape import CAMERA_BAND
from engine.formats.scene3d.spec import parse_spec
from engine.formats.scene3d.storyline import complete_story
from engine.formats.scene3d.tidy import tidy
from engine.tools.media.scene3d_schemas import choice_words, to_spec

KITS = plans.available_kits()
REQUEST = ("voglio che mi crei un video 3d di 20 secondi renderizzato dove si vede un cavallo che corre in un bosco "
           "tra gli alberi e arriva ad un lago bellissimo tra le montagne e li si ferma a pascolare")
QWEN = {"seconds": 8, "setting": "forest", "light": "sunset", "objects": [
    {"count": 1, "motion": "run", "of": "horse", "what": "realistic horse running"},
    {"count": 5, "motion": "sway", "of": "trees", "what": "tall trees"}], "shot": "tracking", "move": "follow"}


def _plan(arguments: dict, request: str = REQUEST, quality: str = "standard", engine: str = "cycles"):
    spec, _ = parse_spec(to_spec(choice_words({**arguments, "quality": quality})), 60.0)
    spec, _ = tidy(spec)
    spec, _ = complete(spec, request)
    spec, _ = complete_story(spec, request, 60.0)
    return spec, *plans.build_plan(spec, engine=engine, device="GPU", kits=KITS)


def _step(plan: dict, kit: str) -> dict:
    return next(step["params"] for step in plan["steps"] if step["kit"] == kit)


# ---- the follow shot -------------------------------------------------------------------------------------------------

def test_the_follow_shot_keeps_the_hero_a_readable_share_of_the_frame():
    _spec, plan, _notes = _plan(QWEN)
    shot = _step(plan, "shot")
    hero = shot["hero"]
    horse = next(item for item in _step(plan, "objects")["objects"] if item["id"] == shot["subject"])
    fps, frames = plan["fps"], plan["frame_end"]
    height = horse["size"][2]
    track = compose_motion.track(horse["motion"], frames, fps)
    subject = [(x, y, z + height / 2) for x, y, z in track.positions]
    cams, looks, lenses, focus = shot_follow.plan_follow(subject, hero, fps, int(shot.get("view") or 1))
    assert len(cams) == len(looks) == len(lenses) == len(focus) == frames
    shares = [shot_follow.hero_share(c, k, f, p, hero["height"]) for c, k, f, p in zip(cams, looks, lenses, subject)]
    assert all(0.08 <= s <= 0.4 for s in shares), (min(shares), max(shares))
    assert shares[0] < 0.2                                          # the opening seconds show the place
    running = [s for s, sp in zip(shares[int((hero["open_s"] + 3.0) * fps):], track.speed[int((hero["open_s"] + 3.0)
                                                                                            * fps):]) if sp > 3.0]
    assert running and 0.22 <= sum(running) / len(running) <= 0.36   # about a third while it runs
    assert all(shot_follow.LENS_RANGE[0] <= f <= shot_follow.LENS_RANGE[1] for f in lenses)
    for cam, p in zip(cams, subject):
        assert math.hypot(cam[0] - p[0], cam[1] - p[1]) <= CAMERA_BAND + 1e-6     # within the open band
        assert cam[2] > p[2] - height / 2                          # above the ground under the hero


# ---- grazing -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("neck", [1.0, 0.45])                     # a horse's long neck, a sheep's short one
def test_grazing_brings_the_muzzle_to_the_grass_never_under_the_ground(neck):
    # a quadruped facing +y, its side axis x, up z: the base of the neck at the withers, the neck, the head
    base = (0.0, 0.8, 1.15)                                          # in the chest, before the withers
    mid = (0.0, base[1] + 0.5 * neck, base[2] + 0.45 * neck)
    head = (0.0, base[1] + 0.95 * neck, base[2] + 0.7 * neck)
    mouths = [(dx, head[1] + 0.4, head[2] - 0.4 + dz) for dx in (-0.05, 0.05) for dz in (0.0, 0.1)]
    target = 0.06 * 1.8                                               # CLEARANCE of the rig's height
    shares, angle, low = graze.reach_down(mouths, [base, mid, head], (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), target)
    lowest = min(graze.muzzle_at(p, list(zip([base, mid, head], shares)), (1.0, 0.0, 0.0), angle)[2] for p in mouths)
    assert lowest == pytest.approx(low, abs=1e-6)
    assert low >= target - 1e-3                                       # never into the ground
    assert abs(angle) * max(shares) <= graze.JOINT_MAX + 1e-6         # no joint past its limit
    if neck == 1.0:
        assert low - target <= 0.05                                   # a long neck reaches into the grass
    else:
        assert low < mouths[0][2] - 0.3                               # a short one still comes well down


# ---- large things in the open --------------------------------------------------------------------------------------

@pytest.mark.parametrize("setting, count", [("meadow", 5), ("meadow", 9), ("road", 5), ("beach", 4)])
def test_large_things_in_the_open_are_all_placed(setting, count):
    arguments = {"seconds": 6, "setting": setting, "light": "sun", "shot": "wide",
                 "objects": [{"what": "tall trees", "count": count, "motion": "none"}]}
    _spec, plan, notes = _plan(arguments, request="")
    trees = [item for item in _step(plan, "objects")["objects"] if "tree" in item["key"]]
    assert len(trees) == count, notes
    assert not [n for n in notes if "free room" in n or "left out" in n], notes


# ---- the planner's speed -------------------------------------------------------------------------------------------

def test_the_forest_is_planned_without_blocking_the_event_loop():
    spec, _plan_, _notes = _plan(QWEN, quality="high")
    best = math.inf
    for _ in range(3):
        started = time.perf_counter()
        plans.build_plan(spec, engine="cycles", device="GPU", kits=KITS)
        best = min(best, time.perf_counter() - started)
    assert best < 0.25, best                     # ~40 ms measured: generous for a loaded machine
