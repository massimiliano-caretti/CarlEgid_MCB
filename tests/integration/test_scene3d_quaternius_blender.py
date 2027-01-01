"""
The installed Quaternius models in composed scenes with the real Blender (docs/SCENE3D.md, "The Quaternius packs"),
skipped where Blender, bubblewrap or the installed packs (~/.local/share/carlegid/assets3d/quaternius/index.json)
are missing: tiny renders (160x90, 3 frames, Cycles on the CPU) in CarlEgid's task sandbox, with the assets folder
bound read-only. The FBX models import, the animated ones play their clip (or step their feet), a red car is painted
red, nothing falls back to a simple shape, and no frame is black.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.runner import run_blender
from engine.formats.scene3d.spec import parse_spec

ASSETS = Path(os.path.expanduser("~/.local/share/carlegid/assets3d"))
pytestmark = pytest.mark.skipif(
    shutil.which("blender") is None or shutil.which("bwrap") is None
    or not (ASSETS / "quaternius" / "index.json").is_file(),
    reason="Blender, bubblewrap or the Quaternius packs are not installed")

SCENES = {
    "meadow": ({"environment": {"kind": "meadow", "light": "sunset"}, "objects": [
        {"what": "cavallo", "motion": "walk"}, {"what": "mucche", "count": 2}]}, 3, 3),
    "underwater": ({"environment": {"kind": "underwater"}, "objects": [
        {"what": "squalo", "motion": "swim"}, {"what": "pesci", "count": 3, "motion": "swim"}]}, 4, 4),
    "road": ({"environment": {"kind": "road"}, "objects": [{"what": "macchina rossa", "motion": "drive"}]}, 1, 0),
    "street": ({"environment": {"kind": "street"}, "objects": [{"what": "cane", "motion": "walk"}]}, 1, 1),
}


def _run(services, name: str, raw: dict):
    from engine.tools.framework.base import ToolContext

    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None

    context = ToolContext(conversation_id=f"scene3d-q-{name}", model_name="m", services=services, emit=emit)
    spec, _ = parse_spec({"seconds": 1, "quality": "preview", "seed": 5, **raw})
    plan, _notes = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, assets_dir=str(ASSETS),
                                    kits=plans.available_kits())
    plan.update(resolution=[160, 90], frame_end=3)
    plan["render"]["samples"] = 4
    plan["hash"] = plans.plan_hash(plan)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    events: list[dict] = []
    run = asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=300, gpu=False,
                                  cache_dir=services.settings.paths.data_dir / "scene3d_cache",
                                  assets_dir=str(ASSETS), on_event=events.append))
    return run, job, events, plan


@pytest.mark.parametrize("name", sorted(SCENES))
def test_quaternius_models_render_and_move_in_the_sandbox(services, name):
    from PIL import Image, ImageStat

    raw, models, animated = SCENES[name]
    run, job, events, plan = _run(services, name, raw)
    assert run.ok, run.error
    objects = [item for step in plan["steps"] if step["kit"] == "objects" for item in step["params"]["objects"]]
    assert all((item.get("asset") or {}).get("pack") == "quaternius" for item in objects)
    notes = [e.get("text", "") for e in events if e["event"] == "note"]
    assert not [n for n in notes if "built procedurally" in n], notes
    counted = next(re.search(r"(\d+) models \((\d+) animated\)", n) for n in notes if n.startswith("objects:"))
    assert (int(counted.group(1)), int(counted.group(2))) == (models, animated)
    assert run.first("built")["seconds"] < 20.0
    frames = sorted((job / "frames").glob("frame_*.png"))
    assert len(frames) == 3
    for frame in frames:
        with Image.open(frame) as image:
            assert max(ImageStat.Stat(image.convert("L")).mean) > 8   # never a black frame
    if name == "road":
        assert objects[0]["asset"]["paint"] == objects[0]["color"]           # painted the colour asked for
