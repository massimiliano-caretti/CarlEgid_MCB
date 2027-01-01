"""
Objects the library does not know, built from Blender code (TODO_LIST OBJ-1), with the real Blender in CarlEgid's
task sandbox (network off, only the object's folder writable, no GPU); skipped where Blender or bubblewrap is missing.
The model's answers are scripted (the live model's own runs are a trial, eval/off_status.yaml): three objects absent
from library.ITEMS, each written with a different mistake a model makes (centimetres and an off-centre origin;
its length along Y with its front towards -Y; built lying down with Y up, partly through bpy.ops):
  - each comes out at the real size asked, its origin at the bottom centre, its front (the nozzle, the wheel, the
    spout) towards +X, inside the triangle budget, with its fixes said;
  - a second run of the same request is byte-identical, from the cache and built again from nothing;
  - a scene that uses them builds in Blender from their checked files, and its .blend carries the mark with route
    "code".
"""

from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from engine.formats.scene3d import object_build, object_code
from engine.formats.scene3d.library import ITEMS, MATERIALS, match_item
from engine.formats.scene3d.runner import OBJECT_JOB, run_blender

pytestmark = pytest.mark.skipif(shutil.which("blender") is None or shutil.which("bwrap") is None,
                                reason="Blender or bubblewrap is not installed")

HYDRANT = '''import math

SIZE = (0.45, 0.3, 0.75)


def build(rng):
    red = (0.75, 0.06, 0.04)
    part("cylinder", "base", (30, 30, 6), at=(100, 50, 3), material="metal", color=red)
    part("cylinder", "body", (22, 22, 55), at=(100, 50, 33.5), material="metal", color=red)
    part("sphere", "dome", (24, 24, 20), at=(100, 50, 61), material="metal", color=red)
    part("cylinder", "nut", (6, 6, 6), at=(100, 50, 72), material="metal", color=(0.6, 0.6, 0.6))
    part("cylinder", "nozzle_front", (10, 10, 30), at=(115, 50, 42), turn=(0, 90, 0), material="metal", color=red)
    part("cylinder", "nozzles_side", (7, 7, 30), at=(100, 50, 45), turn=(90, 0, 0), material="metal", color=red)
'''

WHEELBARROW = '''import math

SIZE = (1.45, 0.65, 0.6)


def build(rng):
    green = (0.1, 0.4, 0.15)
    part("box", "tray", (0.6, 0.9, 0.3), at=(0, 0.05, 0.42), material="metal", color=green)
    part("cylinder", "wheel", (0.36, 0.36, 0.08), at=(0, -0.54, 0.18), turn=(0, 90, 0), material="rubber",
         color=(0.05, 0.05, 0.05))
    for side in (-1, 1):
        part("cylinder", "handle_%d" % side, (0.04, 0.04, 1.1), at=(side * 0.24, 0.15, 0.4), turn=(80, 0, 0),
             material="wood", color=(0.45, 0.3, 0.15))
        part("box", "leg_%d" % side, (0.04, 0.04, 0.3), at=(side * 0.2, 0.4, 0.15), material="metal",
             color=(0.2, 0.2, 0.2))
'''

TEAPOT = '''import bpy
import math

SIZE = (0.28, 0.12, 0.18)


def build(rng):
    white = (0.9, 0.9, 0.85)
    part("sphere", "body", (0.16, 0.14, 0.12), at=(0, 0.07, 0), material="ceramic", color=white)
    part("cylinder", "lid", (0.07, 0.07, 0.04), at=(0, 0.16, 0), turn=(90, 0, 0), material="ceramic", color=white)
    part("torus", "handle", (0.08, 0.08, 0.015), at=(-0.1, 0.08, 0), material="ceramic", color=white)
    bpy.ops.mesh.primitive_cone_add(vertices=16, radius1=0.02, radius2=0.008, depth=0.09, location=(0.1, 0.08, 0),
                                    rotation=(0, math.radians(90), math.radians(30)))
    spout = bpy.context.active_object
    spout.name = "spout"
    spout["material"] = "ceramic"
    spout["color"] = white
'''

OBJECTS = {"fire hydrant": ((0.45, 0.3, 0.75), HYDRANT, "nozzle_front"),
           "wheelbarrow": ((1.45, 0.65, 0.6), WHEELBARROW, "wheel"),
           "teapot": ((0.28, 0.12, 0.18), TEAPOT, "spout")}


def _context(services):
    from engine.tools.framework.base import ToolContext

    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None
    return ToolContext(conversation_id="scene3d-objects", model_name="m", services=services, emit=emit)


