"""
The "AI-generated" mark inside a .blend (TODO_LIST OBJ-2): set inside the Blender run, before the file is saved.
  - the fields are the glTF mark's (engine/storage/ai_mark_3d.py), for every route;
  - the scene path cannot drop it: main.export marks before it saves, every save of a .blend in the Blender side and
    in create_3d_model's script is preceded by the mark, and a mark that cannot be set drops the .blend alone;
  - marking twice keeps one property and one text block;
  - the owner's switch (media.ai_mark) leaves the mark out of his own .blend only;
  - with the real Blender: a built .blend (a scene's, and a model's from its script) reopened shows the mark, and marking the reopened file again adds nothing.
"""

from __future__ import annotations

import ast
import asyncio
import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from engine.formats.scene3d.blender_side import ai_mark_blend, main as blender_main
from engine.storage import ai_mark_3d

SIDE = Path(blender_main.__file__).resolve().parent


# --------------------------------------------------------------------------- #
# A stand-in for bpy.data (scenes with custom properties, text blocks)
# --------------------------------------------------------------------------- #

class _Scene(dict):
    name = "Scene"


class _Text:
    def __init__(self, name):
        self.name, self.body, self.use_fake_user = name, "", False

    def clear(self):
        self.body = ""

    def write(self, text):
        self.body += text

    def as_string(self):
        return self.body


class _Texts(dict):
    def new(self, name):
        text = _Text(name if name not in self else f"{name}.001")
        self[text.name] = text
        return text


def _fake_bpy(saved: list):
    data = types.SimpleNamespace(scenes=[_Scene()], texts=_Texts())

    def save_as_mainfile(filepath, **_):
        saved.append((filepath, ai_mark_blend.read(data)))
        return {"FINISHED"}

    bpy = types.SimpleNamespace(data=data, app=types.SimpleNamespace(version_string="5.3.1"),
                                ops=types.SimpleNamespace(wm=types.SimpleNamespace(save_as_mainfile=save_as_mainfile)))
    return bpy


def test_the_blend_fields_are_the_gltf_marks_for_every_route():
    for route in ai_mark_3d.ROUTES:
        asset = json.loads(ai_mark_3d.gltf(b'{"asset": {"version": "2.0"}}', route))["asset"]
        assert ai_mark_blend.fields(route) == {"generator": asset["generator"], **asset["extras"]}
    assert ai_mark_blend.ROUTES == ai_mark_3d.ROUTES
    assert ai_mark_blend.fields("code", "5.3.1")["generator"] == "Blender 5.3.1 + CarlEgid (AI-generated)"
    with pytest.raises(ai_mark_blend.MarkError):
        ai_mark_blend.fields("invented")


def test_export_marks_before_it_saves_and_twice_keeps_one_text(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SIDE.parent))                 # main.py imports its siblings by folder name
    saved: list = []
    bpy = _fake_bpy(saved)
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    ctx = types.SimpleNamespace(job_dir=str(tmp_path))
    for route in ("library", "code"):
        blender_main.export({"outputs": {"blend": True}, "route": route}, ctx)
    assert [found["carlegid:route"] for _path, found in saved] == ["library", "code"]
    assert all(found["Iptc4xmpExt:DigitalSourceType"] == ai_mark_3d.DIGITAL_SOURCE_TYPE for _p, found in saved)
    assert list(bpy.data.texts) == [ai_mark_blend.TEXT_NAME] and bpy.data.texts[ai_mark_blend.TEXT_NAME].use_fake_user
    blender_main.export({"outputs": {"blend": True}}, ctx)                   # a plan of before: the library route
    assert saved[-1][1]["carlegid:route"] == "library"


