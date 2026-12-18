"""
Objects the library does not know, built from Blender code the model writes (TODO_LIST OBJ-1), without Blender:
  - the code's rules: what it may import and touch, SIZE read without running it; aliases are no way round;
  - the model's answers read: the code block, the size answer, the vision model's yes / no;
  - the generic checks and fixes of what the code made (object_mesh.finish): any object is turned back to Z up and
    front +X when the extents say so, scaled from other units, put on its bottom centre, and refused for disasters
    (budget, overlapping faces, proportions that contradict the size) with the numbers;
  - the attempts (object_build): a failure goes back to the model with its reason and the Blender API fact behind
    it, a passed object is kept and the same request gives the same bytes without asking the model again, a failure
    is never kept and the note says a placeholder stands in;
  - the composer uses a generated object at its own size, from its checked file, with route "code".
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.formats.scene3d import object_build, object_code
from engine.formats.scene3d.blender_side import code_rules, object_mesh
from engine.formats.scene3d.blender_side.kits import snippet_parts
from engine.formats.scene3d.blender_side.kits.lib_parts import parts_bounds
from engine.formats.scene3d.blender_side.kits.meshes import box, cylinder

GOOD = '''import bpy
import math

SIZE = (0.4, 0.3, 0.8)


def build(rng):
    part("cylinder", "body", (0.3, 0.3, 0.7), at=(0, 0, 0.35), material="metal", color=(0.8, 0.1, 0.1))
    bpy.ops.mesh.primitive_cube_add(size=0.1, location=(0.15, 0, 0.5))
    obj = bpy.context.active_object
    obj["material"] = "metal"
'''


# --------------------------------------------------------------------------- #
# The code's rules
# --------------------------------------------------------------------------- #

def test_good_code_passes_and_its_size_is_read_without_running_it():
    assert code_rules.check(GOOD) == []
    assert code_rules.declared_size(GOOD) == (0.4, 0.3, 0.8)


@pytest.mark.parametrize("line, words", [
    ("import os", "import os is not allowed"),
    ("import engine.formats", "import engine.formats is not allowed"),
    ("from subprocess import run", "from subprocess import is not allowed"),
    ("from . import x", "from . import is not allowed"),
    ("x = open('/etc/passwd')", "open is not allowed"),
    ("eval('1')", "eval is not allowed"),
    ("getattr(bpy, 'app')", "getattr is not allowed"),
    ("bpy.ops.wm.quit_blender()", "bpy.ops.wm is not allowed"),
    ("o = bpy.ops\no.wm.save_mainfile()", "o.wm is not allowed"),
    ("bpy.data.texts.new('x')", "bpy.data.texts is not allowed"),
    ("bpy.app.handlers.frame_change_pre.append(print)", "bpy.app is not allowed"),
    ("x = (1).__class__", "attribute __class__ is not allowed"),
    ("bpy.context.scene.render.filepath = '/tmp/x'", "bpy.context.scene.render is not allowed"),
])
def test_what_reaches_beyond_the_objects_meshes_is_refused(line, words):
    problems = code_rules.check(GOOD + "\n" + line + "\n")
    assert any(words in problem for problem in problems), problems


def test_a_missing_build_or_size_and_bad_sizes_are_named():
    assert "def build(rng): is missing" in " ".join(code_rules.check("SIZE = (1, 1, 1)\n"))
    assert "SIZE = (length, depth, height) is missing" in code_rules.check("def build(rng):\n    pass\n")
    assert "three numbers" in " ".join(code_rules.check("SIZE = (1, 2)\ndef build(rng):\n    pass\n"))
    assert "written out" in " ".join(code_rules.check("SIZE = (a, 1, 1)\ndef build(rng):\n    pass\n"))
    assert "outside" in " ".join(code_rules.check("SIZE = (100, 1, 1)\ndef build(rng):\n    pass\n"))
    assert code_rules.check("def build(:\n")[0].startswith("line 1: syntax error")


# --------------------------------------------------------------------------- #
# The model's answers
# --------------------------------------------------------------------------- #

def test_the_answers_are_read():
    assert object_code.extract("Here:\n```python\nSIZE = (1, 1, 1)\n```\nand ```\nx\n```") == "SIZE = (1, 1, 1)\n"
    assert object_code.extract("SIZE = (1, 1, 1)\ndef build(rng): pass") .startswith("SIZE")
    assert object_code.extract("I cannot do that.") == ""
    assert object_code.parse_size('{"length": 0.45, "depth": 0.3, "height": 0.8}') == (0.45, 0.3, 0.8)
    assert object_code.parse_size("about 1.4 x 0.6 x 0.65 m") == (1.4, 0.6, 0.65)
    assert object_code.parse_size('{"length": 0, "depth": 1, "height": 1}') is None
    assert object_code.parse_size("no idea") is None
    assert object_code.verdict("YES") == (True, "")
    assert object_code.verdict("No. It is a plain grey box.") == (False, "It is a plain grey box.")
    assert object_code.verdict("Maybe a lamp?")[0] is None


def test_the_prompts_carry_the_contract_and_the_api_fact_behind_an_error():
    first = object_code.prompt("idrante rosso", ("metal", "wood"), (0.45, 0.3, 0.8))
    assert "SIZE = (0.45, 0.3, 0.8)" in first and "its front towards +X" in first and "metal, wood" in first
    assert "part(shape, name, size" in first
    fix = object_code.fix_prompt("idrante", "x = 1", ["Blender stopped at line 3: TypeError: 'set' object is not "
                                                      "subscriptable"])
    assert "bpy.context.active_object" in fix and "x = 1" in fix
    assert "Note:" not in object_code.fix_prompt("idrante", "x = 1", ["something else"])


def test_the_key_is_the_request_and_only_the_request():
    assert object_code.key("Idrante rosso", 7) == object_code.key("idrante  rosso", 7)
    assert object_code.key("idrante rosso", 7) != object_code.key("idrante rosso", 8)
    assert object_code.key("idrante rosso", 7) != object_code.key("idrante blu", 7)


# --------------------------------------------------------------------------- #
# The generic checks and fixes (object_mesh.finish)
# --------------------------------------------------------------------------- #

def _part(name, mesh, **more):
    return {"name": name, "material": "metal", "color": (0.5, 0.5, 0.5), "smooth": False,
            "verts": [list(v) for v in mesh[0]], "faces": [list(f) for f in mesh[1]], **more}


def _extent(result):
    points = [p for part in result["parts"] for p in part["verts"]]
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    return low, [h - lo for lo, h in zip(low, high)]


def test_an_object_built_as_asked_is_only_put_on_its_bottom_centre():
    parts = [_part("body", box(1.2, 0.5, 0.6, (3.0, 2.0, 0.8)))]
    result, problems = object_mesh.finish(parts, (1.2, 0.5, 0.6), ("metal",))
    assert problems == [] and result["fixes"] == ["moved so its origin is at the bottom centre"]
    low, extent = _extent(result)
    assert extent == pytest.approx([1.2, 0.5, 0.6]) and low == pytest.approx([-0.6, -0.25, 0.0])


@pytest.mark.parametrize("built, fix", [
    ((0.3, 1.2, 0.6), "turned a quarter about Z: its front faced -Y"),
    ((1.2, 0.6, 0.3), "stood up: it was built with Y up"),
    ((0.6, 0.3, 1.2), "turned a quarter about Y: it was built along Z"),
])
def test_an_object_built_on_another_axis_is_turned_to_z_up_and_front_x(built, fix):
    parts = [_part("body", box(*built, (0.0, 0.0, 0.0)))]
    result, problems = object_mesh.finish(parts, (1.2, 0.3, 0.6), ("metal",))
    assert problems == [] and fix in result["fixes"]
    assert _extent(result)[1] == pytest.approx([1.2, 0.3, 0.6])


def test_axes_asked_at_alike_sizes_keep_the_front_the_code_built():
    # asked 0.15 long and 0.2 deep, built 0.32 along X with its spout at +X (measured 2026-12-18): the footprint asked
    # is too square to tell a turn from proportions a little off, so the code's own front (+X) is kept
    body, spout = box(0.24, 0.17, 0.2, (0.0, 0.0, 0.1)), box(0.08, 0.03, 0.03, (0.16, 0.0, 0.1))
    result, problems = object_mesh.finish([_part("body", body), _part("spout", spout)], (0.15, 0.2, 0.18))
    assert problems == [] and not any("turned" in fix or "stood" in fix for fix in result["fixes"])
    tip = max(p[0] for p in next(part for part in result["parts"] if part["name"] == "spout")["verts"])
    assert tip == pytest.approx(max(p[0] for part in result["parts"] for p in part["verts"])) and tip > 0


def test_a_round_object_is_not_turned_for_nothing_and_centimetres_are_scaled():
    parts = [_part("body", cylinder(20.0, 80.0, (0.0, 0.0, 0.0), 24))]          # built in centimetres
    result, problems = object_mesh.finish(parts, (0.4, 0.4, 0.8), ("metal",))
    assert problems == [] and not any("turned" in fix or "stood" in fix for fix in result["fixes"])
    assert any(fix.startswith("built at 100 times its declared size") for fix in result["fixes"])
    assert _extent(result)[1] == pytest.approx([0.4, 0.4, 0.8], rel=1e-3)


def test_disasters_are_refused_with_their_numbers():
    flat = [_part("sheet", ([(0, 0, 0), (1, 0, 0), (2, 0, 0)], [(0, 1, 2)]))]
    assert "faces have no area" in " ".join(object_mesh.finish(flat, (1, 1, 1))[1])
    fan = _part("fan", ([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1)],
                        [(0, 1, 2), (0, 1, 3), (0, 1, 4)]))
    assert "shared by more than two faces" in " ".join(object_mesh.finish([fan], (1, 2, 1))[1])
    assert object_mesh.finish([], (1, 1, 1))[1] == ["the code made no mesh with faces (nothing to show)"]
    nan = [_part("bad", ([(0, 0, float("nan")), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)]))]
    assert "not finite" in object_mesh.finish(nan, (1, 1, 1))[1][0]
    big = [_part("grid", ([(i, j, (i + j) % 2) for i in range(160) for j in range(160)],
                          [(i * 160 + j, i * 160 + j + 1, (i + 1) * 160 + j + 1, (i + 1) * 160 + j)
                           for i in range(159) for j in range(159)]))]
    assert "over the budget" in " ".join(object_mesh.finish(big, (1, 1, 1))[1])


def test_a_shape_whose_proportions_differ_from_its_size_keeps_its_shape_inside_that_size():
    tall = [_part("body", box(0.2, 0.2, 2.0))]
    result, problems = object_mesh.finish(tall, (1.0, 1.0, 1.0), ("metal",))
    assert problems == [] and result["size"] == pytest.approx([0.1, 0.1, 1.0])
    assert "its proportions differ from the size asked (1 x 1 x 1 m): scaled as a whole to 0.1 x 0.1 x 1 m, its " \
           "shape kept" in result["fixes"]
    assert _extent(result)[1] == pytest.approx([0.1, 0.1, 1.0])
    near = [_part("body", box(1.3, 1.0, 1.0))]                              # within MAX_STRETCH: fitted exactly
    assert _extent(object_mesh.finish(near, (1.0, 1.0, 1.0))[0])[1] == pytest.approx([1.0, 1.0, 1.0])


def test_an_inside_out_closed_part_is_turned_outwards_and_the_bytes_are_stable():
    verts, faces = box(1.0, 1.0, 1.0)
    inside_out = [_part("body", (verts, [tuple(reversed(f)) for f in faces]), color=(2.0, -1.0, 0.5))]
    result, problems = object_mesh.finish(inside_out, (1.0, 1.0, 1.0), ("metal",))
    assert problems == [] and "part 'body' was inside out: its faces turned outwards" in result["fixes"]
    assert result["parts"][0]["color"] == [1.0, 0.0, 0.5]
    again, _ = object_mesh.finish(inside_out, (1.0, 1.0, 1.0), ("metal",))
    assert json.dumps(again, sort_keys=True) == json.dumps(result, sort_keys=True)
    assert object_mesh.finish(inside_out, (1, 1, 1), ())[0]["parts"][0]["material"] == ""   # unknown: the item's


# --------------------------------------------------------------------------- #
# The attempts (object_build), with a fake model, Blender and vision model
# --------------------------------------------------------------------------- #

class _Run:
    def __init__(self, ok, events):
        self.ok, self.events, self.error = ok, events, "" if ok else events[-1]["message"]


def _fake_blender(outcomes: list):
    """Each call: the next outcome ("ok" writes object.json and preview.png, else an error event)."""
    calls = []

    async def run(job: Path, folder: Path):
        calls.append(json.loads(job.read_text()))
        outcome = outcomes.pop(0)
        if outcome == "ok":
            (folder / "object.json").write_text('{"parts":[],"size":[0.4,0.3,0.8]}')
            (folder / "preview.png").write_bytes(b"png")
            return _Run(True, [{"event": "built", "fixes": ["moved so its origin is at the bottom centre"]},
                               {"event": "done"}])
        return _Run(False, [{"event": "error", "kind": "code", "message": outcome, "line": 9}])
    return run, calls


def _fake_model(answers: list):
    asked = []

    async def ask(prompt: str) -> str:
        asked.append(prompt)
        return answers.pop(0)
    return ask, asked


SIZE_ANSWER = '{"length": 0.4, "depth": 0.3, "height": 0.8}'
CODE_ANSWER = f"```python\n{GOOD}```"


def test_a_failure_goes_back_with_its_line_and_a_pass_is_kept(tmp_path):
    ask, asked = _fake_model([SIZE_ANSWER, CODE_ANSWER, CODE_ANSWER])
    run, calls = _fake_blender(["TypeError: 'set' object is not subscriptable", "ok"])
    built = asyncio.run(object_build.build_object("idrante", 7, tmp_path, ask, run, None, None, ("metal",)))
    assert built.ok and built.attempts == 2 and built.size == (0.4, 0.3, 0.8) and built.looked is None
    assert "Blender stopped at line 9 (`bpy.ops.mesh.primitive_cube_add(size=0.1, location=(0.15, 0, 0.5))`)" in asked[2]
    assert "bpy.context.active_object" in asked[2] and "Note:" in asked[2]
    assert calls[0]["size"] == [0.4, 0.3, 0.8] and calls[0]["seed"] == 7 and calls[0]["preview"] == ""
    folder = tmp_path / object_code.key("idrante", 7)
    assert sorted(p.name for p in folder.iterdir()) == ["code.py", "meta.json", "object.json", "preview.png"]
    assert "front +X" in built.note() and "generated geometry" in built.note()
    again = asyncio.run(object_build.build_object("idrante", 7, tmp_path, *_fake_model([])[:1],
                                                  _fake_blender([])[0]))
    assert again.cached and again.sha256 == built.sha256 and again.path.read_bytes() == built.path.read_bytes()


def test_rules_and_the_preview_send_it_back_and_a_last_failure_is_a_said_placeholder(tmp_path):
    bad = "```python\nimport os\n" + GOOD + "```"
    ask, asked = _fake_model([SIZE_ANSWER, bad, CODE_ANSWER, CODE_ANSWER])
    run, _calls = _fake_blender(["ok", "ok"])
    answers = ["NO, it is a red cylinder with a box", "No. Still a plain cylinder."]

    async def look(path, question):
        assert "front-left" in question and path.name == "preview.png"
        return answers.pop(0)

    built = asyncio.run(object_build.build_object("idrante", 7, tmp_path, ask, run, look, None, ("metal",)))
    assert not built.ok and built.attempts == 3
    assert "import os is not allowed" in asked[2] and "does not look like idrante" in asked[3]
    assert built.note().endswith("drawn as a simple placeholder shape") and "vision model" in built.note()
    assert not (tmp_path / object_code.key("idrante", 7) / "meta.json").exists()        # a failure is never kept


def test_no_code_and_no_time_are_placeholders_too(tmp_path):
    ask, _ = _fake_model([SIZE_ANSWER, "Sorry.", "Sorry.", "Sorry."])
    built = asyncio.run(object_build.build_object("x", 1, tmp_path, ask, _fake_blender([])[0]))
    assert not built.ok and built.reason == "the answer had no ```python code block"
    ask, asked = _fake_model([SIZE_ANSWER])
    import time

    late = asyncio.run(object_build.build_object("y", 1, tmp_path, ask, _fake_blender([])[0],
                                                 deadline=time.monotonic()))
    assert not late.ok and late.reason == "no time left for an attempt" and len(asked) == 1


# --------------------------------------------------------------------------- #
# The scene: the composer and the objects kit
# --------------------------------------------------------------------------- #

def _object_file(tmp_path: Path) -> dict:
    result, problems = object_mesh.finish([_part("body", box(0.4, 0.3, 0.7)),
                                           _part("cap", box(0.1, 0.1, 0.1, (0, 0, 0.4)), material="",
                                                 color=(0.2, 0.2, 0.2))], (0.4, 0.3, 0.8), ("metal",))
    assert problems == []
    folder = tmp_path / "k1"
    folder.mkdir()
    path = folder / "object.json"
    path.write_text(json.dumps(result, sort_keys=True, separators=(",", ":")))
    import hashlib

    return {"id": "k1", "size": [0.4, 0.3, 0.8], "path": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def test_the_composer_places_a_generated_object_at_its_own_size_with_route_code(tmp_path):
    from engine.formats.scene3d import plan as plans
    from engine.formats.scene3d.spec import parse_spec

    spec, _ = parse_spec({"seconds": 2, "quality": "preview", "environment": {"kind": "studio"},
                          "objects": [{"name": "idrante rosso"}]})
    before, notes = plans.build_plan(spec, engine="cycles", device="CPU")
    assert "route" not in before and any("not in the object library" in n for n in notes)
    coded = _object_file(tmp_path)
    plan, notes = plans.build_plan(spec, engine="cycles", device="CPU", snippets={"idrante rosso": coded})
    objects = next(step for step in plan["steps"] if step["kit"] == "objects")["params"]
    item = objects["objects"][0]
    assert item["source"] == "snippet" and item["snippet"] == "k1" and item["size"] == pytest.approx([0.4, 0.3, 0.8])
    assert item["color_asked"] is True                                      # "rosso": on its main part
    assert objects["snippets"] == {"k1": {"path": coded["path"], "sha256": coded["sha256"]}}
    assert plan["route"] == "code" and plan["snippets_dir"] == str(tmp_path) and plan["hash"] != before["hash"]
    assert not any("not in the object library" in n for n in notes)
    assert "'idrante rosso' (generated code)" in plan["summary"]["objects"][0]
    assert plan["summary"]["sources"][0]["code"] is True


def test_the_objects_kit_loads_only_the_checked_file(tmp_path):
    coded = _object_file(tmp_path)
    item = {"size": [0.8, 0.6, 1.6], "color": [1.0, 0.0, 0.0], "material": "metal", "color_asked": True}
    parts = snippet_parts.load({"path": coded["path"], "sha256": coded["sha256"]}, item)
    (x0, y0, z0), (x1, y1, z1) = parts_bounds(parts)
    assert (x1 - x0, y1 - y0, z1 - z0) == pytest.approx((0.8, 0.6, 1.6)) and z0 == pytest.approx(0.0)
    body, cap = sorted(parts, key=lambda p: p.name)
    assert body.color == (1.0, 0.0, 0.0) and cap.color == (0.2, 0.2, 0.2) and cap.material == "metal"
    assert snippet_parts.load({"path": coded["path"], "sha256": "0" * 64}, item) is None
    assert snippet_parts.load({"path": str(tmp_path / "missing.json"), "sha256": ""}, item) is None
    assert snippet_parts.load(None, item) is None


def test_a_generated_object_is_a_stylized_source_not_a_missing_one():
    from engine.formats.scene3d.fidelity import gaps

    summary = {"sources": [{"name": "idrante", "key": "primitive", "asset": None, "code": True, "motion": "none"}]}
    assert gaps(summary, "un idrante") == []
    found = gaps(summary, "un idrante realistico")
    assert found and found[0]["reason"] == "stylized" and "Blender code the model wrote" in found[0]["made_from"]


def test_the_tool_side_reads_the_composers_simple_shapes_once_each():
    from engine.tools.media.scene3d_objects import merged, unknown

    plan = {"summary": {"sources": [{"name": "idrante", "key": "primitive", "asset": None},
                                    {"name": "Idrante", "key": "primitive", "asset": None},
                                    {"name": "teapot", "key": "primitive", "asset": {"pack": "polyhaven"}},
                                    {"name": "gatto", "key": "cat", "asset": None}]}}
    assert unknown(plan) == ["idrante"]
    notes = ["'idrante' is not in the object library: drawn as a simple shape", "other"]
    assert merged(notes, ["idrante"]) == ["other"]
    assert unknown(SimpleNamespace(get=lambda *_: {}).get("x") or {}) == []
