"""
The "AI-generated" mark inside a .blend (TODO_LIST OBJ-2): set inside the Blender run, before the file is saved.
  - the fields are the glTF mark's (engine/storage/ai_mark_3d.py), for every route;
  - the scene path cannot drop it: main.export marks before it saves, every save of a .blend in the Blender side and
    in create_3d_model's script is preceded by the mark, and a mark that cannot be set stops the save;
  - marking twice keeps one property and one text block;
  - with the real Blender: a built .blend reopened shows the mark, and marking the reopened file again adds nothing.
"""

from __future__ import annotations

import ast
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
WRITERS = Path(__file__).resolve().parents[4] / "engine" / "formats" / "mesh3d" / "scene" / "writers.py"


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
        assert ai_mark_blend.fields(route) == ai_mark_3d.blend_fields(route)
    assert ai_mark_blend.ROUTES == ai_mark_3d.ROUTES
    assert (ai_mark_blend.PROPERTY, ai_mark_blend.TEXT_NAME) == (ai_mark_3d.BLEND_PROPERTY, ai_mark_3d.BLEND_TEXT)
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


def test_a_mark_that_cannot_be_set_stops_the_save(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SIDE.parent))
    saved: list = []
    monkeypatch.setitem(sys.modules, "bpy", _fake_bpy(saved))
    with pytest.raises(RuntimeError, match="unknown 3D route"):      # (MarkError, as main.py imports it)
        blender_main.export({"outputs": {"blend": True}, "route": "unknown"}, types.SimpleNamespace(job_dir=str(tmp_path)))
    assert saved == []


def _calls(tree: ast.AST, name: str) -> list[ast.Call]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == name]


def test_every_blend_saved_by_the_blender_side_is_marked_first():
    for path in sorted(SIDE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            saves = [c.lineno for c in _calls(function, "save_as_mainfile") + _calls(function, "save_mainfile")]
            if not saves:
                continue
            marks = [c.lineno for c in _calls(function, "mark")]
            assert marks and min(marks) < min(saves), f"{path.name}:{function.name} saves a .blend before marking it"
    script = WRITERS.read_text(encoding="utf-8")
    assert script.index("    mark_file()\n    bpy.ops.wm.save_as_mainfile") > 0      # create_3d_model's .blend


def test_create_3d_models_script_carries_the_fields():
    from engine.formats.mesh3d.scene import build_scene, blender_script
    import numpy as np

    scene = build_scene({"name": "cube", "parts": [{"name": "box", "shape": "box", "size": [10, 10, 10]}]})
    text = blender_script(scene, np.zeros(3))
    marked = json.loads(text.split('MARK = json.loads(r"""', 1)[1].split('""")', 1)[0])
    assert marked == {"property": ai_mark_3d.BLEND_PROPERTY, "text": ai_mark_3d.BLEND_TEXT,
                      "fields": ai_mark_3d.blend_fields("library")}
    compile(text, "model_blender.py", "exec")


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
