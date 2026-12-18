"""
The subject guard and the missing-asset report with the real Blender (docs/SCENE3D.md, "The subject is seen"),
skipped where Blender, bubblewrap or the installed asset packs are missing. Scenes are planned the way
create_3d_scene plans them (the tool's words -> tidy -> completion -> story -> plan) with the assets folder given as
the settings give it ("~/..."), and rendered tiny (160x90, 3 frames, Cycles on the CPU) in CarlEgid's task sandbox.

Live 2026-12-17 the "~" path reached Blender unexpanded (every sky photo and ground texture silently dropped) and the
wide shot showed the hero as a 25-pixel speck, yet the tool said it worked. Here, for scenes of different kinds
(an open landscape, a room with a container, a street at night, a studio): nothing is missing, the sky photo loads
outdoors, and Blender reports the subject in the frame, not hidden and large enough. A subject that is not in the
scene fails the job (no video), and an assets folder without the files reports every model and sky it could not load.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.runner import run_blender

TILDE = "~/.local/share/carlegid/assets3d"
ASSETS = Path(os.path.expanduser(TILDE))
pytestmark = pytest.mark.skipif(
    shutil.which("blender") is None or shutil.which("bwrap") is None
    or not (ASSETS / "quaternius" / "index.json").is_file() or not (ASSETS / "polyhaven" / "index.json").is_file(),
    reason="Blender, bubblewrap or the asset packs are not installed")

SCENES = {
    "landscape": ({"seconds": 8, "setting": "forest", "light": "sunset", "shot": "wide", "move": "follow",
                   "objects": [{"what": "cavallo", "motion": "walk"}]},
                  "un cavallo cammina nel bosco fino a un lago tra le montagne", True),
    "container": ({"seconds": 4, "setting": "room", "shot": "orbit", "objects": [
                      {"what": "pesce rosso", "where": "in", "of": "acquario sferico", "motion": "swim"},
                      {"what": "acquario sferico", "where": "on", "of": "tavolo"}, {"what": "tavolo"}]},
                  "un pesce rosso in un acquario sferico sul tavolo", False),
    "street_night": ({"seconds": 4, "setting": "street", "light": "night", "shot": "tracking", "move": "follow",
                      "objects": [{"what": "macchina rossa", "motion": "drive"}]},
                     "una macchina rossa in una strada di notte", True),
    "studio": ({"seconds": 3, "setting": "studio", "shot": "low", "objects": [{"what": "tazza"}]},
               "una tazza in studio", False),
}


def _plan(raw: dict, request: str) -> dict:
    from engine.formats.scene3d.completion import complete
    from engine.formats.scene3d.spec import parse_spec
    from engine.formats.scene3d.storyline import complete_story
    from engine.formats.scene3d.tidy import tidy
    from engine.tools.media.scene3d_schemas import choice_words, to_spec

    spec, _ = parse_spec(to_spec(choice_words(raw)), 60.0)
    spec, _ = tidy(spec)
    spec, _ = complete(spec, request)
    spec, _ = complete_story(spec, request, 60.0)
    plan, _notes = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, assets_dir=TILDE,
                                    kits=plans.available_kits())
    plan.update(resolution=[160, 90], frame_end=3)
    plan["render"]["samples"] = 4
    return plan


def _run(services, name: str, plan: dict, assets_dir: str = TILDE):
    from engine.tools.framework.base import ToolContext

    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None

    context = ToolContext(conversation_id=f"scene3d-guard-{name}", model_name="m", services=services, emit=emit)
    plan["hash"] = plans.plan_hash(plan)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    events: list[dict] = []
    run = asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=400, gpu=False,
                                  cache_dir=services.settings.paths.data_dir / "scene3d_cache",
                                  assets_dir=assets_dir, on_event=events.append))
    return run, job, events


@pytest.mark.parametrize("name", sorted(SCENES))
def test_the_subject_is_seen_and_nothing_is_missing(services, name):
    raw, request, outdoor = SCENES[name]
    plan = _plan(raw, request)
    assert plan["assets_dir"] == str(ASSETS)                    # never "~" for Blender
    assert plan["guard"]["watch"], plan["guard"]
    run, job, events = _run(services, name, plan)
    assert run.ok, run.error
    assert run.first("built").get("missing") == [], run.first("built")
    sky = next((e["text"] for e in events if e["event"] == "note" and e.get("text", "").startswith("sky:")), "")
    if outdoor:
        assert sky.endswith(", HDRI"), sky                       # the sky photo loaded inside the sandbox
    seen = run.first("seen")
    assert seen, [e for e in events if e["event"] in ("note", "error")]
    assert seen["in_frame"] >= 0.9 and seen["seen"] >= 0.75, seen
    assert seen["share"]["median"] >= 0.5 * plan["guard"]["min_share"], seen
    assert "luma" in seen and seen["luma"]["subject"] >= 0.07, seen
    assert len(sorted((job / "frames").glob("frame_*.png"))) == 3


def test_a_subject_that_is_not_in_the_scene_fails_the_job(services):
    plan = _plan(*SCENES["studio"][:2])
    plan["guard"] = dict(plan["guard"], watch=["not_built_anywhere"], label="the dragon")
    run, job, _events = _run(services, "absent", plan)
    assert not run.ok
    assert any(e.get("event") == "error" and e.get("kind") == "not_seen" for e in run.events), run.events
    assert "the dragon" in run.error and "not built" in run.error
    assert not list((job / "frames").glob("frame_*.png"))      # no video of a scene without its subject


def test_files_that_cannot_be_loaded_are_reported_with_their_stand_in(services, tmp_path):
    plan = _plan(*SCENES["landscape"][:2])
    empty = tmp_path / "assets3d"
    empty.mkdir()
    plan["assets_dir"] = str(empty)
    run, _job, _events = _run(services, "missing", plan, assets_dir=str(empty))
    assert run.ok, run.error                                      # stand-ins keep the video...
    missing = run.first("built").get("missing") or []
    kinds = {m["kind"] for m in missing}
    assert {"sky", "model"} <= kinds, json.dumps(missing)[:800]   # ...and every lost file is said
    assert all(m.get("stand_in") and m.get("path") for m in missing)
    hero = next(item["asset"]["id"] for step in plan["steps"] if step["kit"] == "objects"
                for item in step["params"]["objects"] if item.get("asset"))
    assert hero in {m["id"] for m in missing if m["kind"] == "model"}, json.dumps(missing)[:800]
