"""
The physical guarantees of a composed 3D scene (engine/formats/scene3d/capabilities.py and validator.py), checked
here frame by frame with the Blender side's own motion maths (blender_side/kits/compose_motion.track), independently
of the validator's envelopes:
  - the capabilities table covers every library item, and every rule reads it;
  - the library x motion sweep: every item that cannot fly, placed with every motion of the spec, ends grounded and
    still unless the motion is one it can do, in a room and on a table;
  - a seeded fuzz of a few thousand random specs (random items, relations, motions, counts, nonsense names and
    compound names "X containing Y"): after the repairs every plan keeps every invariant on every frame, or the scene
    is refused (InvalidScene) and never rendered;
  - the qwen3.5:4b spec of 2026-12-17 (the glass bowl flew round the room): the bowl rests on its table, still;
  - the validator stays fast (well under 50 ms for a normal scene).
"""

from __future__ import annotations

import math
import random
import time

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.blender_side.kits import compose_motion
from engine.formats.scene3d.capabilities import CLASSES, ITEM_CLASS, can_do, capability
from engine.formats.scene3d.layout_geometry import box_of, overlaps
from engine.formats.scene3d.library import ITEMS, canonical
from engine.formats.scene3d.spec import MOTIONS, RELATIONS, parse_spec
from engine.formats.scene3d.tidy import tidy
from engine.formats.scene3d.validator import InvalidScene
from engine.tools.media.scene3d_schemas import to_spec

EPS = 0.012
LEAVES = ("swim", "fly", "bob", "fall", "drift")
QWEN = {"setting": "room", "light": "morning", "objects": [
    {"count": 1, "motion": "swim", "of": "round table", "where": "in",
     "what": "spherical glass aquarium with water, containing one goldfish"}],
    "move": "pan", "shot": "wide", "quality": "standard"}


def _plan(raw: dict) -> dict:
    spec, _ = parse_spec(to_spec(raw))
    spec, _ = tidy(spec)
    return plans.build_plan(spec, engine="eevee", device="GPU")[0]


def _step(plan: dict, kit: str) -> dict | None:
    return next((step["params"] for step in plan["steps"] if step["kit"] == kit), None)


def _top(item: dict) -> float:
    return item["location"][2] + ITEMS[item["key"]].top * item["size"][2]


def _inside(region: dict, point, half: float = 0.0) -> bool:
    x, y, z = point
    if region["shape"] == "box":
        return all(region["min"][i] - EPS <= v <= region["max"][i] + EPS for i, v in enumerate((x, y, z)))
    cx, cy = region["centre"][0], region["centre"][1]
    if region["shape"] == "sphere":
        inside = math.dist((x, y, z), region["centre"]) + half <= region["radius"] + EPS
    else:
        inside = math.hypot(x - cx, y - cy) + half <= region["radius"] + EPS
    return inside and region["zmin"] - EPS <= z <= region["zmax"] + EPS


def broken(plan: dict) -> list[str]:
    """Every invariant the plan breaks on some frame (empty: the scene is sound)."""
    objects = _step(plan, "objects")
    if objects is None:
        return []
    stage = objects["stage"]
    frames = plan["frame_end"]
    items = {o["id"]: o for o in objects["objects"]}
    out = []
    for item in items.values():
        key, (w, d, h) = item["key"], item["size"]
        cap = capability(key)
        motion = item.get("motion")
        kind = motion["kind"] if motion else ""
        if kind and kind != "idle" and not cap.can(kind):
            out.append(f"{item['id']}: {kind} not in its class")
        if cap.container and kind not in ("", "idle"):
            out.append(f"{item['id']}: a container moves")
        positions = compose_motion.track(motion, frames, plan["fps"]).positions if motion else \
            [(item["location"][0], item["location"][1], item["location"][2] + h / 2)]
        support = items.get(item["support"])
        if kind == "swim":
            if item["relation"] == "in" and support is not None and support.get("inner"):
                region = dict(support["inner"])
                water = region.get("water")
                if water is None or any(z + h / 2 > water + EPS for _x, _y, z in positions):
                    out.append(f"{item['id']}: swims out of the water")
                if not all(_inside(region, p) for p in positions):
                    out.append(f"{item['id']}: swims out of its container")
            elif stage.get("water"):
                x0, y0, z0, x1, y1, z1 = stage["water"]
                if not all(x0 - 0.6 <= x <= x1 + 0.6 and z0 - 0.6 <= z <= z1 + 0.6 for x, _y, z in positions):
                    out.append(f"{item['id']}: swims out of the sea")
            else:
                out.append(f"{item['id']}: swims with no water")
        if kind == "fly" and any(z - h / 2 < -EPS for _x, _y, z in positions):
            out.append(f"{item['id']}: flies through the floor")
        if item["relation"] == "in" and kind != "swim" and support is not None and support.get("inner"):
            if not all(_inside(support["inner"], (x, y, z - h / 2)) for x, y, z in positions):
                out.append(f"{item['id']}: leaves its container")
        grounded = cap.lives == "ground" or (cap.lives == "surface" and "water" not in stage)
        if not grounded or kind in LEAVES or not stage.get("ground", True) or item.get("snap") or \
                item["relation"] == "in" or (support is not None and support["relation"] == "in"):
            continue
        rest = _top(support) if support is not None else 0.0
        if any(abs(z - h / 2 - rest) > EPS for _x, _y, z in positions):
            out.append(f"{item['id']}: not resting on {item['support'] or 'the floor'}")
        if support is not None and item["relation"] in ("on", "scattered") and kind:
            sx, sy = support["location"][0], support["location"][1]
            reach = max(support["size"][0], support["size"][1]) / 2 + EPS
            if any(abs(x - sx) > reach or abs(y - sy) > reach for x, y, _z in positions):
                out.append(f"{item['id']}: walks off its support")
    return out + _passing_through(plan, items)


