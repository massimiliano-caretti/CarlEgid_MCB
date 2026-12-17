"""
The spec of a 3D scene (engine/formats/scene3d/spec.py) and its plan (plan.py): defaults, strict choices, clamped
numbers with a note, the length limit refused (never clamped), identity keys refused anywhere, a stable seed; the plan
is deterministic byte for byte, its hash covers what changes the frames and nothing else, kits that are not installed
are left out with a note, and the Blender side's pure helpers (frame runs to render, kit discovery) behave.
"""

from __future__ import annotations

import importlib.util

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.spec import (MAX_BIRDS, MAX_PEOPLE, RESOLUTIONS, SceneSpec, SpecError, parse_spec,
                                         stable_seed)

OWNER_REQUEST = {"seconds": 8, "environment": {"sea": {"waves": 0.8}, "sky": {"time_of_day": "noon", "clouds": 0.5}},
                 "actors": {"groups": [{"kind": "runner", "count": 12, "pace": "race"},
                                       {"kind": "cyclist", "count": 4}]},
                 "birds": {"count": 8}, "camera": {"shot": "tracking"}}


def test_defaults_are_an_eight_second_standard_beach():
    spec, notes = parse_spec({})
    assert (spec.seconds, spec.fps, spec.quality, spec.size, spec.frames) == (8.0, 24, "standard", (1280, 720), 192)
    assert spec.environment.kind == "beach" and spec.environment.sky.sun and spec.actors.groups == ()
    assert spec.camera.shot == "tracking" and spec.outputs.poster and not spec.outputs.glb and notes == []
    assert RESOLUTIONS == {"preview": (960, 540), "standard": (1280, 720), "high": (1920, 1080)}


def test_the_owners_request_parses_whole():
    spec, notes = parse_spec(OWNER_REQUEST)
    assert [(g.kind, g.count, g.pace) for g in spec.actors.groups] == [("runner", 12, "race"), ("cyclist", 4, "easy")]
    assert spec.environment.sea.waves == 0.8 and spec.environment.sky.time_of_day == "noon"
    assert spec.birds.count == 8 and notes == []


def test_numbers_are_clamped_with_a_note():
    spec, notes = parse_spec({"environment": {"sea": {"waves": 3}, "sky": {"clouds": "-1"}}, "birds": {"count": 500},
                              "actors": {"groups": [{"count": 99}]}, "fps": 27})
    assert spec.environment.sea.waves == 1.0 and spec.environment.sky.clouds == 0.0
    assert spec.birds.count == MAX_BIRDS and spec.actors.groups[0].count == MAX_PEOPLE and spec.fps == 25
    assert len(notes) == 5 and any("waves 3 -> 1" in note for note in notes)


@pytest.mark.parametrize("data, words", [
    ({"seconds": 90}, "too long: 90 s asked, at most 60 s"),
    ({"camera": {"shot": "drone"}}, "not one of wide, tracking, low, orbit, aerial"),
    ({"environment": {"kind": "moon"}}, "environment.kind"),
    ({"actors": {"groups": [{"kind": "horse"}]}}, "runner, walker, cyclist"),
    ({"actors": {"groups": [{"kind": "runner", "name": "a famous runner"}]}}, "synthetic"),
    ({"celebrity": "anyone"}, "synthetic"),
    ({"actors": {"groups": [{}] * 5}}, "at most 4 groups"),
    ({"seconds": "eight"}, "must be a number"),
    ({"outputs": {"glb": "maybe"}}, "true or false"),
    ({"seed": "x"}, "integer"),
    ("not json", "must be an object"),
])
def test_refusals_name_what_to_change(data, words):
    with pytest.raises(SpecError, match=words.replace("(", r"\(")):
        parse_spec(data)


def test_length_limit_comes_from_the_settings_and_json_text_is_accepted():
    with pytest.raises(SpecError, match="at most 20 s"):
        parse_spec({"seconds": 21}, max_seconds=20)
    spec, notes = parse_spec('{"seconds": 3, "camera": {"shot": "Orbit"}, "colour": "red"}', default_quality="high")
    assert spec.seconds == 3 and spec.camera.shot == "orbit" and spec.quality == "high" and spec.size == (1920, 1080)
    assert notes == ["ignored: colour"]


def test_the_seed_is_stable_and_explicit_seeds_win():
    first, _ = parse_spec(OWNER_REQUEST)
    again, _ = parse_spec(dict(OWNER_REQUEST))
    assert first.seed == again.seed == stable_seed(first) and first.seed > 0
    other, _ = parse_spec({**OWNER_REQUEST, "birds": {"count": 9}})
    assert other.seed != first.seed
    assert parse_spec({"seed": 42})[0].seed == 42


