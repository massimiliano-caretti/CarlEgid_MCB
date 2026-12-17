"""
A model from the person's 3D library (docs/SCENE3D.md "Assets from the web") in a composed scene with the real
Blender, skipped where Blender or bubblewrap is missing: a tiny GLB box filed in a library as a realistic horse, a
meadow with a horse rendered at 160x90, 3 frames, Cycles on the CPU, in CarlEgid's task sandbox. The library folder
is bound read-only only because the plan uses it; the GLB imports from there (never built procedurally), and no frame
is black.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import struct

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.assets_user import add
from engine.formats.scene3d.runner import run_blender, user_library
from engine.formats.scene3d.spec import parse_spec

pytestmark = pytest.mark.skipif(shutil.which("blender") is None or shutil.which("bwrap") is None,
                                reason="Blender or bubblewrap is not installed")


def _box_glb(length: float = 2.4, width: float = 0.6, height: float = 1.6) -> bytes:
    """A closed box, glTF 2 binary, forward along +Z (glTF's), standing on y=0."""
    x, z = width / 2, length / 2
    corners = [(sx * x, sy * height, sz * z) for sx in (-1, 1) for sy in (0, 1) for sz in (-1, 1)]
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
             (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    positions = b"".join(struct.pack("<3f", *c) for c in corners)
    indices = b"".join(struct.pack("<3H", *f) for f in faces)
    indices += b"\0" * (-len(indices) % 4)
    binary = positions + indices
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "Horse"}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
           "buffers": [{"byteLength": len(binary)}],
           "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(positions)},
                           {"buffer": 0, "byteOffset": len(positions), "byteLength": 72}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3",
                          "min": [-x, 0.0, -z], "max": [x, height, z]},
                         {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"}]}
    text = json.dumps(doc).encode("utf-8")
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(binary), 0x004E4942) + binary
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def test_a_library_model_renders_in_the_sandbox(services, tmp_path):
    from PIL import Image, ImageStat

    from engine.tools.framework.base import ToolContext

    library = tmp_path / "library"
    (library / "sketchfab" / "box").mkdir(parents=True)
    (library / "sketchfab" / "box" / "model.glb").write_bytes(_box_glb())
    add(library, "sketchfab_box", {"type": "model", "name": "Realistic Horse", "tags": ["horse"], "item": "horse",
                                   "source": "sketchfab", "author": "Author B", "licence": "CC BY 4.0",
                                   "licence_url": "https://creativecommons.org/licenses/by/4.0/", "attribution": True,
                                   "fidelity": "realistic", "files": {"glb": "sketchfab/box/model.glb"},
                                   "animations": [], "clip_roles": {}, "turn_deg": 90.0,
                                   "approx_size_m": [0.6, 1.6, 2.4], "bytes": 1})
    services.settings.agent.sandbox = "task"

    async def emit(event):
        return None

    context = ToolContext(conversation_id="scene3d-library", model_name="m", services=services, emit=emit)
    spec, _ = parse_spec({"seconds": 1, "quality": "preview", "seed": 5, "environment": {"kind": "meadow"},
                          "objects": [{"what": "cavallo realistico"}]})
    plan, _notes = plans.build_plan(spec, engine="cycles", device="CPU", threads=2, kits=plans.available_kits(),
                                    library_dir=str(library))
    plan.update(resolution=[160, 90], frame_end=3)
    plan["render"]["samples"] = 4
    plan["hash"] = plans.plan_hash(plan)
    job = context.workspace / "scene3d" / plan["hash"]
    job.mkdir(parents=True, exist_ok=True)
    (job / "plan.json").write_text(plans.dumps(plan), encoding="utf-8")
    assert user_library(job / "plan.json") == [library]
    events: list[dict] = []
    run = asyncio.run(run_blender(context, shutil.which("blender"), job / "plan.json", job, timeout_s=300, gpu=False,
                                  cache_dir=services.settings.paths.data_dir / "scene3d_cache", on_event=events.append))
    assert run.ok, run.error
    objects = [item for step in plan["steps"] if step["kit"] == "objects" for item in step["params"]["objects"]]
    assert [item["asset"]["pack"] for item in objects] == ["user"]
    notes = [e.get("text", "") for e in events if e["event"] == "note"]
    assert not [n for n in notes if "built procedurally" in n], notes
    counted = next(re.search(r"(\d+) models", n) for n in notes if n.startswith("objects:"))
    assert int(counted.group(1)) == 1
    frames = sorted((job / "frames").glob("frame_*.png"))
    assert len(frames) == 3
    for frame in frames:
        with Image.open(frame) as image:
            assert max(ImageStat.Stat(image.convert("L")).mean) > 8