def _flat_covering(item: dict) -> bool:
    """A rug or a mat lying on the floor (the room's dressing puts one under the person's objects on purpose)."""
    return item.get("key") == "rug" or (item.get("decor") and item["size"][2] <= 0.03 and item["location"][2] <= 0.03)


def _related(a: dict, b: dict) -> bool:
    return a["support"] == b["id"] or b["support"] == a["id"] or {"under", "above"} & {a["relation"], b["relation"]} \
        or (a["relation"] == b["relation"] == "in" and a["support"] == b["support"]) \
        or _flat_covering(a) or _flat_covering(b)


def _passing_through(plan: dict, items: dict) -> list[str]:
    """Two still things sharing space, or a walker, a driver or an orbit passing through a still thing."""
    out = []
    still = [o for o in items.values() if not o.get("motion") or o["motion"]["kind"] in ("idle", "rotate", "sway")]
    for i, a in enumerate(still):
        for b in still[i + 1:]:
            if not _related(a, b) and overlaps(box_of(a["location"], a["size"], a["yaw"]),
                                               box_of(b["location"], b["size"], b["yaw"])):
                out.append(f"{a['id']} and {b['id']} share space")
    for a in items.values():
        motion = a.get("motion") or {}
        if motion.get("kind") not in ("walk", "run", "drive", "ride", "path", "orbit"):
            continue
        reach = max(a["size"][0], a["size"][1])
        track = compose_motion.track(motion, plan["frame_end"], plan["fps"]).positions
        for b in still:
            if b["id"] != a["id"] and not _related(a, b) and any(
                    overlaps(box_of((x, y, z - a["size"][2] / 2), (reach * 0.7, reach * 0.7, a["size"][2])),
                             box_of(b["location"], b["size"], b["yaw"])) for x, y, z in track[::4]):
                out.append(f"{a['id']} passes through {b['id']}")
    return out


# ---- the table

def test_the_table_covers_the_library_and_only_names_real_motions():
    assert set(ITEM_CLASS) == set(ITEMS)
    for name, cap in CLASSES.items():
        assert cap.motions <= set(MOTIONS), name
        assert cap.lives in ("ground", "water", "air", "wall", "surface"), name
        assert "none" in cap.motions
    for key, item in ITEMS.items():                       # the table agrees with the library's own data
        cap = capability(key)
        assert cap.container == bool(item.inner), key
        if cap.water:
            assert item.water > 0, key


def test_containers_and_furniture_never_roam_and_unknown_names_stay_still():
    for key in ITEMS:
        cap = capability(key)
        if cap.container:
            assert cap.motions == {"none"}, key
    for motion in MOTIONS:
        assert can_do("primitive", motion) == (motion == "none")
        assert not can_do("fishbowl", motion) or motion == "none"
    assert can_do("goldfish", "swim") and can_do("car", "drive") and can_do("ball", "bob")
    assert not can_do("table", "walk") and not can_do("vase", "fly") and not can_do("car", "swim")


# ---- the sweep: every item that cannot fly, with every motion

SWEEP = [key for key in ITEMS if capability(key).lives != "air" and not ITEMS[key].kit and key != "primitive"]


