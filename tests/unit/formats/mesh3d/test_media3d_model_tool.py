"""
create_3d_model (engine/tools/media/model3d.py, engine/formats/mesh3d/scene.py): a cube for a printer (STL round trip,
1000 mm^3, on the bed), a puppet for Blender (GLB / OBJ with named, coloured parts, a Blender script with real
primitives), a readable 3MF, the printability flags, the optional programs (Blender, slicer) with a clear message
when missing, a multi-turn ChatRunner turn where a scripted model calls the tool, and the tool selection: the tool is
offered by keyword only, so the prompt of an unrelated turn is byte-identical with and without it.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.formats.mesh3d import scene as sc
from engine.formats.mesh3d.mesh import part_stats
from engine.formats.mesh3d.readers import read_model

CUBE = {"name": "cube", "parts": [{"name": "cube", "shape": "box", "size": [10, 10, 10], "color": "red"}]}
PUPPET = {"name": "puppet", "parts": [
    {"name": "body", "shape": "ellipsoid", "size": [24, 18, 40], "position": [0, 0, 40], "color": "blue"},
    {"name": "head", "shape": "sphere", "radius": 11, "position": [0, 0, 70], "color": "skin"},
    {"name": "eye L", "shape": "sphere", "radius": 2, "position": [-4, -10, 72], "color": "black"},
    {"name": "eye R", "shape": "sphere", "radius": 2, "position": [4, -10, 72], "color": "black"},
    {"name": "arm L", "shape": "capsule", "radius": 3.5, "height": 30, "position": [-15, 0, 44], "rotation": [0, -20, 0], "color": "skin"},
    {"name": "arm R", "shape": "capsule", "radius": 3.5, "height": 30, "position": [15, 0, 44], "rotation": [0, 20, 0], "color": "skin"},
    {"name": "leg L", "shape": "cylinder", "radius": 4.5, "height": 24, "position": [-6, 0, 12], "color": "brown"},
    {"name": "leg R", "shape": "cylinder", "radius": 4.5, "height": 24, "position": [6, 0, 12], "color": "brown"},
]}


def make_context(services, conversation_id="model3d"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments, conversation_id="model3d"):
    from engine.tools.media.model3d import Create3DModelTool

    context = make_context(services, conversation_id)
    return asyncio.run(Create3DModelTool().run(arguments, context)), context


# --------------------------------------------------------------------------- #
# Generator
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("spec", [
    {"shape": "box", "size": [10, 20, 5]}, {"shape": "cylinder", "radius": 5, "height": 12},
    {"shape": "cone", "radius": 6, "height": 10}, {"shape": "cone", "radius": 6, "radius_top": 2, "height": 10},
    {"shape": "sphere", "radius": 7}, {"shape": "ellipsoid", "size": [10, 6, 4]}, {"shape": "torus", "radius": 10, "tube": 3},
    {"shape": "capsule", "radius": 4, "height": 20}, {"shape": "capsule", "radius": 4, "height": 8},
    {"shape": "extrude", "points": [[0, 0], [20, 0], [20, 5], [5, 5], [5, 20], [0, 20]], "height": 4},
    {"shape": "revolve", "profile": [[4, 0], [8, 10], [3, 20]]}, {"shape": "cylinder", "size": [10, 6, 8]},
])
def test_every_primitive_is_watertight_outward_and_clean(spec):
    part = sc.build_scene({"parts": [spec]}).parts[0]
    stats = part_stats(sc.Part(part.name, part.vertices, part.faces))
    assert stats.watertight and stats.oriented and not stats.inverted and stats.degenerate == 0, (spec, stats)
    assert stats.volume > 0


def test_primitive_volumes_match_the_formulas():
    def volume(spec):
        part = sc.build_scene({"parts": [spec]}, segments=256).parts[0]
        return part_stats(sc.Part("p", part.vertices, part.faces)).volume
    assert volume({"shape": "box", "size": 10}) == pytest.approx(1000.0)
    assert volume({"shape": "sphere", "radius": 10}) == pytest.approx(4 / 3 * np.pi * 1000, rel=2e-3)
    assert volume({"shape": "cylinder", "radius": 5, "height": 10}) == pytest.approx(np.pi * 250, rel=2e-3)
    assert volume({"shape": "torus", "radius": 10, "tube": 2}) == pytest.approx(2 * np.pi ** 2 * 10 * 4, rel=5e-3)


def test_rotation_and_position():
    part = sc.build_scene({"parts": [{"shape": "box", "size": [20, 2, 2], "position": [5, 0, 30], "rotation": [0, 0, 90]}]}).parts[0]
    low, high = part.vertices.min(axis=0), part.vertices.max(axis=0)
    assert np.allclose(high - low, [2, 20, 2]) and np.allclose((low + high) / 2, [5, 0, 30])


@pytest.mark.parametrize("scene, message", [
    ({"parts": [{"shape": "pyramid"}]}, "unknown shape"), ({"parts": [{"shape": "box", "size": [-1, 2, 3]}]}, "size"),
    ({"parts": []}, "non-empty"), ({"parts": [{"shape": "torus", "radius": 2, "tube": 3}]}, "tube radius"),
    ({"parts": [{"shape": "extrude", "points": [[0, 0], [10, 10], [10, 0], [0, 10]], "height": 2}]}, "not simple|no area"),
])
def test_scene_errors_are_explained(scene, message):
    with pytest.raises(sc.SceneError, match=message):
        sc.build_scene(scene)


def test_printability_flags():
    build = (220, 220, 250)
    cube = sc.printability(sc.build_scene(CUBE), build)
    assert cube.fits and cube.open_parts == [] and not cube.thin and cube.overhang == pytest.approx(0.0)
    assert not cube.floating and not cube.overlapping
    big = sc.printability(sc.build_scene({"parts": [{"shape": "box", "size": [300, 10, 10]}]}), build)
    assert not big.fits and "DOES NOT FIT" in big.text(build, 0.8, 45)
    thin = sc.printability(sc.build_scene({"parts": [{"name": "plate", "shape": "box", "size": [20, 20, 0.5]}]}), build, 0.8)
    assert thin.thin == [("plate", 0.5)]
    floating = sc.printability(sc.build_scene({"parts": [{"name": "base", "shape": "box", "size": 10},
                                                         {"name": "moon", "shape": "sphere", "radius": 3, "position": [0, 0, 40]}]}), build)
    assert floating.floating == ["moon"]
    puppet = sc.printability(sc.build_scene(PUPPET), build)
    assert puppet.overlapping and puppet.overhang > 0 and len(puppet.watertight) == len(PUPPET["parts"])
    assert "slicers union overlapping parts" in puppet.text(build, 0.8, 45)


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

def test_cube_for_a_printer_round_trips(services):
    result, context = run_tool(services, {"scene": CUBE, "formats": ["stl", "3mf"]})
    assert result.ok, result.output
    names = {f.name for f in result.files}
    assert names == {"cube.stl", "cube.3mf", "cube_preview.png"}
    stl = read_model(context.workspace / "outputs" / "cube.stl")
    stats = part_stats(stl.parts[0])
    assert stats.watertight and stats.volume == pytest.approx(1000.0, rel=1e-5)
    assert stats.bbox_min[2] == pytest.approx(0.0) and np.allclose(stats.size, (10, 10, 10), atol=1e-4)
    assert np.allclose(np.add(stats.bbox_min, stats.bbox_max)[:2] / 2, (110, 110), atol=1e-4)       # middle of the bed
    three_mf = read_model(context.workspace / "outputs" / "cube.3mf")
    assert three_mf.units == "mm" and three_mf.parts[0].color[0] > 0.8
    assert "Printability" in result.output and "fits the build volume" in result.output
    assert "not sculpted" in result.output
    assert (context.workspace / "outputs" / "cube_preview.png").stat().st_size > 0


def test_puppet_for_blender(services):
    result, context = run_tool(services, {"scene": PUPPET, "formats": ["glb", "obj", "blender"]})
    assert result.ok, result.output
    outputs = context.workspace / "outputs"
    glb = read_model(outputs / "puppet.glb")
    assert [p.name for p in glb.parts] == [p["name"] for p in PUPPET["parts"]]
    assert glb.units == "m" and glb.up_axis == "Y"
    height = max(p.vertices[:, 1].max() for p in glb.parts) - min(p.vertices[:, 1].min() for p in glb.parts)
    assert height == pytest.approx(0.081, abs=1e-3)                        # 81 mm tall, in metres, Y up
    head = next(p for p in glb.parts if p.name == "head")
    assert head.color[:3] == pytest.approx((0xF1 / 255, 0xC7 / 255, 0xA1 / 255), abs=1e-3)
    obj = read_model(outputs / "puppet.obj")
    assert {p.name for p in obj.parts} == {p["name"] for p in PUPPET["parts"]} and all(p.color for p in obj.parts)
    script = (outputs / "puppet_blender.py").read_text()
    compile(script, "puppet_blender.py", "exec")
    assert "primitive_uv_sphere_add" in script and "primitive_cylinder_add" in script and "from_pydata" in script
    parts = json.loads(script.split('PARTS = json.loads(r"""')[1].split('""")')[0])
    assert parts[1]["name"] == "head" and parts[1]["params"]["radius"] == pytest.approx(0.011)
    assert "No .blend saved: Blender is not installed" in result.output or "Blender saved" in result.output
    assert "Printability" not in result.output and "metres" in result.output


def test_blend_and_gcode_with_the_programs(services, monkeypatch):
    from engine.formats.mesh3d import programs
    from engine.tools.media import model3d as model3d_tools

    monkeypatch.setattr(programs, "find_blender", lambda configured="": None)
    monkeypatch.setattr(programs, "find_slicer", lambda configured="": None)
    result, _ = run_tool(services, {"scene": CUBE, "formats": ["blender", "gcode"]})
    assert "Blender is not installed" in result.output and "No G-code: no slicer program" in result.output
    commands = []

    async def fake_run(context, command, readable, writable, timeout_s, label):
        commands.append(command)
        target = Path(command[command.index("--") + 1]) if "--" in command else Path(command[command.index("--output") + 1])
        target.write_text("made by a fake program")
        return SimpleNamespace(code=0, output="ok")

    monkeypatch.setattr(programs, "find_blender", lambda configured="": "/opt/blender/blender")
    monkeypatch.setattr(programs, "find_slicer", lambda configured="": ("prusa", "/usr/bin/prusa-slicer"))
    monkeypatch.setattr(model3d_tools, "_run_program", fake_run)
    result, _ = run_tool(services, {"scene": CUBE, "formats": ["blender", "gcode"]}, "model3d-b")
    names = {f.name for f in result.files}
    assert {"cube.blend", "cube.gcode", "cube.stl", "cube_blender.py"} <= names
    assert "--disable-autoexec" in commands[0] and commands[1][:2] == ["/usr/bin/prusa-slicer", "--export-gcode"]
    assert "set model3d.slicer_config" in result.output


def test_orcaslicer_gcode_is_delivered_under_the_model_name(services, monkeypatch):
    """Live 2026-12-22: OrcaSlicer wrote plate_1.gcode + result.json into the outputs and the G-code was not found."""
    from engine.formats.mesh3d import programs
    from engine.tools.media import model3d as model3d_tools

    folders = []

    async def fake_run(context, command, readable, writable, timeout_s, label):
        folder = Path(command[command.index("--outputdir") + 1])
        folders.append(folder)
        assert writable == [folder] and (folder / programs.ORCA_DEFAULTS_NAME).is_file()
        (folder / "plate_1.gcode").write_text("G28\nG1 Z0.2\nG1 X10 Y10 E1\n")
        (folder / "result.json").write_text('{"return_code": 0}')
        return SimpleNamespace(code=0, output="Error: unable to open display")

    monkeypatch.setattr(programs, "find_slicer", lambda configured="": ("orca", "/opt/orca/orca-slicer"))
    monkeypatch.setattr(model3d_tools, "_run_program", fake_run)
    result, _ = run_tool(services, {"scene": CUBE, "formats": ["stl", "gcode"]}, "model3d-orca")
    gcode = next(f for f in result.files if f.suffix == ".gcode")
    assert gcode.name == "cube.gcode" and "G1 X10 Y10 E1" in gcode.read_text() and "sliced by orca-slicer" in result.output
    outputs = gcode.parent
    assert folders[0].parent == outputs and folders[0].name.startswith(".") and not folders[0].exists()
    assert sorted(p.name for p in outputs.iterdir() if p.suffix in (".gcode", ".json")) == ["cube.gcode"]


def test_cura_needs_a_printer_definition():
    from engine.formats.mesh3d.programs import slicer_command

    reason = slicer_command("cura", "/usr/bin/CuraEngine", Path("a.stl"), Path("a.gcode"), "")
    assert isinstance(reason, str) and "slicer_config" in reason


def test_invalid_scene_and_formats_fail_clearly(services):
    result, _ = run_tool(services, {"scene": {"parts": [{"shape": "dodecahedron"}]}})
    assert not result.ok and "unknown shape" in result.output
    result, _ = run_tool(services, {"scene": CUBE, "formats": ["step"]})
    assert not result.ok and "unknown formats" in result.output


def test_registered_with_the_document_policy(services):
    tool = services.tools.get("create_3d_model")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("create_3d_model") == services.permissions.policy_for("create_document") == "auto"


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    """Every text gets the same embedding: every tool scores 1.0, the strongest possible semantic pull."""

    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "summarize this pdf report"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "create_3d_model" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "create_3d_model"]), text, "c1")
    assert "create_3d_model" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["make a 3d file of a cube for my printer", "fammi un cubo per la stampante 3D",
                                  "crea un pupazzo per Blender", "exporte un modèle 3D pour mon imprimante 3D",
                                  "ein Würfel für den 3D-Drucker", "convert part.stl to 3mf"])
def test_3d_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "create_3d_model" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_creates_a_cube(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("create_3d_model"), services.tools.get("inspect_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("create_3d_model", scene=CUBE, formats=["stl", "3mf"], filename="cube"),
                        {"message": {"content": "Here is your 10 mm cube (STL and 3MF), made of one box."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                               message="Make a 3D file of a 10 mm cube for my printer")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        fake.scripts = [call("inspect_file", path=str(services.files.conversation_dir(conversation["id"]))),
                        {"message": {"content": "Done."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                                message="Thanks! Is it watertight?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    attachments = [a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])]
    names = {a.get("name") for a in attachments}
    assert {"cube.stl", "cube.3mf", "cube_preview.png"} <= names
    preview = next(a for a in attachments if a.get("name") == "cube_preview.png")
    assert preview.get("kind") == "image"
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Printability" in tool_messages[0]["content"] and "watertight parts: 1 of 1" in tool_messages[0]["content"]
    # the second turn's request carries the first turn's tool result unchanged (earlier messages are never edited)
    second_request = fake.calls[-2]
    assert any("Printability" in str(m.get("content")) for m in second_request)


def test_the_scene_forms_a_small_model_writes_are_read():
    """Live 2026-11-05 (lfm2.5:8b asked for STL objects): the part list written as Python, the shape nested with its
    type, the file name with its extension."""
    from engine.formats.mesh3d.scene import build_scene
    from engine.tools.media.model3d import _stem

    python = "[{'shape': 'box', 'size': [30, 20, 5]}, {'shape': 'cylinder', 'radius': 4, 'height': 10}]"
    assert [part.name for part in build_scene(python).parts] == ["box 1", "cylinder 2"]
    nested = {"parts": [{"name": "cube_20mm", "shape": {"size": [20, 20, 20], "type": "box"}}]}
    assert [part.name for part in build_scene(nested).parts] == ["cube_20mm"]
    assert _stem("cube_20mm.stl") == "cube_20mm" and _stem("vaso alto") == "vaso_alto"


def test_her_live_call_makes_a_printable_stl(services):
    """The keychain call lfm2.5:8b wrote (2026-11-05), run as it came: an STL file is made."""
    import asyncio

    from engine.tools.media.model3d import Create3DModelTool

    arguments = {"scene": "[{'shape': 'box', 'size': [30, 20, 5]}, {'shape': 'cylinder', 'radius': 4, 'height': 10, "
                          "'position': [15, -10, 2]}]", "filename": "portachiavi.stl", "formats": ["stl"]}
    result = asyncio.run(Create3DModelTool().run(arguments, make_context(services)))
    assert result.ok, result.output
    stl = [path for path in result.files if path.name == "portachiavi.stl"]
    assert stl and stl[0].read_bytes()[:5] in (b"solid", stl[0].read_bytes()[:5]) and stl[0].stat().st_size > 84