def test_a_mark_that_cannot_be_set_drops_the_blend_alone(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SIDE.parent))
    saved, glbs, events = [], [], []
    bpy = _fake_bpy(saved)
    bpy.ops.export_scene = types.SimpleNamespace(gltf=lambda filepath, **_: glbs.append(filepath))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(blender_main, "emit", lambda event, **fields: events.append({"event": event, **fields}))
    blender_main.export({"outputs": {"blend": True, "glb": True}, "route": "unknown"},
                        types.SimpleNamespace(job_dir=str(tmp_path)))
    assert saved == [] and len(glbs) == 1                            # no unmarked .blend; the rest is still made
    assert [e["event"] for e in events] == ["dropped", "export"]
    assert events[0]["format"] == "blend" and "unknown 3D route" in events[0]["reason"]


def test_the_owners_switch_off_saves_the_scene_without_the_mark(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SIDE.parent))
    saved: list = []
    bpy = _fake_bpy(saved)
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    blender_main.export({"outputs": {"blend": True}, "ai_mark": False}, types.SimpleNamespace(job_dir=str(tmp_path)))
    assert len(saved) == 1 and saved[0][1] is None and not bpy.data.texts and not bpy.data.scenes[0]


def _calls(tree: ast.AST, name: str) -> list[ast.Call]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and (n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")) == name]


def _saves(tree: ast.AST) -> list[int]:
    return [call.lineno for name in ("save_as_mainfile", "save_mainfile") for call in _calls(tree, name)]


def _model_script(marked: bool = True) -> str:
    """create_3d_model's script for a 10 mm cube."""
    import numpy as np

    from engine.formats.mesh3d.scene import blender_script, build_scene

    scene = build_scene({"name": "cube", "parts": [{"name": "box", "shape": "box", "size": [10, 10, 10]}]})
    return blender_script(scene, np.zeros(3), marked=marked)


def test_every_blend_saved_by_carlegid_is_marked_first():
    for path in sorted(SIDE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            saves = _saves(function)
            if saves:
                marks = [c.lineno for name in ("mark", "_mark_refused") for c in _calls(function, name)]
                assert marks and min(marks) < min(saves), f"{path.name}:{function.name} saves a .blend before marking it"
    script = ast.parse(_model_script())                                        # create_3d_model's .blend
    assert len(_saves(script)) == 1 and [c.lineno for c in _calls(script, "mark")][0] < _saves(script)[0]


def test_no_other_engine_file_saves_a_blend():
    """A new place that saves a .blend must be marked too: add it here once it is."""
    engine = SIDE.parents[2]
    found = {path.relative_to(engine).as_posix() for path in engine.rglob("*.py")
             if "save_as_mainfile" in (text := path.read_text(encoding="utf-8")) or "save_mainfile" in text}
    assert found == {"formats/scene3d/blender_side/main.py", "formats/mesh3d/scene/writers.py"}


def test_create_3d_models_script_carries_the_one_writer():
    text = _model_script()
    compile(text, "model_blender.py", "exec")
    own = Path(ai_mark_blend.__file__).read_text(encoding="utf-8")
    for name in ("def fields", "def mark", "def read"):
        assert own[own.index(name):].split("\n\n\n")[0].strip() in text
    assert "\nMARKED = True " in text and "\nMARKED = False " in _model_script(marked=False)


@pytest.mark.parametrize("restricted, on, marked", [(False, True, True), (False, False, False), (True, False, True)])
def test_create_3d_model_asks_for_the_mark_as_for_the_other_media(services, monkeypatch, restricted, on, marked):
    """The owner's switch leaves out only his own .blend: a network user's is always marked."""
    from engine.formats.mesh3d import programs
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.model3d import Create3DModelTool

    monkeypatch.setattr(programs, "find_blender", lambda configured="": None)
    monkeypatch.setattr(services.settings.media, "ai_mark", on)

    async def _silent(_event):
        return None

    context = ToolContext(conversation_id="blend-mark", model_name="m", services=services, emit=_silent)
    context.restricted = restricted
    result = asyncio.run(Create3DModelTool().run(
        {"scene": {"name": "cube", "parts": [{"shape": "box", "size": [10, 10, 10]}]}, "formats": ["blender"]}, context))
    script = next(path for path in result.files if path.name.endswith("_blender.py")).read_text(encoding="utf-8")
    assert f"\nMARKED = {marked} " in script


# --------------------------------------------------------------------------- #
# The real Blender: build, save, reopen
# --------------------------------------------------------------------------- #

REOPEN = """
import bpy, json, sys
sys.path.insert(0, sys.argv[sys.argv.index("--") + 1])
from blender_side import ai_mark_blend
first = ai_mark_blend.read(bpy.data)
ai_mark_blend.mark(bpy.data, "library", bpy.app.version_string)        # a second build of the same file
print("MARK " + json.dumps({"first": first, "texts": [t.name for t in bpy.data.texts],
                            "properties": [list(s.keys()) for s in bpy.data.scenes]}))
"""


@pytest.mark.skipif(shutil.which("blender") is None, reason="Blender is not installed")
def test_a_built_blend_reopened_in_blender_shows_the_mark_once(tmp_path):
    plan = {"version": 1, "seed": 1, "fps": 24, "frame_start": 1, "frame_end": 2, "resolution": [64, 36],
            "quality": "preview", "render": {}, "steps": [], "outputs": {"blend": True}, "build_only": True,
            "route": "code"}
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    built = subprocess.run(["blender", "--background", "--factory-startup", "--disable-autoexec", "--python",
                            str(SIDE / "main.py"), "--", str(tmp_path / "plan.json")], capture_output=True, text=True,
                           timeout=120)
    assert built.returncode == 0, built.stdout[-800:]
    assert '"format":"blend"' in built.stdout and '"route":"code"' in built.stdout
    (tmp_path / "reopen.py").write_text(REOPEN, encoding="utf-8")
    opened = subprocess.run(["blender", "--background", "--factory-startup", "--disable-autoexec",
                             str(tmp_path / "scene.blend"), "--python", str(tmp_path / "reopen.py"), "--",
                             str(SIDE.parent)], capture_output=True, text=True, timeout=120)
    line = next(line for line in opened.stdout.splitlines() if line.startswith("MARK "))
    found = json.loads(line[5:])
    assert found["first"]["carlegid:route"] == "code"
    assert found["first"]["Iptc4xmpExt:DigitalSourceType"] == ai_mark_3d.DIGITAL_SOURCE_TYPE
    assert found["first"]["generator"].endswith("+ CarlEgid (AI-generated)")
    assert found["texts"] == [ai_mark_blend.TEXT_NAME]
    assert all(keys.count(ai_mark_blend.PROPERTY) == 1 for keys in found["properties"])


@pytest.mark.skipif(shutil.which("blender") is None, reason="Blender is not installed")
@pytest.mark.parametrize("marked", [True, False])
def test_a_models_blend_reopened_in_blender_shows_the_mark(tmp_path, marked):
    """create_3d_model's own script, run headless as the tool runs it."""
    script, blend, reopen = tmp_path / "cube_blender.py", tmp_path / "cube.blend", tmp_path / "reopen.py"
    script.write_text(_model_script(marked), encoding="utf-8")
    start = ["blender", "--background", "--factory-startup", "--disable-autoexec"]
    built = subprocess.run([*start, "--python-exit-code", "1", "--python", str(script), "--", str(blend)],
                           capture_output=True, text=True, timeout=120)
    assert built.returncode == 0 and blend.is_file(), built.stdout[-800:] + built.stderr[-800:]
    reopen.write_text(REOPEN, encoding="utf-8")
    opened = subprocess.run([*start, str(blend), "--python", str(reopen), "--", str(SIDE.parent)],
                            capture_output=True, text=True, timeout=120)
    found = json.loads(next(line for line in opened.stdout.splitlines() if line.startswith("MARK "))[5:])
    if not marked:
        assert found["first"] is None
        return
    assert {**found["first"], "generator": ""} == {**ai_mark_blend.fields("library"), "generator": ""}
    assert found["first"]["generator"].startswith("Blender ") and found["texts"] == [ai_mark_blend.TEXT_NAME]