def _build(context, root, name):
    size, code, _front = OBJECTS[name]
    answers = [json.dumps({"length": size[0], "depth": size[1], "height": size[2]}), f"```python\n{code}```"]
    cache = context.services.settings.paths.data_dir / "scene3d_cache"

    async def ask(prompt):
        return answers.pop(0)

    async def run(job, folder):
        return await run_blender(context, shutil.which("blender"), job, folder, timeout_s=180, gpu=False,
                                 cache_dir=cache, script=OBJECT_JOB)
    return asyncio.run(object_build.build_object(name, 11, root, ask, run, None, None, MATERIALS))


def _bounds(points):
    return ([min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)])


def test_three_unknown_objects_come_out_at_their_size_origin_and_front(services, tmp_path):
    context = _context(services)
    for name, (size, _code, front) in OBJECTS.items():
        assert match_item(name)[0] == "" and name.replace(" ", "_") not in ITEMS          # not in the library
        built = _build(context, tmp_path / "objects", name)
        assert built.ok, (name, built.reason)
        result = json.loads(built.path.read_text())
        points = [p for part in result["parts"] for p in part["verts"]]
        low, high = _bounds(points)
        assert [h - lo for lo, h in zip(low, high)] == pytest.approx(list(size), abs=1e-4), name
        assert low[2] == pytest.approx(0.0, abs=1e-5)                                    # on the ground
        assert (low[0] + high[0]) / 2 == pytest.approx(0.0, abs=1e-4)                    # bottom centre
        assert (low[1] + high[1]) / 2 == pytest.approx(0.0, abs=1e-4)
        tip = next(p for p in result["parts"] if p["name"] == front)
        tip_low, tip_high = _bounds(tip["verts"])
        assert (tip_low[0] + tip_high[0]) / 2 > 0.15 * size[0], (name, "front is not towards +X")
        assert result["stats"]["triangles"] <= 40000 and result["stats"]["fin_edges"] == 0
        assert built.size == pytest.approx(size)
    fixes = {name: json.loads((tmp_path / "objects" / object_code.key(name, 11) / "meta.json").read_text())["fixes"]
             for name in OBJECTS}
    assert "built at 100 times its declared size: scaled to SIZE" in fixes["fire hydrant"]
    assert "moved so its origin is at the bottom centre" in fixes["fire hydrant"]
    assert "turned a quarter about Z: its front faced -Y" in fixes["wheelbarrow"]
    assert "stood up: it was built with Y up" in fixes["teapot"]


def test_a_second_run_of_the_same_request_is_byte_identical(services, tmp_path):
    context = _context(services)
    first = _build(context, tmp_path / "a", "teapot")
    cached = asyncio.run(object_build.build_object("teapot", 11, tmp_path / "a", None, None))   # nothing is asked
    fresh = _build(context, tmp_path / "b", "teapot")                                           # built again
    assert first.ok and cached.cached and fresh.ok and not fresh.cached
    assert first.path.read_bytes() == cached.path.read_bytes() == fresh.path.read_bytes()
    assert first.sha256 == fresh.sha256


def test_a_scene_builds_with_the_generated_objects_and_marks_its_blend_as_code(services, tmp_path):
    from engine.formats.scene3d import plan as plans
    from engine.formats.scene3d.spec import parse_spec

    context = _context(services)
    root = tmp_path / "objects"
    snippets = {}
    for name in OBJECTS:
        built = _build(context, root, name)
        snippets[name] = {"id": built.key, "size": list(built.size), "path": str(built.path), "sha256": built.sha256}
    spec, _ = parse_spec({"seconds": 1, "quality": "preview", "seed": 5, "environment": {"kind": "studio"},
                          "objects": [{"name": name} for name in OBJECTS], "outputs": {"blend": True}})
    plan, notes = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, kits=plans.available_kits(),
                                   snippets=snippets)
    assert plan["route"] == "code" and not any("not in the object library" in n for n in notes)
    plan.update(resolution=[160, 90], frame_end=1, build_only=True)
    plan["guard"] = {}
    plan["hash"] = plans.plan_hash(plan)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    events: list[dict] = []
    run = asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=240, gpu=False,
                                  cache_dir=services.settings.paths.data_dir / "scene3d_cache",
                                  on_event=events.append))
    assert run.ok, run.error
    objects = next(e for e in events if e["event"] == "step" and e["kit"] == "objects")
    assert objects["objects"] >= 3 + 3                                      # each root and its parts
    texts = " ".join(e.get("text", "") for e in events if e["event"] == "note")
    assert "could not be read" not in texts
    exported = next(e for e in events if e["event"] == "export")
    assert exported["format"] == "blend" and exported["route"] == "code"
