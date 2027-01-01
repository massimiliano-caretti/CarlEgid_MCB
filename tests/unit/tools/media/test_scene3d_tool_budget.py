"""
create_3d_scene within the time of one call (engine/tools/media/scene3d_budget.py, render_budget.py), Blender replaced
by a fake run. Measured 2026-12-17: qwen3.5:4b set quality high on its own, the 1920x1080 Cycles render ran at 16 s a
frame and was killed at the 600 s ceiling at frame 36 of 192: the person got nothing after ten minutes. Now:
  - the call's time is the agent loop's ceiling less a reserve (the Blender limit when there is no ceiling);
  - quality high only when the request asks for it, else standard with a note;
  - the plan is fitted before Blender starts (EEVEE or shorter when Cycles cannot finish), nothing starts when even
    the shortest video cannot, and Blender's own limit is the time left;
  - a render much slower than estimated stops early and EEVEE makes it instead; out of time with a second of frames
    or more, the frames rendered are delivered as a shorter video.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.formats.scene3d import runner
from engine.tools.media import scene3d_budget
from engine.tools.media.scene3d import Create3DSceneTool
from tests.unit.tools.media.test_scene3d_tool import FakeBlender, _gpu_with, _run, needs_ffmpeg

REQUEST = ("prepara un'animazione 3d con una mela verde che gira dentro un barattolo sopra uno scaffale di una "
           "cucina")
QWEN_HIGH = {"objects": [{"count": 1, "motion": "rotate", "what": "mela verde (green apple)"}], "setting": "room",
             "light": "sunset", "quality": "high", "move": "follow", "shot": "wide"}


Timed = FakeBlender


@pytest.fixture
def timed(services, monkeypatch):
    services.settings.scene3d.enabled = True
    services.settings.scene3d.render = "auto"
    monkeypatch.setattr("engine.formats.mesh3d.programs.find_blender", lambda configured="": "/usr/bin/blender")
    _gpu_with(monkeypatch, 6000)
    return services


def _with(monkeypatch, fake: FakeBlender, seconds: float | None = None) -> FakeBlender:
    monkeypatch.setattr(runner, "run_blender", fake)
    if seconds is not None:
        monkeypatch.setattr(scene3d_budget, "call_seconds", lambda *args: seconds)
    return fake


def test_the_call_has_the_loops_ceiling_less_a_reserve(services):
    settings = services.settings.scene3d
    context = type("C", (), {"services": services})()
    tool = Create3DSceneTool()
    services.settings.agent.tool_call_ceiling_s = 600
    assert scene3d_budget.call_seconds(tool, {}, context, settings) == 600 - scene3d_budget.RESERVE_S
    services.settings.agent.tool_call_ceiling_s = 0                     # no ceiling: Blender's own limit
    assert scene3d_budget.call_seconds(tool, {}, context, settings) == settings.timeout_s


@needs_ffmpeg
def test_a_high_quality_nobody_asked_is_made_standard_with_the_jar_and_the_shelf(timed, monkeypatch):
    fake = _with(monkeypatch, Timed())
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and fake.calls == [{"engine": "cycles", "gpu": True, "frames": 192}]
    assert result.structured["resolution"] == "1280x720"
    assert "high quality was not asked in the request: made at standard quality" in result.output
    assert "added from your request: jar, shelf" in result.output
    assert "jar on the shelf" in result.output
    assert not any(word in result.output for word in ("fewer samples", "lower resolution", "shorter"))
    assert fake.limits[0] <= 600 - scene3d_budget.RESERVE_S              # Blender's limit is the time left


@needs_ffmpeg
def test_high_quality_asked_is_kept(timed, monkeypatch):
    fake = _with(monkeypatch, Timed())
    result, _ = _run(timed, dict(QWEN_HIGH, seconds=1), REQUEST + " in alta qualità")
    assert result.ok and result.structured["resolution"] == "1920x1080" and fake.calls[0]["engine"] == "cycles"
    assert "high quality was not asked" not in result.output


def _loaded(load, resolution: str = "standard", quality: str = "standard", seconds: float = 8):
    """A machine whose frames take `load(frame)` times the cost model's seconds for the plan in force."""
    from engine.formats.scene3d.render_budget import Setup, default_samples, frame_seconds

    def frame_s(frame: int, control: dict) -> float:
        engine = control.get("engine") or "eevee"
        device = "CPU" if engine == "cycles" and control.get("device") == "CPU" else "GPU"
        setup = Setup(engine, device, quality, resolution,
                      int(control.get("samples") or default_samples(engine, device, quality)), seconds, 24,
                      scale=int(control.get("scale") or 100), step=int(control.get("step") or 1),
                      denoise=str(control.get("denoise") or ""))
        return load(frame) * frame_seconds(setup)

    return frame_s


