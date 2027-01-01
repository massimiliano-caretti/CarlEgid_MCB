"""
The general 3D scene composer from spec to plan, without Blender (engine/formats/scene3d/compose.py, layout.py,
motions.py and the pure Blender-side maths compose_motion.py and shot_math.py):
  - the owner's request (a goldfish in a round bowl on a table in a room) becomes setting, sky, lighting, objects,
    shot and look steps; the table stands on the floor, the bowl on the table top, the fish inside the bowl's water
    and it stays inside for every frame of its swim;
  - relations: on rests on the top surface, next to touches nothing, many things on a floor or scattered on the land
    never overlap, everything in a room stays inside its walls;
  - the camera stays inside the walls, frames the subject's own size, keeps steady motion exactly, and still objects
    in its way leave the shot;
  - the plan is deterministic; the old beach requests make exactly the plan they made before the composer; a scene
    uses the installed Poly Haven assets only when their index is there.
"""

from __future__ import annotations

import json
import math

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.blender_side.kits import compose_motion, shot_math
from engine.formats.scene3d.layout import overlaps
from engine.formats.scene3d.spec import parse_spec

KITS = plans.available_kits()
GOLDFISH = {"seconds": 4, "environment": {"kind": "room"}, "objects": [
    {"what": "pesce rosso", "where": "in", "of": "acquario sferico", "motion": "swim"},
    {"what": "acquario sferico", "where": "on", "of": "tavolo rotondo"}, {"what": "tavolo rotondo"}]}


def _plan(raw: dict, assets_dir: str = ""):
    spec, notes = parse_spec(raw)
    plan, plan_notes = plans.build_plan(spec, engine="eevee", device="GPU", assets_dir=assets_dir, kits=KITS)
    return plan, notes + plan_notes


def _step(plan: dict, kit: str) -> dict:
    return next(step["params"] for step in plan["steps"] if step["kit"] == kit)


def _objects(plan: dict) -> dict:
    return {item["id"]: item for item in _step(plan, "objects")["objects"]}


def _box(item: dict) -> tuple:
    (x, y, z), (w, d, h) = item["location"], item["size"]
    if abs(item.get("yaw") or 0.0) % 180 == 90:
        w, d = d, w
    return (x - w / 2, y - d / 2, z, x + w / 2, y + d / 2, z + h)


def test_the_goldfish_in_a_bowl_on_a_table_in_a_room():
    plan, notes = _plan(GOLDFISH)
    assert notes == ["room dressed as a living room: rug, sofa, armchair, shelf, picture"]     # dressing.py
    assert [step["kit"] for step in plan["steps"]] == ["setting", "sky", "lighting", "objects", "shot", "look"]
    assert _step(plan, "look") == {"transmission": True}                   # glass and water: deeper light paths
    objects = _objects(plan)
    table, bowl, fish = objects["table_round_3_1"], objects["fishbowl_2_1"], objects["goldfish_1_1"]
    assert table["location"][2] == 0.0 and table["relation"] == ""
    assert bowl["location"][2] == pytest.approx(table["size"][2], abs=1e-3) and bowl["support"] == table["id"]
    assert fish["relation"] == "in" and fish["support"] == bowl["id"]
    assert bowl["water"] > 0 and bowl["inner"]["shape"] == "sphere"
    region = fish["motion"]["region"]
    centre, radius = bowl["inner"]["centre"], bowl["inner"]["radius"]
    water_top = bowl["inner"]["water"]
    moved = compose_motion.track(fish["motion"], 96, 24.0)
    assert moved.moving
    for x, y, z in moved.positions:                                      # the fish never leaves the water
        assert math.dist((x, y, z), centre) + max(fish["size"]) / 2 <= radius + 1e-6
        assert z + fish["size"][2] / 2 <= water_top + 1e-6
        assert region["zmin"] - 1e-6 <= z <= region["zmax"] + 1e-6
    shot = _step(plan, "shot")
    assert shot["walls"] and shot["frame"][3] - shot["frame"][0] < 0.6    # framed on the bowl, not the room
    assert _step(plan, "objects")["snippets"] == {}                     # reserved for custom code (not enabled)
    assert plan["summary"]["objects"][0] == "1 goldfish (swim) in the acquario sferico"


