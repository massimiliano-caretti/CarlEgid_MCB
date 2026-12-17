"""
The actors kit inside real Blender (engine/formats/scene3d/blender_side/kits/actors.py, docs/SCENE3D_ACTORS.md):
skipped when Blender or the MakeHuman MPFB extension is not installed. One small scene (3 race runners, 1 walker,
1 cyclist along a curved shoreline, 12 frames) is built headless under --factory-startup and checked from inside
Blender:
  - the kit is found by discover(), enables MPFB itself and returns objects, a moving focus Empty and bounds;
  - the track is registered beside the shoreline; every actor moves; nobody stands in the rest pose (no T-pose);
  - the feet stay on the sand: the lowest point of every walker's and runner's shoes never goes more than 2 cm
    under z = 0 and touches it (within 2 cm) during the 12 frames;
  - one frame renders (Cycles on the CPU, 160x90, 2 samples) to a non-empty image.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
MPFB = Path.home() / ".config" / "blender"
BLENDER = shutil.which("blender")

HARNESS = r'''
import bpy, json, math, os, sys
args = json.loads(sys.argv[sys.argv.index("--") + 1])
sys.path.insert(0, args["root"])
from engine.formats.scene3d.blender_side.kit_api import SceneContext, discover
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 12
ctx = SceneContext(seed=11, fps=24, frame_start=1, frame_end=12, resolution=(160, 90), quality="preview",
                   job_dir=args["job"])
ctx.paths["shoreline"] = [(x, 3.0 * math.sin(x / 20.0), 0.0) for x in range(-60, 61, 5)]
kits = discover()
result = kits["actors"].build(ctx, {"groups": [{"kind": "runner", "count": 3, "pace": "race", "variety": 0.7},
                                               {"kind": "walker", "count": 1}, {"kind": "cyclist", "count": 1}],
                                    "direction": 1, "spread_m": 8})
out = {"kits": sorted(kits), "result": {k: v for k, v in result.items() if k != "objects"},
       "objects": len(result["objects"]), "track": len(ctx.paths.get("track", []))}
rigs = [o for o in scene.objects if o.type == "ARMATURE"]
out["rigs"] = len(rigs)
start = {o.name: o.matrix_world.translation.copy() for o in rigs}
lowest = {}
posed = []
for frame in range(1, 13):
    scene.frame_set(frame)
    graph = bpy.context.evaluated_depsgraph_get()
    for o in scene.objects:
        if o.type == "MESH" and "cyclist" not in o.name and o.name.endswith("shoes"):
            mesh = o.evaluated_get(graph).to_mesh()
            lowest.setdefault(o.name, []).append(min((o.matrix_world @ v.co).z for v in mesh.vertices))
            o.evaluated_get(graph).to_mesh_clear()
    if frame == 8:
        for rig in rigs:
            thigh = rig.pose.bones.get("thigh_l")
            turned = thigh.bone.matrix_local.to_quaternion().rotation_difference(thigh.matrix.to_quaternion())
            posed.append(turned.angle > 0.05)          # after constraints (the cyclists' legs follow IK)
out["lowest_shoe_z"] = {k: [round(z, 4) for z in v] for k, v in lowest.items()}
out["posed"] = posed
out["moved"] = [round((rig.matrix_world.translation - start[rig.name]).length, 2) for rig in rigs]
focus = bpy.data.objects[result["focus"]]
scene.frame_set(1); a = focus.matrix_world.translation.copy()
scene.frame_set(12); b = focus.matrix_world.translation.copy()
out["focus_moved"] = round((b - a).length, 2)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); scene.collection.objects.link(cam)
scene.camera = cam; cam.location = (b.x, b.y - 12.0, 1.6); cam.rotation_euler = (math.radians(88), 0, 0)
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN")); scene.collection.objects.link(sun)
scene.render.engine = "CYCLES"; scene.cycles.device = "CPU"; scene.cycles.samples = 2
scene.render.resolution_x, scene.render.resolution_y = 160, 90
scene.render.filepath = os.path.join(args["job"], "still.png")
bpy.ops.render.render(write_still=True)
print("ACTORS_TEST " + json.dumps(out))
'''


def _mpfb_installed() -> bool:
    return any(MPFB.glob("*/extensions/user_default/mpfb/__init__.py"))


@pytest.mark.skipif(BLENDER is None or not _mpfb_installed(), reason="needs Blender with the MakeHuman MPFB extension")
def test_actors_kit_in_blender(tmp_path):
    script = tmp_path / "harness.py"
    script.write_text(HARNESS, encoding="utf-8")
    job = tmp_path / "job"
    job.mkdir()
    run = subprocess.run([BLENDER, "--background", "--factory-startup", "--python-exit-code", "1", "--python",
                          str(script), "--", json.dumps({"root": str(PROJECT), "job": str(job)})],
                         capture_output=True, text=True, timeout=240)
    line = [x for x in run.stdout.splitlines() if x.startswith("ACTORS_TEST ")]
    assert run.returncode == 0 and line, run.stdout[-3000:] + run.stderr[-3000:]
    out = json.loads(line[0][len("ACTORS_TEST "):])
    assert out["kits"] == ["actors"] and out["track"] >= 2
    result = out["result"]
    assert result["focus"] and len(result["bounds"]) == 6 and result["people"] == 5
    assert not any(note.startswith("no people drawn") for note in result["notes"]), result["notes"]
    assert out["rigs"] == 5 and all(out["posed"]) and min(out["moved"]) > 0.5     # 11 frames: a walker ~0.65 m, a runner ~2.4 m
    assert out["focus_moved"] > 1.0
    shoes = out["lowest_shoe_z"]
    assert len(shoes) == 4, shoes                                        # 3 runners and the walker
    for heights in shoes.values():                                       # never through the sand, and every one
        assert min(heights) >= -0.02 and min(heights) <= 0.02, json.dumps(shoes)   # touches it (runners fly a little)
    assert (job / "still.png").stat().st_size > 1000, "no render"
