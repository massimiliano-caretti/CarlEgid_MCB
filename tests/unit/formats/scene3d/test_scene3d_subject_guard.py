"""
The subject is seen (docs/SCENE3D.md, "The subject is seen"), checked without Blender on the pure halves:
  - visibility.py: the projection, the shares a shot must reach, a camera fixed by turning, a longer lens, coming
    closer or stepping back, the horizon and the sky kept in the frame, the verdict that fails a job, the exposure step;
  - the plan: the assets folder reaches Blender absolute ("~" expanded: live 2026-12-17 every sky and texture was
    silently left out), every plan carries a guard whose subject is an object the scene really builds, its rules
    from the setting (a horizon and a sky outdoors only) and the shot;
  - the owner's live request of 2026-12-17 (a horse in a forest to a lake among mountains, the model's shot "wide"):
    the follow shot is planned for every shot of a travelling hero in a landscape, and the horse takes a readable
    share of the frame (it was 3.5 % of the frame's height for 20 s);
  - a seeded sweep over every setting x light x shot x move x a hero of every class of the capabilities table: the
    planned camera, after the guard's own correction (visibility.correct, as Blender applies it), keeps the subject
    in the frame and large enough on every frame, and the horizon where the rule puts it outdoors;
  - the facts the tool's answer gives come from Blender's events (what was built, seen, corrected, not loaded) and
    the quality line says plainly when and why the render was made cheaper.
"""

from __future__ import annotations

import math
import random

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.blender_side import missing
from engine.formats.scene3d.blender_side.kits import compose_motion, shot as shot_kit, visibility as vis
from engine.formats.scene3d.capabilities import CLASSES, ITEM_CLASS
from engine.formats.scene3d.completion import complete
from engine.formats.scene3d.spec import LIGHTS, MOVES, OUTDOOR, SETTINGS, SHOTS, SpecError, parse_spec
from engine.formats.scene3d.storyline import complete_story
from engine.formats.scene3d.subject_guard import HORIZON, HORIZON_DEFAULT, MIN_SHARE, SKY, SKY_DEFAULT, guard_for
from engine.formats.scene3d.tidy import tidy
from engine.formats.scene3d.validator import InvalidScene
from engine.tools.media.scene3d_schemas import choice_words, to_spec

KITS = plans.available_kits()
REQUEST = ("voglio che mi crei un video 3d di 20 secondi renderizzato dove si vede un cavallo ch ecorre in un bosco "
           "tra gli alberi e arriva ad un lago bellissimo tra le montagne e li si ferma a pascolare")
LIVE = {"seconds": 20, "setting": "forest", "light": "sunset", "shot": "wide", "move": "follow",
        "objects": [{"what": "horse", "motion": "walk"}]}


def _plan(arguments: dict, request: str = "", assets_dir: str = ""):
    spec, _ = parse_spec(to_spec(choice_words(dict(arguments))), 60.0)
    spec, _ = tidy(spec)
    spec, _ = complete(spec, request)
    spec, _ = complete_story(spec, request, 60.0)
    return plans.build_plan(spec, engine="cycles", device="GPU", assets_dir=assets_dir, kits=KITS)[0]


def _step(plan: dict, kit: str) -> dict:
    return next((step["params"] for step in plan["steps"] if step["kit"] == kit), {})


def _centres(item: dict, frames: int, fps: float) -> list:
    if item.get("motion"):
        return compose_motion.track(item["motion"], frames, fps, float(item.get("yaw") or 0.0)).positions
    x, y, z = item["location"]
    return [(x, y, z + item["size"][2] / 2)] * frames


def _boxes(item: dict, centres: list) -> list:
    w, d, h = item["size"]
    r = max(w, d) / 2                                       # any heading: the box round its turns
    return [(cx - r, cy - r, cz - h / 2, cx + r, cy + r, cz + h / 2) for cx, cy, cz in centres]