@needs_ffmpeg
def test_with_little_time_the_plan_is_cheaper_and_shorter_only_last(timed, monkeypatch):
    fake = _with(monkeypatch, Timed(frame_s=_loaded(lambda frame: 1.0)), seconds=120)
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and fake.calls[0]["frames"] == 192 and result.structured["frames"] == 192
    assert "shorter" not in result.output and "Pacing: probe" in result.output
    fake = _with(monkeypatch, Timed(frame_s=_loaded(lambda frame: 1.0)), seconds=45)
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and fake.calls[0]["frames"] < 192
    assert "the video is shorter to finish in the time one call has: 8 s -> " in result.output
    assert result.structured["frames"] == fake.calls[0]["frames"]


def test_nothing_starts_when_even_the_shortest_video_cannot_finish(timed, monkeypatch):
    fake = _with(monkeypatch, Timed(), seconds=8)
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert not result.ok and fake.calls == []
    assert "NOT rendered: even a 2 s video (EEVEE 640x360 8 samples scaled up to 1280x720, on twos) would take " \
        "about" in result.output
    assert "Nothing was started" in result.output


@needs_ffmpeg
def test_cycles_much_slower_than_estimated_gives_way_to_eevee_after_the_probe_in_the_same_run(timed, monkeypatch):
    fake = _with(monkeypatch, Timed(frame_s=lambda frame, control: 16.0 if control["engine"] == "cycles" else 0.6))
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and len(fake.calls) == 1 and fake.calls[0]["engine"] == "cycles"      # no rebuild
    assert fake.controls[0]["engine"] == "eevee" and fake.controls[0]["redo"]               # the probe made again
    assert result.structured["frames"] == 192
    assert "rendered with EEVEE instead of Cycles to finish in time" in result.output
    assert "Pacing: probe 16.00 s a frame (Cycles GPU 1280x720 16 samples); plan EEVEE" in result.output
    data = json.loads((Path(timed.settings.paths.data_dir) / "scene3d_speed.json").read_text())
    assert data["version"] == 2 and data["factors"]["cycles/GPU"] > 2                    # the slow speed is remembered
    assert data["kinds"]["room|cycles/GPU|standard"] > 2 and "room|eevee/GPU|standard" in data["kinds"]


@needs_ffmpeg
def test_a_landscape_on_a_loaded_machine_keeps_its_20_seconds(timed, monkeypatch):
    from tests.unit.formats.scene3d.test_scene3d_nameless import DOG_WALK, NAME_APART

    fake = _with(monkeypatch, Timed(frame_s=_loaded(lambda frame: 13.0, seconds=20)))   # 6.4 s for 0.48 s
    result, _ = _run(timed, NAME_APART, DOG_WALK)
    assert result.ok, result.output
    assert len(fake.calls) == 1 and result.structured["seconds"] == 20 and result.structured["frames"] == 480
    assert "shorter" not in result.output and "Pacing: probe" in result.output
    assert any(word in result.output for word in ("scaled up", "on twos", "fewer samples"))


@needs_ffmpeg
def test_a_probe_faster_than_the_learned_speed_goes_back_to_the_asked_quality(timed, monkeypatch):
    speeds = Path(timed.settings.paths.data_dir) / "scene3d_speed.json"
    speeds.parent.mkdir(parents=True, exist_ok=True)
    speeds.write_text(json.dumps({"version": 2, "factors": {"cycles/GPU": 6.0, "eevee/GPU": 6.0}}))
    fake = _with(monkeypatch, Timed(frame_s=_loaded(lambda frame: 1.0)))
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and fake.controls[0]["scale"] == 100 and fake.controls[0]["samples"] == 16
    assert "Note: rendered at" not in result.output and "Note: fewer samples" not in result.output