def test_on_and_next_to_rest_and_never_touch():
    plan, _ = _plan({"environment": {"kind": "room", "light": "lamp"}, "objects": [
        {"what": "gatto", "where": "on", "of": "divano"}, {"what": "divano blu"},
        {"what": "lampada da terra", "where": "next_to", "of": "divano"}, {"what": "sedie", "count": 6},
        {"what": "tavolo"}, {"what": "quadro"}]})
    objects = _objects(plan)
    sofa, cat, lamp = objects["sofa_2_1"], objects["cat_1_1"], objects["lamp_floor_3_1"]
    assert cat["support"] == sofa["id"] and sofa["location"][2] < cat["location"][2] < sofa["size"][2]
    stage = _step(plan, "setting")["stage"]
    x0, y0, x1, y1 = stage["walls"]
    floor = [o for o in objects.values() if not o["support"] and o["location"][2] == 0.0 and o["key"] != "rug"]
    assert lamp in floor and len(floor) >= 9                     # the dressing's rug lies flat under the others
    for a in floor:
        bx = _box(a)
        assert x0 - 1e-6 <= bx[0] and bx[3] <= x1 + 1e-6 and y0 - 1e-6 <= bx[1] and bx[4] <= y1 + 1e-6
        assert all(not overlaps(bx, _box(b)) for b in floor if b is not a)
    assert _step(plan, "lighting")["lamps"] == 1 and lamp["light"] > 0
    frame = _step(plan, "shot")["frame"]                                 # the cat, its sofa and the lamp beside it
    assert frame[0] <= _box(lamp)[0] + 1e-6 and frame[3] >= _box(lamp)[3] - 1e-6


def test_scattered_things_outdoors_spread_without_overlapping():
    plan, notes = _plan({"environment": {"kind": "road", "light": "sunset"},
                         "objects": [{"what": "macchina rossa", "motion": "drive"},
                                     {"what": "alberi", "count": 12, "where": "scattered"}]})
    assert not [n for n in notes if "no more free room" in n]
    objects = _objects(plan)
    trees = [o for o in objects.values() if o["key"] == "tree"]
    assert len(trees) == 12
    assert all(not overlaps(_box(a), _box(b)) for a in trees for b in trees if a is not b)
    car = objects["car_1_1"]
    assert car["motion"]["kind"] == "drive" and _step(plan, "shot")["move"] == "follow"
    assert _step(plan, "shot")["subject"] == car["id"]


def test_a_school_of_fish_keeps_together_underwater():
    plan, notes = _plan({"environment": {"kind": "underwater"},
                         "objects": [{"what": "pesci gialli", "count": 6, "motion": "swim"}]})
    fish = list(_objects(plan).values())
    xs = [f["location"][0] for f in fish]
    zs = [f["location"][2] for f in fish]
    assert max(xs) - min(xs) < 2.0 and min(zs) >= 0.3
    for f in fish:
        region = f["motion"]["region"]
        assert region["max"][2] - region["min"][2] <= 2.0                 # they keep roughly to their depth


def test_a_swimmer_with_no_water_goes_into_the_bowl():
    plan, notes = _plan({"environment": {"kind": "room"}, "objects": [
        {"what": "goldfish", "motion": "swim"}, {"what": "fishbowl", "where": "on", "of": "table"},
        {"what": "table"}]})
    assert "goldfish: put in the fishbowl (it needs water)" in notes
    assert _objects(plan)["goldfish_1_1"]["support"] == "fishbowl_2_1"


def test_the_camera_stays_in_the_room_and_frames_the_subject():
    frame = [-0.2, 1.8, 0.7, 0.2, 2.1, 1.0]
    cams, looks, lens = shot_math.plan_shot(frame, 48, "wide", "orbit", 50.0, walls=(-2.5, -2.1, 2.5, 2.1),
                                            ceiling=2.7)
    assert all(-2.35 <= x <= 2.35 and -1.95 <= y <= 1.95 and 0.15 <= z <= 2.58 for x, y, z in cams)
    assert 12.0 <= lens <= 50.0
    near = shot_math.fit_distance([-0.2, -0.2, 0, 0.2, 0.2, 0.3], 14.0, 50.0, 1.15)
    far = shot_math.fit_distance([-2.0, -2.0, 0, 2.0, 2.0, 1.5], 14.0, 50.0, 1.15)
    assert 0.3 < near < 2.0 < far