def _simulate(plan: dict):
    """The planned camera (the shot kit's own pure planning), corrected as Blender's guard does: (cams, boxes)."""
    shot = _step(plan, "shot")
    objects = {item["id"]: item for item in _step(plan, "objects").get("objects") or []}
    frames, fps = int(plan["frame_end"]), float(plan["fps"])
    subject = _centres(objects[shot["subject"]], frames, fps) if shot.get("subject") in objects else None
    cams, looks, lens, lenses, _focus, _box, _move = shot_kit.plan_camera(shot, frames, fps, subject,
                                                                         list(shot["frame"]))
    lenses = lenses or [lens] * frames
    camera = [(c, vis._unit(vis._sub(k, c)), f) for c, k, f in zip(cams, looks, lenses)]
    guard = plan["guard"]
    watched = objects[guard["watch"][0]]
    boxes = _boxes(watched, _centres(watched, frames, fps))
    done = vis.correct(camera, boxes, guard["min_share"], guard["horizon"], 0.0, None)
    if done is not None:
        positions, looks, lenses, _focus, _changes = done
        camera = [(c, vis._unit(vis._sub(k, c)), f) for c, k, f in zip(positions, looks, lenses)]
    return camera, boxes


# ---- the pure maths ------------------------------------------------------------------------------------------------

def test_projection_and_box_view():
    cam, forward = (0.0, -10.0, 1.0), (0.0, 1.0, 0.0)
    x, y, depth = vis.project(cam, forward, 50.0, (0.0, 0.0, 1.0))
    assert (round(x, 6), round(y, 6), round(depth, 6)) == (0.5, 0.5, 10.0)
    view = vis.box_view(cam, forward, 50.0, vis.corners((-1, -1, 0, 1, 1, 2)))
    th = vis.tangents(50.0)[1]
    assert view.inside == pytest.approx(1.0)
    assert view.share == pytest.approx(2 / (2 * 9 * th), rel=0.15)        # its front face at 9 m
    behind = vis.box_view(cam, (0.0, -1.0, 0.0), 50.0, vis.corners((-1, -1, 0, 1, 1, 2)))
    assert behind.inside == 0.0