@needs_ffmpeg
def test_a_render_that_slows_down_is_made_cheaper_for_its_remaining_frames(timed, monkeypatch):
    fake = _with(monkeypatch, Timed(frame_s=_loaded(lambda frame: 1.0 if frame < 60 else 6.0)))
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and len(fake.calls) == 1 and result.structured["frames"] == 192    # every frame kept
    assert len(fake.controls) >= 2 and fake.controls[1]["seq"] == 2 and not fake.controls[1]["redo"]
    assert "while rendering" in result.output


@needs_ffmpeg
@pytest.mark.parametrize("render,name,load", [("eevee", "EEVEE", 16.0), ("cycles", "Cycles on the CPU", 1.5)])
def test_when_even_the_cheapest_cannot_finish_the_whole_video_is_shorter_with_a_note(timed, monkeypatch, render,
                                                                                     name, load):
    timed.settings.scene3d.render = render
    fake = _with(monkeypatch, Timed(frame_s=_loaded(lambda frame: load, seconds=20)), seconds=120)
    result, _ = _run(timed, {"setting": "room", "seconds": 20, "objects": [{"what": "red ball"}]}, "a red ball")
    assert result.ok, result.output
    assert len(fake.calls) == 2 and fake.calls[1]["frames"] < 480 and fake.calls[1]["engine"] == render
    assert f"{name} was slower than estimated: made again to finish in time" in result.output
    assert "the video is shorter to finish in the time one call has: 20 s -> " in result.output


@needs_ffmpeg
def test_out_of_time_the_frames_rendered_are_a_shorter_video(timed, monkeypatch):
    timed.settings.scene3d.render = "cycles"                             # the CPU: no faster engine to fall back to
    fake = _with(monkeypatch, Timed(frame_s=1.0, timeout_after=30), seconds=3000)
    result, _ = _run(timed, {"setting": "room", "seconds": 4, "objects": [{"what": "red ball"}]}, "a red ball")
    assert result.ok and len(fake.calls) == 1
    assert result.structured["frames"] == 30 and result.structured["seconds"] == 1.25
    assert "the render ran out of time" in result.output and "first 1.25 s of 4" in result.output
    few = _with(monkeypatch, Timed(frame_s=1.0, timeout_after=5), seconds=3000)
    result, _ = _run(timed, {"setting": "room", "seconds": 3, "objects": [{"what": "blue ball"}]}, "a blue ball")
    assert not result.ok and len(few.calls) == 1 and "NOT rendered" in result.output     # under a second: no video


def test_the_speed_file_is_read_back(tmp_path):
    path = tmp_path / "scene3d_speed.json"
    assert scene3d_budget.load_factors(path) == {}
    budget = scene3d_budget.Budget(0.0, {}, path)
    from engine.formats.scene3d.render_budget import Setup

    budget.learn(Setup("eevee", "GPU", "standard", "standard", 16, 8, 24), [9.0, 1.0, 1.0, 1.0])
    assert scene3d_budget.load_factors(path) == {"eevee/GPU": pytest.approx(1 / 0.48, rel=0.01)}
    path.write_text("not json", encoding="utf-8")
    assert scene3d_budget.load_factors(path) == {}


@needs_ffmpeg
@pytest.mark.parametrize("case", ["names_in_of", "name_apart"])
def test_specs_with_unnamed_objects_are_rendered_not_refused(timed, monkeypatch, case):
    from tests.unit.formats.scene3d.test_scene3d_nameless import DOG_WALK, NAME_APART, NAMES_IN_OF

    fake = _with(monkeypatch, Timed())
    result, _ = _run(timed, NAMES_IN_OF if case == "names_in_of" else NAME_APART, DOG_WALK)
    assert result.ok, result.output
    assert fake.calls[0]["frames"] == 480 and result.structured["seconds"] == 20       # the 20 s asked
    assert "say what the object is" not in result.output