def test_following_keeps_a_steady_subject_centred():
    subject = [(-5.0 + 0.1 * i, 0.0, 0.5) for i in range(96)]
    smoothed = shot_math.smooth(subject, 10)
    assert [v for p in smoothed for v in p] == pytest.approx([v for p in subject for v in p])   # no lag at the ends
    cams, looks, _ = shot_math.plan_shot([-1, -0.5, 0, 1, 0.5, 1], 96, "tracking", "follow", 40.0, subject=subject)
    offsets = [round(c[0] - s[0], 3) for c, s in zip(cams, subject)]
    assert max(offsets) - min(offsets) < 0.02 and all(c[1] < 0 for c in cams)
    cams, _, _ = shot_math.plan_shot([-1, -0.5, 0, 1, 0.5, 1], 96, "tracking", "follow", 40.0, subject=subject,
                                     view=-1)
    assert all(c[1] > 0 for c in cams)                                      # the beach: inland, facing the sea


def test_still_objects_in_the_cameras_way_are_found():
    cams, looks = [(0.0, -10.0, 1.0)] * 10, [(0.0, 0.0, 1.0)] * 10
    boxes = {"palm": (-0.3, -6.0, 0.0, 0.3, -5.4, 6.0), "rock": (4.0, -6.0, 0.0, 5.0, -5.0, 1.0),
             "dog": (-0.5, -0.5, 0.0, 0.5, 0.5, 1.0)}
    assert shot_math.blockers(cams, looks, boxes, keep={"dog"}) == ["palm"]
    assert shot_math.blockers(cams, looks, boxes, frame_box=(-1, -7, 0, 1, 1, 2)) == []


def test_the_plan_is_deterministic_and_the_seed_matters():
    first, _ = _plan(GOLDFISH)
    again, _ = _plan(json.loads(json.dumps(GOLDFISH)))
    assert first["hash"] == again["hash"] and plans.dumps(first) == plans.dumps(again)
    other, _ = _plan({**GOLDFISH, "seed": 12345})
    assert other["hash"] != first["hash"]


@pytest.mark.parametrize("raw", [{}, {"environment": {"sky": {"time_of_day": "sunset"}}, "birds": {"count": 5}},
                                 {"actors": {"groups": [{"kind": "runner", "count": 4}]}, "camera": {"shot": "wide"}}])
def test_the_old_beach_requests_keep_their_plan(raw):
    plan, _ = _plan(raw)
    kits = [step["kit"] for step in plan["steps"]]
    assert kits[:3] == ["beach", "ocean", "sky"] and "camera" in kits and "objects" not in kits
    assert "summary" not in plan and "shot" not in kits


def test_a_beach_with_objects_is_composed_on_the_same_beach():
    plan, _ = _plan({"environment": {"kind": "beach"}, "objects": [{"what": "cane", "motion": "run"},
                                                                    {"what": "gabbiani", "count": 4}],
                     "actors": {"groups": [{"kind": "runner", "count": 3}]}})
    kits = [step["kit"] for step in plan["steps"]]
    assert kits[:3] == ["beach", "ocean", "sky"] and "objects" in kits and "actors" in kits
    assert _step(plan, "gulls")["count"] == 4                                # gulls stay with their kit
    assert _step(plan, "shot")["view"] == -1 and "camera" not in kits


