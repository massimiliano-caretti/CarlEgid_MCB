"""
The pure-Python planning of the actors kit (actors.py, motion_crowd.py, people_catalog.py, people_mesh.py):
  - params are made safe (unknown kinds, counts, totals, pace, direction, spread) and the helpers never define KIT
    (the kit discovery finds only "actors");
  - the track: an existing one is used, else it is laid a few metres on the land side (+Y) of the shoreline and
    registered in ctx.paths["track"];
  - the crowd moves at the pace's speed in the asked direction, nobody ever overlaps anybody (footprints, every
    frame, also on a curved shore with 60 people), cyclists ride on the water side and walkers on the land side;
  - the same seed gives the same scene, another seed another one; bodies, colours, speeds and gait phases vary,
    bib numbers never repeat;
  - garment parts split into top and bottom; the bib goes on the chest's front.
"""

from __future__ import annotations

import math
import random

import pytest

from engine.formats.scene3d.blender_side import kit_api
from engine.formats.scene3d.blender_side.kits import actors
from engine.formats.scene3d.blender_side.kits.motion_crowd import (GroupPlan, Path, conflicts, min_clearance,
                                                                   plan_crowd)
from engine.formats.scene3d.blender_side.kits.motion_gait import pace
from engine.formats.scene3d.blender_side.kits.people_catalog import (OUTFITS, TEMPLATE_CAP, body_specs, person_specs,
                                                                     to_linear)
from engine.formats.scene3d.blender_side.kits.people_mesh import chest_front, loose_parts, top_bottom_slots


def _ctx(**paths) -> kit_api.SceneContext:
    return kit_api.SceneContext(seed=7, fps=24, frame_start=1, frame_end=96, resolution=(160, 90),
                                quality="preview", job_dir="", paths=dict(paths))


def test_only_the_kit_is_discovered():
    found = kit_api.discover()                     # the helpers (people*, motion*, bicycle*) are not kits
    assert found["actors"] is actors and not any(name.startswith(("people", "motion", "bicycle")) for name in found)
    assert actors.KIT == "actors" and actors.ORDER == 40


def test_params_are_made_safe():
    spec, notes = actors.normalise({"groups": [{"kind": "swimmer", "count": 99, "pace": "sprint", "variety": 3},
                                               {"kind": "runner", "count": 30}, {"kind": "walker", "count": 30}],
                                    "direction": -5, "spread_m": 1000})
    assert [(g["kind"], g["count"]) for g in spec["groups"]] == [("runner", 30), ("runner", 30)]
    assert any("cut" in n for n in notes)                               # the walkers did not fit in MAX_PEOPLE
    assert spec["groups"][0]["pace"] == "easy" and spec["groups"][0]["variety"] == 1.0
    assert spec["direction"] == -1 and spec["spread_m"] == 80.0
    assert any("swimmer" in n for n in notes)
    default, _ = actors.normalise({})
    assert default["groups"][0]["kind"] == "runner" and default["direction"] == 1


def test_track_is_laid_on_the_land_side_of_the_shoreline():
    shore = [(-50.0, -2.0, 0.0), (0.0, 0.0, 0.0), (50.0, -2.0, 0.0)]
    ctx = _ctx(shoreline=shore)
    track, notes = actors.track_path(ctx)
    assert ctx.paths["track"] is track and "inland" in notes[0]
    middle = Path(track).at(Path(track).length / 2.0)
    assert middle[1] == pytest.approx(actors.TRACK_FROM_SHORE, abs=0.3)
    ctx = _ctx(shoreline=[(50.0, 0.0, 0.0), (-50.0, 0.0, 0.0)])         # drawn the other way: still inland (+Y)
    track, _ = actors.track_path(ctx)
    assert min(p[1] for p in track) > 3.0
    own = [(0.0, 9.0, 0.0), (10.0, 9.0, 0.0)]
    assert actors.track_path(_ctx(track=own, shoreline=shore)) == (own, [])


def _crowd(groups, seed=3, direction=1, frames=96, path=None, spread=12.0):
    path = Path(path or [(-60.0, 0.0, 0.0), (60.0, 0.0, 0.0)])
    plans = []
    rng = random.Random(seed)
    for kind, count, pace_name in groups:
        speed = pace(kind, pace_name)[0]
        plans.append(GroupPlan(kind, count, [speed * rng.uniform(0.96, 1.04) for _ in range(count)]))
    return plan_crowd(path, plans, frames, 24.0, direction, spread, random.Random(seed), actors.land_side(path))


