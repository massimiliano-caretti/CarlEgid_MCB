"""
3D scenes with the real Blender (docs/SCENE3D.md), skipped where Blender or bubblewrap is missing: a beach plan at a
tiny size (160x90, 3 frames, Cycles on the CPU so no GPU is needed) runs in CarlEgid's task sandbox (network off,
writable only the job folder and the shader cache), prints its progress lines, writes whole frames, resumes without
rendering them again, and becomes an MP4 with a poster marked as AI-generated.
"""

from __future__ import annotations

import asyncio
import shutil

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.render import deliver
from engine.formats.scene3d.runner import run_blender
from engine.formats.scene3d.spec import parse_spec

pytestmark = pytest.mark.skipif(shutil.which("blender") is None or shutil.which("bwrap") is None
                                or shutil.which("ffmpeg") is None,
                                reason="Blender, bubblewrap or ffmpeg is not installed")


def _tiny_plan(seed: int = 7) -> dict:
    spec, _ = parse_spec({"seconds": 1, "quality": "preview", "seed": seed, "birds": {"count": 3},
                          "camera": {"shot": "wide"}, "environment": {"sea": {"waves": 0.6}}})
    plan, _ = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, kits={"beach", "ocean", "sky",
                                                                                     "gulls", "camera", "look"})
    plan.update(resolution=[160, 90], frame_end=3)
    plan["render"]["samples"] = 4
    plan["hash"] = plans.plan_hash(plan)
    return plan


def test_a_tiny_beach_renders_in_the_sandbox_and_resumes(services):
    from engine.tools.framework.base import ToolContext

    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None

    context = ToolContext(conversation_id="scene3d-real", model_name="m", services=services, emit=emit)
    plan = _tiny_plan()
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    cache = services.settings.paths.data_dir / "scene3d_cache"
    events: list[dict] = []

    def go():
        return asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=240,
                                       gpu=False, cache_dir=cache, on_event=events.append))

    run = go()
    assert run.ok, run.error
    kinds = [event["event"] for event in events]
    assert kinds[0] == "start" and "built" in kinds and kinds[-1] == "done"
    assert [e["kit"] for e in events if e["event"] == "step"] == ["beach", "ocean", "sky", "gulls", "camera", "look"]
    assert kinds.count("frame") == 3 and run.first("built")["engine"] == "CYCLES"
    frames = sorted(path.name for path in (job / "frames").glob("*.png"))
    assert frames == ["frame_0001.png", "frame_0002.png", "frame_0003.png"]
    events.clear()
    again = go()                                                   # the same plan: every frame is already there
    assert again.ok and [e for e in events if e["event"] == "frame"] == []
    done = asyncio.run(deliver(context, job, plan, "tiny_beach"))
    assert not done.error and done.video.stat().st_size > 1000 and done.poster.is_file()
    assert not (job / "frames").exists()                           # frames removed once the video is made


def test_the_full_beach_with_people_in_the_sandbox(services):
    """Environment + actors (MPFB, read from the user's extension inside the sandbox) + gulls + camera following."""
    from pathlib import Path

    from engine.tools.framework.base import ToolContext

    if not any(Path.home().glob(".config/blender/*/extensions/user_default/mpfb/__init__.py")):
        pytest.skip("the MakeHuman MPFB extension is not installed")
    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None

    context = ToolContext(conversation_id="scene3d-people", model_name="m", services=services, emit=emit)
    spec, _ = parse_spec({"seconds": 1, "quality": "preview", "seed": 3, "birds": {"count": 2},
                          "actors": {"groups": [{"kind": "runner", "count": 2, "pace": "race"},
                                                {"kind": "cyclist", "count": 1}]}})
    plan, notes = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, kits=plans.available_kits())
    assert notes == []
    plan.update(resolution=[160, 90], frame_end=2)
    plan["render"]["samples"] = 2
    plan["hash"] = plans.plan_hash(plan)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    events: list[dict] = []
    run = asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=240, gpu=False,
                                  cache_dir=services.settings.paths.data_dir / "scene3d_cache",
                                  on_event=events.append))
    assert run.ok, run.error
    steps = [e["kit"] for e in events if e["event"] == "step"]
    assert steps == ["beach", "ocean", "sky", "actors", "gulls", "camera", "look"]
    camera = next(e["text"] for e in events if e["event"] == "note" and e["text"].startswith("camera:"))
    assert "subject path" not in camera                     # it follows the actors' focus
    assert len(list((job / "frames").glob("frame_*.png"))) == 2