def test_installed_assets_are_used_only_when_their_index_is_there(tmp_path):
    root = tmp_path / "polyhaven"
    root.mkdir()
    (root / "index.json").write_text(json.dumps({"licence": "CC0 1.0 Universal", "assets": {
        "WoodenChair_01": {"type": "model", "name": "Wooden Chair", "tags": ["chair"], "dimensions_m": [0.5, 0.5, 0.9],
                           "files": {"gltf": "models/WoodenChair_01/WoodenChair_01_1k.gltf"}},
        "teapot_01": {"type": "model", "name": "Teapot", "tags": ["teapot"], "dimensions_m": [0.25, 0.16, 0.18],
                      "files": {"gltf": "models/teapot_01/teapot_01_1k.gltf"}},
        "studio_small_03": {"type": "hdri", "name": "Studio Small 03", "tags": ["studio"],
                            "files": {"hdr": "hdris/studio_small_03.hdr"}},
        "wood_floor": {"type": "texture", "name": "Wood Floor", "tags": ["wood", "floor"],
                       "files": {"diffuse": "textures/wood_floor/diff.jpg"}}}}), encoding="utf-8")
    raw = {"environment": {"kind": "room"}, "objects": [{"what": "sedia"}, {"what": "teapot", "where": "on",
                                                                             "of": "tavolo"}, {"what": "tavolo"}]}
    bare, bare_notes = _plan(raw)
    used, used_notes = _plan(raw, str(tmp_path))
    assert all(item.get("source") != "asset" for item in _objects(bare).values())
    assert "'teapot' is not in the object library: drawn as a simple shape" in bare_notes
    objects = _objects(used)
    assert objects["chair_1_1"]["source"] == "asset" and objects["chair_1_1"]["asset"]["id"] == "WoodenChair_01"
    assert objects["primitive_2_1"]["asset"]["id"] == "teapot_01"
    assert objects["primitive_2_1"]["size"] == [0.25, 0.16, 0.18]
    assert "teapot: Poly Haven model teapot_01 (CC0)" in used_notes
    assert not [n for n in used_notes if "not in the object library" in n]
    assert _step(used, "setting")["textures"]["floor_wood"]["id"] == "wood_floor"
    assert "WoodenChair_01" in used["summary"]["assets"] and used["hash"] != bare["hash"]


def test_an_asset_stands_in_only_where_it_fits(tmp_path):
    root = tmp_path / "polyhaven"
    root.mkdir()
    (root / "index.json").write_text(json.dumps({"licence": "CC0 1.0 Universal", "assets": {
        "tea_set_01": {"type": "model", "name": "Tea Set 01", "tags": ["tea", "cup"], "dimensions_m": [0.92, 0.48, 0.17],
                       "files": {"gltf": "models/tea_set_01/tea_set_01_1k.gltf"}},
        "Sofa_01": {"type": "model", "name": "Sofa 01", "tags": ["sofa"], "dimensions_m": [2.1, 0.95, 0.8],
                    "files": {"gltf": "models/Sofa_01/Sofa_01_1k.gltf"}},
        "island_tree_01": {"type": "model", "name": "Island Tree 01", "tags": ["tree"],
                           "dimensions_m": [12.5, 4.8, 5.0], "files": {"gltf": "models/island_tree_01/t.gltf"}}}}),
        encoding="utf-8")
    plan, _ = _plan({"environment": {"kind": "room"}, "objects": [
        {"what": "tazza"}, {"what": "divano"}, {"what": "gatto", "where": "on", "of": "divano"}]}, str(tmp_path))
    objects = _objects(plan)
    assert objects["cup_1_1"].get("source") != "asset"               # a cup is not a tea set tagged "cup"
    assert objects["sofa_2_1"].get("source") != "asset"              # the cat needs the seat the layout knows
    plan, _ = _plan({"environment": {"kind": "room"}, "objects": [{"what": "divano"}, {"what": "divano rosso"}]},
                    str(tmp_path))
    objects = _objects(plan)
    assert objects["sofa_1_1"]["asset"]["id"] == "Sofa_01"
    assert objects["sofa_2_1"].get("source") != "asset"              # a colour asked for: the builder draws it
    plan, _ = _plan({"environment": {"kind": "meadow"}, "objects": [{"what": "albero"}]}, str(tmp_path))
    assert _objects(plan)["tree_1_1"].get("source") != "asset"       # 12 m lying sideways is not a 5 m tree