@pytest.mark.parametrize("kind, pace_name, low, high", [("runner", "race", 5.0, 5.5), ("runner", "easy", 2.8, 3.2),
                                                        ("walker", "easy", 1.3, 1.5), ("cyclist", "race", 8.5, 9.4)])
def test_speeds_follow_the_pace(kind, pace_name, low, high):
    tracks = _crowd([(kind, 6, pace_name)])
    for track in tracks:
        mean = track.distance[-1] / ((len(track.distance) - 1) / 24.0)
        assert low * 0.95 <= mean <= high * 1.05


@pytest.mark.parametrize("direction", [1, -1])
def test_direction_and_heading(direction):
    tracks = _crowd([("runner", 3, "race")], direction=direction)
    for track in tracks:
        moved = track.positions[-1][0] - track.positions[0][0]
        assert moved * direction > 20.0
        heading = track.yaws[10] - math.pi / 2.0                      # the body faces -Y at yaw 0
        assert math.cos(heading) * direction > 0.99


def test_nobody_overlaps_in_a_big_mixed_crowd_on_a_curved_shore():
    curve = [(x, 6.0 * math.sin(x / 25.0), 0.0) for x in range(-80, 81, 4)]
    tracks = _crowd([("runner", 30, "race"), ("cyclist", 12, "race"), ("walker", 18, "easy")], path=curve,
                    spread=20.0, frames=120)
    assert conflicts(tracks) == 0
    assert min_clearance(tracks) > 0.6


def test_bands_cyclists_by_the_water_walkers_inland():
    tracks = _crowd([("walker", 4, "easy"), ("runner", 6, "easy"), ("cyclist", 3, "easy")])
    side = {kind: sum(t.lane for t in tracks if t.kind == kind) / sum(t.kind == kind for t in tracks)
            for kind in ("walker", "runner", "cyclist")}
    assert side["cyclist"] < side["runner"] < side["walker"]             # sea at -Y, land at +Y


def test_same_seed_same_scene_other_seed_other_scene():
    a = _crowd([("runner", 8, "race")], seed=5)
    b = _crowd([("runner", 8, "race")], seed=5)
    c = _crowd([("runner", 8, "race")], seed=6)
    assert [t.positions for t in a] == [t.positions for t in b]
    assert [t.positions for t in a] != [t.positions for t in c]


def test_bodies_and_people_vary_and_are_seeded():
    bodies = body_specs(random.Random(1), "runner", 20, 0.8, "standard")
    assert len(bodies) == TEMPLATE_CAP["standard"]
    assert len({b.gender for b in bodies}) == 2 and len({b.macro["height"] for b in bodies}) == len(bodies)
    assert body_specs(random.Random(1), "runner", 20, 0.8, "standard") == bodies
    people = person_specs(random.Random(2), "runner", 20, 0.8, "race", len(bodies))
    assert len({p.bib for p in people}) == 20 and all(p.bib for p in people)
    assert len({p.top for p in people}) == 20 and len({round(p.phase, 2) for p in people}) >= 15
    assert all(0.95 <= p.speed_factor <= 1.05 and 0.94 <= p.scale <= 1.06 for p in people)
    assert {p.template for p in people} == set(range(len(bodies)))
    walkers = person_specs(random.Random(2), "walker", 5, 0.5, "easy", 2)
    assert not any(p.bib for p in walkers)


def test_runner_outfits_and_colours():
    for kind in ("runner", "cyclist"):
        for gender in ("male", "female"):
            garments, shoes = OUTFITS[(kind, gender)]
            assert garments and shoes
    assert to_linear((1.0, 0.5, 0.0)) == pytest.approx([1.0, 0.2140, 0.0], abs=1e-3)


def test_garment_parts_and_bib_place():
    # a "top" quad at z 1.3 and a "bottom" quad at z 0.6, as two loose parts
    vertices = [(-0.05, -0.12, 1.3), (0.05, -0.12, 1.3), (0.05, -0.12, 1.4), (-0.05, -0.12, 1.4),
                (-0.05, -0.08, 0.6), (0.05, -0.08, 0.6), (0.05, -0.08, 0.7), (-0.05, -0.08, 0.7)]
    polygons = [[0, 1, 2, 3], [4, 5, 6, 7]]
    assert loose_parts(polygons, 8) == [0, 1]
    slots = top_bottom_slots(polygons, vertices, waist_z=1.0)
    assert slots == [0, 1]
    assert chest_front(vertices, slots, polygons, 1.25, 1.45) == (0.0, -0.12, 1.35)
    assert chest_front(vertices, slots, polygons, 0.5, 0.8) is None     # bottom vertices never carry the bib
