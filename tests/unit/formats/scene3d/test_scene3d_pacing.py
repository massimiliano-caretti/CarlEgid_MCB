"""
The render's pace measured and followed (engine/formats/scene3d/pacing.py, blender_side/pacing.py), with fake
timings. Live 2026-12-17, the horse request on a loaded machine: EEVEE estimated at 0.5 s a frame rendered at 6.4 s,
and four calls ended with "No video was saved". Now:
  - the probe's pace chooses the plan: the asked one when it fits (back up from a pessimistic estimate), else the
    ladder (samples, a smaller render scaled up, the faster denoiser, EEVEE, on twos), keeping the asked length;
    a smaller render or another engine makes the probe frames again, fewer samples keep them; only when even the
    cheapest cannot finish, a reason to stop (the caller makes it shorter, said so);
  - while rendering, a slower pace makes the rest cheaper (never another engine, never a redo), and the render is
    never stopped for time: the frames made are kept;
  - the measured speed per engine (a run may change engine), learned per kind of scene too;
  - Blender's side: the chunks (on twos every second frame), the plan read back only when newer.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from engine.formats.scene3d import pacing
from engine.formats.scene3d.blender_side import pacing as blender_pacing
from engine.formats.scene3d.render_budget import Setup, frame_seconds
from engine.tools.media.scene3d_budget import Budget, load_factors, load_speeds, scene_kind

EEVEE_20 = Setup("eevee", "GPU", "standard", "standard", 16, 20, 24)               # the horse: 480 frames
CYCLES_8 = Setup("cycles", "GPU", "standard", "standard", 16, 8, 24, transmissive=True)
LEFT = 520.0                                                                        # after build and encoding


def test_a_fast_probe_keeps_the_asked_plan():
    decision = pacing.after_probe(EEVEE_20, EEVEE_20, 0.5, 3, LEFT)
    assert decision.fits and decision.setup == EEVEE_20 and not decision.redo


def test_the_live_horse_probe_keeps_the_20_seconds_on_a_cheaper_plan():
    decision = pacing.after_probe(EEVEE_20, EEVEE_20, 6.4, 3, LEFT)             # 13 times the estimate
    chosen = decision.setup
    assert decision.fits and chosen.seconds == 20 and chosen.frames == 480
    assert chosen.engine == "eevee" and chosen.samples == 8 and chosen.scale == 50 and chosen.step == 2
    assert decision.redo                                                         # another size: the probe again
    assert decision.needed_s * pacing.SAFETY <= LEFT


def test_fewer_samples_keep_the_probe_frames_and_the_order_is_the_ladders():
    slightly = pacing.after_probe(EEVEE_20, EEVEE_20, 1.3, 3, LEFT)
    assert slightly.fits and slightly.setup.samples == 8 and slightly.setup.scale == 100 and not slightly.redo
    cycles = pacing.after_probe(CYCLES_8, CYCLES_8, 4.0, 3, 400)
    assert cycles.fits and cycles.setup.engine == "cycles"                      # Cycles' own steps before EEVEE
    eevee = pacing.after_probe(CYCLES_8, CYCLES_8, 16.0, 3, 400)
    assert eevee.fits and eevee.setup.engine == "eevee" and eevee.redo
    assert pacing.after_probe(CYCLES_8, CYCLES_8, 16.0, 3, 400, can_eevee=False).setup.engine == "cycles"


def test_a_probe_faster_than_the_estimate_goes_back_up():
    degraded = dataclasses.replace(EEVEE_20, samples=8, scale=50, step=2)
    decision = pacing.after_probe(EEVEE_20, degraded, 0.03, 3, LEFT)           # 0.085 s by the model: faster
    assert decision.fits and decision.setup == EEVEE_20 and decision.redo


def test_impossible_after_the_probe_says_so():
    decision = pacing.after_probe(EEVEE_20, EEVEE_20, 60.0, 3, LEFT)
    assert not decision.fits and decision.setup.step == 2 and decision.needed_s * pacing.SAFETY > LEFT


def test_while_rendering_on_pace_nothing_changes_and_a_slower_pace_is_made_cheaper():
    assert pacing.while_rendering(EEVEE_20, 0.5, 400, 300) is None
    slower = pacing.while_rendering(EEVEE_20, 1.0, 400, 300)
    assert slower.fits and slower.setup.engine == "eevee" and not slower.redo
    assert slower.setup.samples == 8                                            # samples first
    cycles = pacing.while_rendering(CYCLES_8, 3.0, 150, 300)
    assert cycles.setup.engine == "cycles" and (cycles.setup.denoise == "fast" or cycles.setup.samples < 16)
    hopeless = pacing.while_rendering(EEVEE_20, 30.0, 400, 100)
    assert not hopeless.fits and hopeless.setup.step == 2 and hopeless.setup.scale == 50


def _probe(pacer: pacing.Pacer, seconds: list[float]) -> str:
    reasons = []
    for index, value in enumerate(seconds, 1):
        reasons.append(pacer({"event": "frame", "frame": index, "done": index, "of": pacer.top.frames,
                              "ctl": pacer.seq, "first": index == 1, "seconds": value}))
    reasons.append(pacer({"event": "probe", "frames": len(seconds), "done": len(seconds)}))
    return "".join(reasons)


def test_the_pacer_writes_the_plan_after_the_probe_and_while_rendering(tmp_path):
    clock = [LEFT]
    pacer = pacing.Pacer(tmp_path, EEVEE_20, EEVEE_20, lambda: clock[0])
    assert pacer.plan_fields() == {"probe": 3, "wait_s": pacing.WAIT_S, "chunk_s": pacing.CHUNK_S}
    assert _probe(pacer, [15.0, 0.5, 0.5]) == ""
    control = json.loads((tmp_path / "control.json").read_text())
    assert control == {"seq": 1, "engine": "eevee", "samples": 16, "scale": 100, "step": 1, "denoise": "",
                       "redo": False}
    for frame in range(4, 30):                                     # the machine gets loaded: 3 s a frame
        assert pacer({"event": "frame", "frame": frame, "done": frame, "of": 480, "ctl": pacer.seq,
                      "seconds": 0.5 if frame < 10 else 3.0}) == ""
    newer = json.loads((tmp_path / "control.json").read_text())
    assert newer["seq"] >= 2 and not newer["redo"] and pacer.replans >= 1
    assert "made cheaper" in pacer.line() and pacer.line().startswith("Pacing: probe 0.50 s a frame")
    clock[0] = 1.0                                                  # no time at all: never stopped, said why
    assert pacer({"event": "frame", "frame": 31, "done": 31, "of": 480, "ctl": pacer.seq, "seconds": 3.0}) == ""
    for frame in range(32, 40):
        pacer({"event": "frame", "frame": frame, "done": frame, "of": 480, "ctl": pacer.seq, "seconds": 3.0})
    assert pacer.late.startswith("rendering at")


def test_the_pacer_stops_after_the_probe_only_when_even_the_cheapest_cannot_finish(tmp_path):
    pacer = pacing.Pacer(tmp_path, EEVEE_20, EEVEE_20, lambda: LEFT)
    reason = _probe(pacer, [20.0, 60.0, 60.0])
    assert reason.startswith("measured 60.0 s a frame on the first frames: even the cheapest plan")


def test_the_measured_speed_is_per_engine(tmp_path):
    pacer = pacing.Pacer(tmp_path, CYCLES_8, CYCLES_8, lambda: 400.0)
    _probe(pacer, [3.0, 16.0, 16.0])
    assert pacer.chosen.engine == "eevee"
    for frame in range(1, 8):
        pacer({"event": "frame", "frame": frame, "done": frame, "of": 192, "ctl": pacer.seq, "first": frame == 1,
               "seconds": 0.4})
    factors = pacer.factors()
    assert factors["cycles/GPU"] == pytest.approx(16.0 / frame_seconds(CYCLES_8), rel=0.01)
    assert factors["eevee/GPU"] == pytest.approx(0.4 / frame_seconds(pacer.chosen), rel=0.01)


def test_learned_speeds_per_kind_of_scene(tmp_path):
    path = tmp_path / "scene3d_speed.json"
    path.write_text(json.dumps({"version": 1, "factors": {"eevee/GPU": 1.5}}))      # an older file
    factors, kinds, fixed, build = load_speeds(path)
    assert (kinds, fixed, build) == ({}, {}, {})
    budget = Budget(0.0, factors, path, kinds, kind="forest+lake+mountains")
    assert budget.factors_for("standard")["eevee/GPU"] == 1.5
    budget.learn(EEVEE_20, [], {"eevee/GPU": 13.0})
    data = json.loads(path.read_text())
    assert data["version"] == 2 and data["kinds"] == {"forest+lake+mountains|eevee/GPU|standard": 13.0}
    assert data["factors"]["eevee/GPU"] == pytest.approx(7.25)                      # half old, half new
    assert load_factors(path) == data["factors"]                                     # the previous reader
    room = Budget(0.0, load_speeds(path)[0], path, load_speeds(path)[1], kind="room")
    assert room.factors_for("standard")["eevee/GPU"] == pytest.approx(7.25)        # no room learned: the engine's
    forest = Budget(0.0, load_speeds(path)[0], path, load_speeds(path)[1], kind="forest+lake+mountains")
    assert forest.factors_for("standard")["eevee/GPU"] == 13.0
    assert forest.factors_for("high")["eevee/GPU"] == pytest.approx(7.25)


def test_a_kinds_build_is_learned_and_a_landscape_starts_from_its_own(tmp_path):
    """The landscape build took 25-30 s (the forest's trees) where the model said 8: the estimate before building
    starts from a landscape's own default, then from the build measured for that kind of scene."""
    from engine.formats.scene3d.render_budget import BUILD_S, estimate
    from engine.formats.scene3d.spec import parse_spec
    from engine.tools.media.scene3d_budget import BLENDER_START_S, setup_of

    forest, _ = parse_spec({"seconds": 20, "environment": {"kind": "forest", "features": ["lake", "mountains"]}})
    room, _ = parse_spec({"seconds": 20, "environment": {"kind": "room"}})
    plan = {"render": {"engine": "eevee", "device": "GPU"}, "steps": []}
    assert estimate(setup_of(forest, plan)).build_s > 25.0
    assert estimate(setup_of(room, plan)).build_s == BUILD_S
    path = tmp_path / "scene3d_speed.json"
    budget = Budget(1e12, path=path, kind="forest+lake+mountains")
    budget.learn_build(40.0)
    budget.learn_build(30.0)
    assert load_speeds(path)[3] == {"forest+lake+mountains": pytest.approx(35.0 + BLENDER_START_S)}
    planned = lambda spec, engine, device: (plan, [])        # noqa: E731
    fitted = Budget(1e12, path=path, kind="forest+lake+mountains", build=load_speeds(path)[3]).fitted(
        forest, plan, planned)
    assert fitted.fit.estimate.build_s == pytest.approx(35.0 + BLENDER_START_S)
    other = Budget(1e12, path=path, kind="room", build=load_speeds(path)[3]).fitted(room, plan, planned)
    assert other.fit.estimate.build_s == BUILD_S                                     # another kind: the model's


def test_the_kind_of_a_scene():
    from engine.formats.scene3d.spec import parse_spec

    spec, _ = parse_spec({"environment": {"kind": "forest", "features": ["lake", "mountains"]}})
    assert scene_kind(spec) == "forest+lake+mountains"
    beach, _ = parse_spec({"actors": {"groups": [{"kind": "runner", "count": 3}]}})
    assert scene_kind(beach) == "beach+people"


def test_blenders_chunks_on_twos_and_the_plan_read_when_newer(tmp_path):
    assert blender_pacing.next_chunk(list(range(4, 20)), 2, 4) == ([4, 6, 8, 10], [5, 7, 9, 11])
    assert blender_pacing.next_chunk([4, 5, 9, 10], 1, 10) == ([4, 5], [])
    assert blender_pacing.next_chunk(list(range(1, 100)), 1, 5)[0] == [1, 2, 3, 4, 5]
    for pace in (0.01, 0.48, 1.7, 6.4, 40.0):
        assert blender_pacing.chunk_size(pace, pacing.CHUNK_S) == pacing.chunk_frames(pace)
    assert blender_pacing.read_control(str(tmp_path), 0) is None
    (tmp_path / "control.json").write_text("not json")
    assert blender_pacing.read_control(str(tmp_path), 0) is None
    (tmp_path / "control.json").write_text(json.dumps({"seq": 2, "samples": 8}))
    assert blender_pacing.read_control(str(tmp_path), 1)["samples"] == 8
    assert blender_pacing.read_control(str(tmp_path), 2) is None
    assert blender_pacing.wait_control(str(tmp_path), 2, 0.1) is None


def test_frames_on_twos_are_filled_and_a_smaller_render_scaled_up_on_encode(tmp_path):
    from pathlib import Path

    from engine.formats.scene3d import render

    for frame in (1, 2, 3, 5, 7):
        render.frame_path(tmp_path, frame).write_bytes(b"png%d" % frame)
    assert render.fill_gaps(tmp_path, 1, 8) == 3
    assert render.frame_path(tmp_path, 4).read_bytes() == b"png3"
    assert render.frame_path(tmp_path, 8).read_bytes() == b"png7"
    command = " ".join(render.encode_command(Path("/j"), 24, "standard", Path("/o.mp4"), size=(1280, 720)))
    assert "scale=1280:720:flags=lanczos" in command


def test_the_scenes_own_cost_is_kept_and_then_twos_come_before_a_smaller_picture(tmp_path):
    # measured 2026-12-17 on the horse's landscape: EEVEE 1.84 s a frame at 960x540, 1.83 at 640x360
    at_75 = dataclasses.replace(EEVEE_20, samples=8, scale=75)
    at_50 = dataclasses.replace(at_75, scale=50)
    assert pacing.predict(at_50, at_75, 1.84) == pytest.approx(1.84 * 0.085 / 0.191, rel=0.02)    # the model alone
    assert pacing.predict(at_50, at_75, 1.84, fixed_s=1.8) == pytest.approx(1.82, abs=0.01)
    decision = pacing.while_rendering(at_75, 1.84, 400, 450, fixed=1.8)
    assert decision.fits and decision.setup == dataclasses.replace(at_75, step=2)      # twos, not 640x360
    pacer = pacing.Pacer(tmp_path, EEVEE_20, at_75, lambda: 2000.0)
    pacer.settings[1] = at_50
    pacer.timed = [(0, 1.836)] * 5 + [(1, 1.83)] * 5
    assert pacer.measured_fixed() == {"eevee/GPU": pytest.approx(1.825, abs=0.01)}
    pacer.settings[1] = dataclasses.replace(at_75, step=2)                              # twos only: no news
    assert pacer.measured_fixed() == {}


def test_the_scenes_own_cost_is_learned_per_kind(tmp_path):
    path = tmp_path / "scene3d_speed.json"
    budget = Budget(0.0, {}, path, {}, kind="forest+lake+mountains")
    budget.learn(EEVEE_20, [], {"eevee/GPU": 9.6}, {"eevee/GPU": 1.8})
    factors, kinds, fixed, _ = load_speeds(path)
    assert fixed == {"forest+lake+mountains|eevee/GPU|standard": 1.8}
    again = Budget(0.0, factors, path, kinds, kind="forest+lake+mountains", fixed=fixed)
    assert again.fixed_for("standard") == {"eevee/GPU": 1.8} and again.fixed_for("high") == {}
    assert again.pacer(tmp_path, EEVEE_20, EEVEE_20).fixed == {"eevee/GPU": 1.8}
