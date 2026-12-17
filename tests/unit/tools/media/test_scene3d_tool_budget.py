"""
create_3d_scene within the time of one call (engine/tools/media/scene3d_budget.py, render_budget.py), Blender replaced
by a fake run. Live 2026-12-17: qwen3.5:4b set quality high on its own, the 1920x1080 Cycles render ran at 16 s a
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

REQUEST = ("creami un animazione 3d di un pesce rosso che sta dentro un acquario a forma sferica su un tavolo in una "
           "sala")
QWEN_HIGH = {"objects": [{"count": 1, "motion": "swim", "what": "pesce rosso (red goldfish)"}], "setting": "room",
             "light": "sunset", "quality": "high", "move": "follow", "shot": "wide"}


class Timed(FakeBlender):
    """The fake Blender that also keeps the time limit it was given, and may play a scripted slow or timed-out run."""

    def __init__(self, first: str = "", frame_s: float = 16.0, frames: int = 4):
        super().__init__()
        self.first, self.frame_s, self.frames, self.limits = first, frame_s, frames, []

    async def __call__(self, context, blender, plan_path, job_dir, *, timeout_s, gpu, cache_dir, assets_dir="",
                       on_event=None, pace_check=None):
        from PIL import Image

        self.limits.append(timeout_s)
        if not self.first or self.calls:
            return await super().__call__(context, blender, plan_path, job_dir, timeout_s=timeout_s, gpu=gpu,
                                          cache_dir=cache_dir, assets_dir=assets_dir, on_event=on_event)
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
        self.calls.append({"engine": plan["render"]["engine"], "gpu": gpu, "frames": plan["frame_end"]})
        (Path(job_dir) / "frames").mkdir(exist_ok=True)
        events, seconds = [{"event": "start"}, {"event": "built", "seconds": 0.2}], []
        for frame in range(1, self.frames + 1):
            Image.new("RGB", (32, 18), (200, 180, 140)).save(Path(job_dir) / "frames" / f"frame_{frame:04d}.png")
            events.append({"event": "frame", "frame": frame, "done": frame, "of": plan["frame_end"],
                           "seconds": self.frame_s})
            seconds.append(self.frame_s)
            reason = pace_check(seconds, plan["frame_end"] - frame) if self.first == "slow" else ""
            if reason:
                stop = {"event": "error", "kind": "too_slow", "message": f"stopped early, it would not finish in "
                        f"time: {reason}"}                    # as runner.run_command says it
                return runner.BlenderRun(3, events + [stop])
        return runner.BlenderRun(-1, events, "Timed out", 30.0, timed_out=True)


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
def test_the_live_qwen_call_is_made_at_standard_quality_with_the_bowl_and_the_table(timed, monkeypatch):
    fake = _with(monkeypatch, Timed())
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and fake.calls == [{"engine": "cycles", "gpu": True, "frames": 192}]
    assert result.structured["resolution"] == "1280x720"
    assert "high quality was not asked in the request: made at standard quality" in result.output
    assert "added from your request: fishbowl, table" in result.output
    assert "fishbowl on the table" in result.output
    assert not any(word in result.output for word in ("fewer samples", "lower resolution", "shorter"))
    assert fake.limits[0] <= 600 - scene3d_budget.RESERVE_S              # Blender's limit is the time left


@needs_ffmpeg
def test_high_quality_asked_is_kept(timed, monkeypatch):
    fake = _with(monkeypatch, Timed())
    result, _ = _run(timed, dict(QWEN_HIGH, seconds=1), REQUEST + " in alta qualità")
    assert result.ok and result.structured["resolution"] == "1920x1080" and fake.calls[0]["engine"] == "cycles"
    assert "high quality was not asked" not in result.output


@needs_ffmpeg
def test_with_little_time_eevee_draws_it_and_with_less_it_is_shorter(timed, monkeypatch):
    fake = _with(monkeypatch, Timed(), seconds=120)
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and fake.calls[0]["engine"] == "eevee" and fake.calls[0]["frames"] == 192
    assert "rendered with EEVEE instead of Cycles to finish in time" in result.output
    assert "glass and water: rendered with Cycles" not in result.output
    fake = _with(monkeypatch, Timed(), seconds=60)
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and fake.calls[0]["engine"] == "eevee" and fake.calls[0]["frames"] < 192
    assert "the video is shorter to finish in the time one call has: 8 s -> " in result.output
    assert result.structured["frames"] == fake.calls[0]["frames"]


def test_nothing_starts_when_even_the_shortest_video_cannot_finish(timed, monkeypatch):
    fake = _with(monkeypatch, Timed(), seconds=8)
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert not result.ok and fake.calls == []
    assert "NOT rendered: even a 2 s video (EEVEE, 960x540) would take about" in result.output
    assert "Nothing was started" in result.output


@needs_ffmpeg
def test_a_render_much_slower_than_estimated_stops_early_and_eevee_makes_it(timed, monkeypatch):
    fake = _with(monkeypatch, Timed(first="slow", frame_s=16.0, frames=10))
    result, _ = _run(timed, QWEN_HIGH, REQUEST)
    assert result.ok and [call["engine"] for call in fake.calls] == ["cycles", "eevee"]
    assert "Cycles on the GPU failed (stopped early, it would not finish in time: rendering at 16.0 s a frame" \
        in result.output and "rendered with EEVEE on the GPU" in result.output
    factors = json.loads((Path(timed.settings.paths.data_dir) / "scene3d_speed.json").read_text())["factors"]
    assert factors["cycles/GPU"] > 2                                     # the slow speed is remembered


@needs_ffmpeg
def test_out_of_time_the_frames_rendered_are_a_shorter_video(timed, monkeypatch):
    timed.settings.scene3d.render = "cycles"                             # the CPU: no faster engine to fall back to
    fake = _with(monkeypatch, Timed(first="timeout", frame_s=1.0, frames=30), seconds=3000)
    result, _ = _run(timed, {"setting": "room", "seconds": 4, "objects": [{"what": "red ball"}]}, "a red ball")
    assert result.ok and len(fake.calls) == 1
    assert result.structured["frames"] == 30 and result.structured["seconds"] == 1.25
    assert "the render ran out of time" in result.output and "first 1.25 s of 4" in result.output
    few = _with(monkeypatch, Timed(first="timeout", frame_s=1.0, frames=5), seconds=3000)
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
@pytest.mark.parametrize("live", ["first", "second"])
def test_the_live_horse_specs_are_rendered_not_refused(timed, monkeypatch, live):
    from tests.unit.formats.scene3d.test_scene3d_nameless import HORSE, LIVE_FIRST, LIVE_SECOND

    fake = _with(monkeypatch, Timed())
    result, _ = _run(timed, LIVE_FIRST if live == "first" else LIVE_SECOND, HORSE)
    assert result.ok, result.output
    assert fake.calls[0]["frames"] == 480 and result.structured["seconds"] == 20       # the 20 s asked
    assert "say what the object is" not in result.output