def test_wanted_shares_keep_the_shots_rhythm_and_a_floor():
    shares = [0.1] * 10 + [0.04] * 30                       # a wide opening, then a speck
    want = vis.wanted(shares, 0.2)
    assert sorted(want)[len(want) // 2] >= 0.2 - 1e-9        # the median reaches the minimum
    assert want[0] > want[-1]                                # the opening stays wider than the rest
    assert all(w >= vis.FLOOR * 0.2 for w in want)
    assert vis.wanted([0.3, 0.35, 0.4], 0.2) == [0.3, 0.35, 0.4]          # a good shot is left alone


def test_fix_zooms_comes_closer_turns_and_keeps_the_ground():
    box = (-1.15, -0.4, 0.0, 1.15, 0.4, 1.72)                # a horse
    far = ((27.0, -70.0, 33.0), vis._unit((-27.0, 70.0, -32.0)), 32.0)  # the live camera, 88 m away
    before = vis.box_view(*far, vis.corners(box))
    assert before.share < 0.05
    cam, forward, lens, changes = vis.fix(*far, vis.corners(box), 0.25, 0.0, lambda x, y: 0.0)
    after = vis.box_view(cam, forward, lens, vis.corners(box))
    assert after.share == pytest.approx(0.25, rel=0.05) and after.inside >= 0.98
    assert {"zoomed", "closer"} <= changes and lens <= vis.LENS_RANGE[1]
    assert cam[2] >= vis.CLEAR
    aside = ((0.0, -10.0, 1.0), (1.0, 0.0, 0.0), 50.0)       # looking away from it
    cam, forward, lens, changes = vis.fix(*aside, vis.corners(box), 0.2)
    assert "aimed" in changes and vis.box_view(cam, forward, lens, vis.corners(box)).inside >= 0.98
    near = ((0.0, -1.0, 1.0), (0.0, 1.0, 0.0), 50.0)          # far too close: wider, or a step back
    cam, forward, lens, changes = vis.fix(*near, vis.corners(box), 0.2)
    view = vis.box_view(cam, forward, lens, vis.corners(box))
    assert changes & {"wider", "further"} and view.share <= vis.TOO_BIG + 1e-6


def test_the_horizon_and_the_sky_stay_in_the_frame():
    box = (-1.0, -0.4, 0.0, 1.0, 0.4, 1.7)
    high = ((0.0, -30.0, 20.0), vis._unit((0.0, 30.0, -19.0)), 50.0)     # looking down from 20 m
    assert vis.horizon_y(high[1], high[2]) > 1.0                          # the sky out of the frame
    cam, forward, lens, changes = vis.fix(*high, vis.corners(box), 0.0, 0.78, lambda x, y: 0.0)
    assert changes & {"tilted", "lowered"}
    assert vis.horizon_y(forward, lens) <= 0.78 + 1e-6
    assert vis.box_view(cam, forward, lens, vis.corners(box)).inside >= 0.98
    level = ((0.0, -12.0, 1.5), (0.0, 1.0, 0.0), 55.0)
    skyline = math.radians(12.0)                                          # a far wood and mountains
    cam, forward, lens, changes = vis.sky_fix(*level, vis.corners(box), skyline, 0.15, 0.05, lambda x, y: 0.0)
    th = vis.tangents(lens)[1]
    assert vis.top_elevation(forward, lens) >= skyline + 0.15 * 2 * math.atan(th) - 1e-4
    assert vis.box_view(cam, forward, lens, vis.corners(box)).inside >= 0.98
    assert "sky" in changes
    assert vis.raise_horizon((0.0, 0.6, -0.8), 35.0, 0.8) != (0.0, 0.6, -0.8)


def test_the_verdict_fails_a_subject_out_of_frame_too_small_or_hidden():
    good = vis.View(0.4, 0.3, 0.6, 0.6, 0.3, 1.0, False)
    out = vis.View(1.1, 0.3, 1.3, 0.6, 0.3, 0.0, False)
    tiny = vis.View(0.5, 0.5, 0.51, 0.52, 0.02, 1.0, False)
    assert vis.verdict([good] * 10, 0.2, [True] * 5) == ""
    assert "out of the frame" in vis.verdict([good] * 8 + [out] * 2 + [out], 0.2)
    assert "too small" in vis.verdict([tiny] * 10, 0.2)
    assert "hidden" in vis.verdict([good] * 10, 0.2, [False, False, True, True])
    assert "hidden" in vis.verdict([], 0.0, [False, False, True])          # a hero inside its container


def test_the_exposure_step_reads_the_subject_never_past_the_limit():
    assert vis.exposure_step(0.2) == 0.0
    assert vis.exposure_step(0.05) > 0 and vis.exposure_step(0.05) <= vis.MAX_STOPS
    assert vis.exposure_step(0.97) < 0
    assert vis.exposure_step(0.05, used=vis.MAX_STOPS) == 0.0


def test_what_blender_could_not_load_is_recorded_once():
    missing.reset()
    missing.record("sky", "sunset_hdri", "/x/sunset.hdr", "the physical sky")
    missing.record("sky", "sunset_hdri", "/x/sunset.hdr", "the physical sky")
    missing.record("texture", "", "/x/grass_diff.jpg", "a plain colour")
    assert [m["kind"] for m in missing.taken()] == ["sky", "texture"]
    missing.reset()
    assert missing.taken() == []


# ---- the plan ------------------------------------------------------------------------------------------------------

def test_the_assets_folder_reaches_blender_absolute(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    plan = _plan({"setting": "meadow", "objects": [{"what": "cow"}]}, assets_dir="~/assets3d")
    assert plan["assets_dir"] == str(tmp_path / "assets3d")
    assert plans.absolute("") == ""


def test_the_guard_rules_come_from_the_setting_and_the_shot():
    for setting in SETTINGS:
        for shot in SHOTS:
            guard = guard_for(shot, setting, ["x"], "x")
            assert guard["min_share"] == MIN_SHARE[shot]
            outdoor = setting in OUTDOOR
            assert guard["horizon"] == (HORIZON.get(shot, HORIZON_DEFAULT) if outdoor else 0.0)
            assert guard["sky"] == (SKY.get(shot, SKY_DEFAULT) if outdoor else 0.0)
    assert guard_for("wide", "forest", [])["min_share"] == 0.0           # bare scenery: horizon and light only
    assert guard_for("wide", "lake", ["shark"], lives="water")["horizon"] == 0.0    # under the water: no horizon


def test_the_live_wide_shot_of_the_horse_follows_it_and_frames_it():
    plan = _plan(LIVE, REQUEST)
    shot = _step(plan, "shot")
    assert shot["shot"] == "wide" and shot["hero"]["follow"] >= 0.25     # the follow shot, a wide one
    guard = plan["guard"]
    assert guard["watch"] == [shot["subject"]] and guard["label"] == "horse" and guard["horizon"] > 0
    camera, boxes = _simulate(plan)
    views = [vis.box_view(c, f, lens, vis.corners(b)) for (c, f, lens), b in zip(camera, boxes)]
    shares = sorted(v.share for v in views)
    assert shares[len(shares) // 2] >= 0.2                                # 0.035 live
    assert vis.verdict(views, guard["min_share"]) == ""
    assert all(vis.horizon_y(f, lens) <= guard["horizon"] + 0.02 for _c, f, lens in camera)


def _hero_items() -> list[str]:
    """One library item of every class that has a motion or stands as a subject (the capabilities table)."""
    picked = {}
    for key, name in ITEM_CLASS.items():
        if name not in picked and name not in ("unknown", "wall_thing") and key not in ("runner", "cyclist",
                                                                                         "walker", "gull"):
            picked[name] = key
    return sorted(picked.values())


def test_the_sweep_every_setting_light_shot_and_move_keeps_the_subject_seen():
    rng = random.Random(20261218)
    heroes = _hero_items()
    assert len(heroes) >= 15
    checked, kinds = 0, set()
    combos = [(s, li, sh, m) for s in SETTINGS for li in LIGHTS for sh in SHOTS for m in MOVES]
    rng.shuffle(combos)
    seen = set()
    for setting, light, shot, move in combos[:600]:
        key = rng.choice(heroes)
        motions = sorted(CLASSES[ITEM_CLASS[key]].motions - {"none"}) or ["none"]
        motion = rng.choice(motions + ["none"])
        arguments = {"seconds": 3, "setting": setting, "light": light, "shot": shot, "move": move,
                     "objects": [{"what": key.replace("_", " "), "motion": motion}]}
        try:
            plan = _plan(arguments)
        except (SpecError, InvalidScene):
            continue                                       # refused before anything runs: never rendered
        guard = plan["guard"]
        lives = CLASSES[ITEM_CLASS[key]].lives if guard["watch"] and not guard["inside"] else "ground"
        open_air = setting in OUTDOOR and lives != "water"           # a swimmer's shot is under the water
        assert guard["horizon"] == (HORIZON.get(shot, HORIZON_DEFAULT) if open_air else 0.0)
        objects = {item["id"] for item in _step(plan, "objects").get("objects") or []}
        if not _step(plan, "shot") or not guard["watch"]:
            continue                                       # the beach's own camera: Blender's tests
        assert set(guard["watch"]) <= objects and (not guard["inside"] or guard["inside"] in objects)
        camera, boxes = _simulate(plan)
        views = [vis.box_view(c, f, lens, vis.corners(b)) for (c, f, lens), b in zip(camera, boxes)]
        why = vis.verdict(views, guard["min_share"])
        assert why == "", (arguments, why)
        if guard["horizon"]:
            assert all(vis.horizon_y(f, lens) <= guard["horizon"] + 0.03 for _c, f, lens in camera), arguments
        checked += 1
        kinds.add(ITEM_CLASS[key])
        seen |= {("setting", setting), ("light", light), ("shot", shot), ("move", move)}
    assert checked >= 500, checked
    assert kinds >= set(CLASSES) - {"unknown", "wall_thing"}, sorted(kinds)          # every class that can lead
    assert seen >= {("setting", v) for v in SETTINGS} | {("light", v) for v in LIGHTS} | \
        {("shot", v) for v in SHOTS} | {("move", v) for v in MOVES}
