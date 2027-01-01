"""
The general 3D scene composer with the real Blender (docs/SCENE3D.md), skipped where Blender or bubblewrap is
missing: composed scenes at a tiny size (160x90, 2 frames, Cycles on the CPU so no GPU is needed) run in CarlEgid's
task sandbox, through the composer's kits (setting, sky, lighting, objects, shot, look), and their frames are not
black. The owner's example (a goldfish in a round bowl on a table in a room) and one scene of every other setting.
"""

from __future__ import annotations

import asyncio
import shutil

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.runner import run_blender
from engine.formats.scene3d.spec import parse_spec

pytestmark = pytest.mark.skipif(shutil.which("blender") is None or shutil.which("bwrap") is None,
                                reason="Blender or bubblewrap is not installed")

SCENES = {
    "goldfish": {"environment": {"kind": "room"}, "objects": [
        {"what": "pesce rosso", "where": "in", "of": "acquario sferico", "motion": "swim"},
        {"what": "acquario sferico", "where": "on", "of": "tavolo rotondo"}, {"what": "tavolo rotondo"}]},
    "cat_at_night": {"environment": {"kind": "room", "light": "lamp"}, "objects": [
        {"what": "gatto grigio", "where": "on", "of": "divano"}, {"what": "divano blu"},
        {"what": "lampada da terra", "where": "next_to", "of": "divano"}]},
    "car_at_sunset": {"environment": {"kind": "road", "light": "sunset"}, "objects": [
        {"what": "macchina rossa", "motion": "drive"}, {"what": "alberi", "count": 4, "where": "scattered"}]},
    "street_at_night": {"environment": {"kind": "street", "light": "night"}, "objects": [
        {"what": "autobus giallo", "motion": "drive"}, {"what": "panchina"}]},
    "meadow": {"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo", "motion": "run"},
                                                              {"what": "fiori", "count": 6, "where": "scattered"}]},
    "studio": {"environment": {"kind": "studio"}, "objects": [
        {"what": "palla rossa", "motion": "bob"}, {"what": "cubo di legno", "where": "next_to", "of": "palla"},
        {"what": "tazza", "where": "on", "of": "cubo"}]},
    "space": {"environment": {"kind": "space"}, "objects": [
        {"what": "pianeta blu", "motion": "rotate"}, {"what": "luna", "where": "around", "of": "pianeta",
                                                      "motion": "orbit"}]},
    "underwater": {"environment": {"kind": "underwater"}, "objects": [
        {"what": "pesci gialli", "count": 5, "motion": "swim"}, {"what": "tartaruga", "motion": "swim"}]},
    "beach_dog": {"environment": {"kind": "beach"}, "objects": [{"what": "cane", "motion": "run"},
                                                                {"what": "palma", "count": 2, "where": "scattered"}]},
}


def _run(services, name: str, raw: dict):
    from engine.tools.framework.base import ToolContext

    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None

    context = ToolContext(conversation_id=f"scene3d-{name}", model_name="m", services=services, emit=emit)
    spec, _ = parse_spec({"seconds": 1, "quality": "preview", "seed": 5, **raw})
    plan, notes = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, kits=plans.available_kits())
    plan.update(resolution=[160, 90], frame_end=2)
    plan["render"]["samples"] = 4
    plan["hash"] = plans.plan_hash(plan)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    events: list[dict] = []
    run = asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=300, gpu=False,
                                  cache_dir=services.settings.paths.data_dir / "scene3d_cache",
                                  on_event=events.append))
    return run, job, events, plan


@pytest.mark.parametrize("name", sorted(SCENES))
def test_a_composed_scene_renders_in_the_sandbox(services, name):
    from PIL import Image, ImageStat

    run, job, events, plan = _run(services, name, SCENES[name])
    assert run.ok, run.error
    steps = [e["kit"] for e in events if e["event"] == "step"]
    assert "objects" in steps and "shot" in steps and steps[-1] == "look"
    built = run.first("built")
    assert built["seconds"] < 10.0                                   # building stays small next to the render
    frames = sorted((job / "frames").glob("frame_*.png"))
    assert len(frames) == 2
    for frame in frames:
        with Image.open(frame) as image:
            assert max(ImageStat.Stat(image.convert("L")).mean) > 8   # never a black frame
