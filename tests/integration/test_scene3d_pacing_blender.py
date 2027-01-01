"""
The pace with the real Blender (engine/formats/scene3d/pacing.py, blender_side/pacing.py), skipped where Blender,
bubblewrap or ffmpeg is missing. A tiny beach (160x90, Cycles on the CPU: no GPU needed) in the task sandbox:
  - the probe: Blender renders the first frames, says so, waits for the plan and follows it (a smaller render on
    twos: the probe frames made again at the new size), then a newer plan written while it renders (fewer samples)
    is read at the next chunk; the frames on twos are filled and every frame scaled up to the plan's size on
    encode, so the video keeps its length and size;
  - the real Pacer on the same scene: a fast machine keeps the plan, and the probe costs no frame.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import time

import pytest

from engine.formats.scene3d import pacing
from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.render import deliver
from engine.formats.scene3d.runner import run_blender
from engine.formats.scene3d.spec import parse_spec
from engine.tools.media.scene3d_budget import setup_of

pytestmark = pytest.mark.skipif(shutil.which("blender") is None or shutil.which("bwrap") is None
                                or shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="Blender, bubblewrap or ffmpeg is not installed")
FRAMES = 12


def _plan(seed: int) -> tuple[dict, object]:
    spec, _ = parse_spec({"seconds": 0.5, "quality": "preview", "seed": seed, "birds": {"count": 2},
                          "camera": {"shot": "wide"}, "environment": {"sea": {"waves": 0.4}}})
    plan, _ = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, kits={"beach", "ocean", "sky",
                                                                                     "gulls", "camera", "look"})
    plan.update(resolution=[160, 90], frame_end=FRAMES)
    plan["render"]["samples"] = 4
    plan["hash"] = plans.plan_hash(plan)
    return plan, spec


def _context(services):
    from engine.tools.framework.base import ToolContext

    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None

    return ToolContext(conversation_id="scene3d-pace", model_name="m", services=services, emit=emit)


def _run(services, plan: dict, pacer, events: list):
    context = _context(services)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    cache = services.settings.paths.data_dir / "scene3d_cache"
    began = time.monotonic()
    run = asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=240,
                                  gpu=False, cache_dir=cache, on_event=events.append, pacer=pacer))
    return context, job, run, time.monotonic() - began


def _size(path) -> tuple[int, int]:
    from PIL import Image

    with Image.open(path) as image:
        return image.size


def test_blender_follows_the_plan_after_the_probe_and_while_rendering(services):
    plan, _ = _plan(11)
    plan["pace"] = {"probe": 3, "wait_s": 20.0, "chunk_s": 0.01}       # chunks of one frame: the newer plan early
    written: list[dict] = []
    job_box: list = []

    def pacer(event: dict) -> str:
        job = job_box[0]
        if event["event"] == "probe":                    # a smaller render on twos: the probe made again
            control = {"seq": 1, "engine": "cycles", "samples": 4, "scale": 50, "step": 2, "denoise": "",
                       "redo": True}
        elif event["event"] == "frame" and event.get("ctl") == 1 and len(written) == 1:
            control = {"seq": 2, "engine": "cycles", "samples": 2, "scale": 50, "step": 2, "denoise": "fast",
                       "redo": False}
        else:
            return ""
        (job / "control.json").write_text(json.dumps(control), encoding="utf-8")
        written.append(control)
        return ""

    job_box.append(_context(services).workspace / "scene3d" / plan["hash"])
    events: list[dict] = []
    context, job, run, _seconds = _run(services, plan, pacer, events)
    assert run.ok, run.error
    kinds = [event["event"] for event in events]
    assert kinds.count("probe") == 1 and len(written) == 2
    frames = [event for event in events if event["event"] == "frame"]
    probe_at = kinds.index("probe")
    assert [e["frame"] for e in frames[:3]] == [1, 2, 3]                      # the probe, at full size
    after = [event for event in events[probe_at:] if event["event"] == "frame"]
    assert [e["frame"] for e in after] == [1, 3, 5, 7, 9, 11]                # made again, on twos
    assert {e["ctl"] for e in after} == {1, 2} and after[-1]["done"] == FRAMES
    on_disk = sorted(path.name for path in (job / "frames").glob("frame_*.png"))
    assert on_disk == [f"frame_{n:04d}.png" for n in (1, 3, 5, 7, 9, 11)]
    assert _size(job / "frames" / "frame_0001.png") == (80, 44) or _size(job / "frames" / "frame_0001.png")[0] == 80
    done = asyncio.run(deliver(context, job, plan, "paced_beach", keep_frames=True))
    assert not done.error
    probe = __import__("subprocess").run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=width,height,nb_read_frames", "-of",
         "json", str(done.video)], capture_output=True, text=True, check=True)
    stream = json.loads(probe.stdout)["streams"][0]
    assert (stream["width"], stream["height"], int(stream["nb_read_frames"])) == (160, 90, FRAMES)


def test_the_real_pacer_keeps_a_plan_that_fits_and_the_probe_costs_no_frame(services):
    plan, spec = _plan(12)
    setup = setup_of(spec, plan)
    context = _context(services)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    pacer = pacing.Pacer(job, setup, setup, lambda: 600.0)
    plan["pace"] = pacer.plan_fields()
    events: list[dict] = []
    _context_, job, run, _seconds = _run(services, plan, pacer, events)
    assert run.ok, run.error
    assert [e["event"] for e in events].count("probe") == 1
    assert pacer.chosen == setup and pacer.line().startswith("Pacing: probe ")
    assert len([e for e in events if e["event"] == "frame"]) == FRAMES        # the probe frames are the video's
    assert json.loads((job / "control.json").read_text())["seq"] == 1