@pytest.mark.parametrize("key", SWEEP)
def test_every_item_with_every_motion_is_grounded_and_still_unless_capable(key):
    for motion in MOTIONS:
        for raw in ({"setting": "room", "seconds": 1, "objects": [{"what": canonical(key), "motion": motion}]},
                    {"setting": "room", "seconds": 1, "objects": [
                        {"what": "table"}, {"what": canonical(key), "motion": motion, "where": "on", "of": "table"}]}):
            plan = _plan(raw)
            assert broken(plan) == [], (key, motion, raw)
            mine = [o for o in _step(plan, "objects")["objects"] if o["key"] == key]
            for item in mine:
                kind = (item.get("motion") or {}).get("kind", "")
                if kind and kind != "idle":
                    assert can_do(key, kind), (key, motion, kind)
                if not kind or kind == "idle" or kind in ("rotate", "sway"):   # still: it stays where it stands
                    first = compose_motion.track(item["motion"], 24, 24.0).positions if item.get("motion") else []
                    assert all(math.dist(p, first[0]) < 1e-6 for p in first)


# ---- the fuzz

NAMES = [canonical(key) for key in ITEMS if key != "primitive"] + ["zorblax", "glowing thing", "a strange shape"]


def _random_spec(rng: random.Random) -> dict:
    count = rng.randint(1, 5)
    names = []
    objects = []
    for _ in range(count):
        roll = rng.random()
        if roll < 0.15:
            holder = rng.choice(["fishbowl", "aquarium", "vase", "glass", "bowl", "jar", "table", "box"])
            held = rng.choice(NAMES)
            name = f"{canonical(holder)} {rng.choice(['containing', 'with', 'con dentro', 'holding'])} " \
                   f"{rng.choice(['one', 'two', 'a', 'un'])} {held}" + (" inside" if rng.random() < 0.3 else "")
        else:
            name = rng.choice(NAMES)
        names.append(name)
    for name in names:
        entry = {"what": name[:60], "count": rng.choice([1, 1, 1, 2, 3]), "motion": rng.choice(MOTIONS)}
        if rng.random() < 0.6:
            entry["where"] = rng.choice(RELATIONS)
            entry["of"] = rng.choice(names + [rng.choice(NAMES)])[:60]
        objects.append(entry)
    return {"setting": rng.choice(["room", "room", "studio", "meadow", "road", "street", "underwater", "space",
                                   "beach"]), "seconds": 1, "seed": rng.randint(0, 10_000), "objects": objects}


def test_random_specs_keep_every_invariant_after_the_repairs():
    rng = random.Random(20261217)
    refused, cases = 0, 2500
    for case in range(cases):
        raw = _random_spec(rng)
        try:
            plan = _plan(raw)
        except InvalidScene:
            refused += 1                                      # never rendered: the tool answers with the error
            continue
        problems = broken(plan)
        assert problems == [], (case, raw, problems)
    assert refused <= cases // 100


# ---- the qwen3.5:4b spec of 2026-12-17

def test_the_qwen_spec_bowl_rests_on_its_table_and_never_moves():
    plan = _plan(QWEN)
    assert broken(plan) == []
    objects = {o["key"]: o for o in _step(plan, "objects")["objects"]}
    bowl, table, fish = objects["fishbowl"], objects["table_round"], objects["goldfish"]
    assert "motion" not in bowl and bowl["support"] == table["id"] and bowl["relation"] == "on"
    assert bowl["location"][2] == pytest.approx(_top(table), abs=1e-3)
    assert fish["motion"]["kind"] == "swim" and fish["support"] == bowl["id"]


def test_a_floating_container_spec_is_put_down():
    plan = _plan({"setting": "room", "objects": [{"what": "vase", "where": "above", "of": "table", "motion": "fly"},
                                                 {"what": "table"}]})
    assert broken(plan) == []
    objects = {o["key"]: o for o in _step(plan, "objects")["objects"]}
    assert objects["vase"]["relation"] == "on" and "motion" not in objects["vase"]


# ---- speed

def test_the_validator_is_fast():
    import engine.formats.scene3d.compose as compose

    spent = []
    real = compose.validate

    def timed(*args):
        start = time.perf_counter()
        try:
            return real(*args)
        finally:
            spent.append(time.perf_counter() - start)

    compose.validate = timed
    try:
        raw = {"setting": "room", "objects": [
            {"what": "cane", "motion": "walk"}, {"what": "divano"}, {"what": "tavolo"},
            {"what": "sedie", "count": 4, "where": "next_to", "of": "tavolo"},
            {"what": "libri", "count": 6, "where": "on", "of": "tavolo"}, {"what": "pesce rosso", "motion": "swim"},
            {"what": "gatto", "where": "on", "of": "divano", "motion": "walk"}, {"what": "pianta", "count": 3}]}
        for _ in range(10):
            _plan(raw)
    finally:
        compose.validate = real
    assert sorted(spent)[len(spent) // 2] < 0.05