def test_the_plan_is_deterministic_and_complete():
    spec, _ = parse_spec(OWNER_REQUEST)
    plan, notes = plans.build_plan(spec)
    assert plans.dumps(plan) == plans.dumps(plans.build_plan(parse_spec(OWNER_REQUEST)[0])[0]) and notes == []
    assert [step["kit"] for step in plan["steps"]] == ["beach", "ocean", "sky", "actors", "gulls", "camera", "look"]
    actors = plan["steps"][3]["params"]
    assert set(actors) == {"groups", "direction", "spread_m"} and actors["direction"] == 1 and actors["spread_m"] > 3
    assert plan["frame_end"] == 192 and plan["resolution"] == [1280, 720] and plan["render"]["engine"] == "eevee"
    camera = plan["steps"][5]["params"]
    assert camera["follow"] == "actors" and camera["speed_mps"] == round((12 * 5.5 + 4 * 6.5) / 16, 3)


def test_nobody_there_means_a_slow_dolly_and_no_follow():
    plan, _ = plans.build_plan(parse_spec({"camera": {"follow": "actors"}})[0])
    camera = next(step for step in plan["steps"] if step["kit"] == "camera")["params"]
    assert camera["follow"] == "none" and camera["speed_mps"] == plans.DOLLY_SPEED
    assert "actors" not in [step["kit"] for step in plan["steps"]] and "gulls" not in str(plan["steps"])


def test_the_hash_covers_the_frames_only():
    spec, _ = parse_spec(OWNER_REQUEST)
    plan, _ = plans.build_plan(spec)
    same, _ = plans.build_plan(spec, threads=8)
    glb, _ = plans.build_plan(parse_spec({**OWNER_REQUEST, "outputs": {"glb": True}})[0])
    cycles, _ = plans.build_plan(spec, engine="cycles", device="CPU")
    rougher, _ = plans.build_plan(parse_spec({**OWNER_REQUEST, "environment": {"sea": {"waves": 0.9}}})[0])
    assert plan["hash"] == same["hash"] == glb["hash"] == plans.plan_hash(plan) and len(plan["hash"]) == 16
    assert len({plan["hash"], cycles["hash"], rougher["hash"]}) == 3


def test_kits_not_installed_are_left_out_with_a_note():
    spec, _ = parse_spec(OWNER_REQUEST)
    plan, notes = plans.build_plan(spec, kits={"beach", "ocean", "sky", "gulls", "camera", "look"})
    assert "actors" not in [step["kit"] for step in plan["steps"]]
    assert notes == ["not installed, left out: actors"]
    assert {"beach", "ocean", "sky", "gulls", "camera", "look"} <= plans.available_kits()


def test_a_new_environment_needs_only_its_spec_class_and_steps(monkeypatch):
    from dataclasses import dataclass, field

    from engine.formats.scene3d import spec as specs

    @dataclass(frozen=True)
    class Studio:
        kind: str = "studio"
        sky: specs.Sky = field(default_factory=specs.Sky)

    monkeypatch.setitem(specs.ENVIRONMENTS, "studio", Studio)
    monkeypatch.setitem(plans.STEPS, "studio", lambda spec: [{"kit": "studio", "params": {}}])
    plan, _ = plans.build_plan(parse_spec({"environment": {"kind": "studio"}})[0])
    assert [step["kit"] for step in plan["steps"]] == ["studio", "camera", "look"]


def test_to_dict_round_trips_the_groups():
    spec, _ = parse_spec(OWNER_REQUEST)
    data = spec.to_dict()
    assert data["actors"]["groups"][0] == {"kind": "runner", "count": 12, "pace": "race", "variety": 0.6}
    assert isinstance(SceneSpec().to_dict()["environment"], dict)


def _blender_main():
    spec = importlib.util.spec_from_file_location("scene3d_blender_main", plans.KITS_DIR.parent / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)                          # stdlib only at import: no Blender needed
    return module


def test_only_the_missing_frames_are_rendered_in_runs():
    from engine.formats.scene3d.blender_side.pacing import next_chunk

    assert next_chunk(list(range(1, 11))) == (list(range(1, 11)), [])
    queue = [3, 4, 6, 7, 8, 9]                                  # 1, 2, 5 and 10 on disk
    assert next_chunk(queue) == ([3, 4], []) and next_chunk(queue[2:]) == ([6, 7, 8, 9], [])
    assert next_chunk([]) == ([], [])
    assert callable(_blender_main().render_frames)               # stdlib only at import


def test_the_camera_frames_the_group_not_its_whole_run():
    from engine.formats.scene3d.blender_side.kits.camera import group_size

    subject = [(-20.0, 4.0, 1.1), (0.0, 4.0, 1.1), (24.0, 4.0, 1.1)]       # 44 m run along the beach
    assert group_size([-26.0, 1.0, 0.0, 30.0, 7.0, 1.9], subject) == 12.0   # 56 m of bounds, 12 m of group
    assert group_size([], subject) == 4.0 and group_size([0, 0, 0, 1, 1, 1], subject) == 2.0
