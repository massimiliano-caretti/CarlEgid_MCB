"""
A written file is never said to have "no errors" when nobody checked it (diagnostics.report), and Godot's files are
checked: scripts by Godot itself in the sandbox, scenes and resources by their structure (godot_files.py).
"""

from __future__ import annotations

import pytest

from engine.coding.analysis import diagnostics, godot_files

needs_godot = pytest.mark.skipif(not godot_files.available(), reason="needs Godot and bubblewrap")

SCENE = """[gd_scene load_steps=3 format=3 uid="uid://abc"]

[ext_resource type="Script" path="res://hero.gd" id="1_x"]

[sub_resource type="RectangleShape2D" id="Shape_1"]
size = Vector2(40, 80)

[node name="Hero" type="CharacterBody2D"]
script = ExtResource("1_x")

[node name="Body" type="CollisionShape2D" parent="."]
shape = SubResource("Shape_1")

[node name="Arm" type="Node2D" parent="Body"]

[node name="Hand" type="Node2D" parent="Body/Arm" groups=["a", "b"]]
"""


# --------------------------------------------------------------------------- #
# What is said of a file
# --------------------------------------------------------------------------- #

def test_only_a_checked_file_is_said_to_have_no_errors(tmp_path):
    say = lambda name, text="x": diagnostics.report(tmp_path / name, [], text)
    assert say("a.py") == say("a.json") == say("notes.md") == diagnostics.CLEAN
    unknown = say("a.vb")
    assert "Not checked" in unknown and ".vb" in unknown and "no errors" not in unknown
    parsed = say("a.go", "package main\n\nfunc main() {}\n")
    assert parsed in (diagnostics.SYNTAX_ONLY, diagnostics.NO_CHECKER.format(suffix=".go"))
    assert diagnostics.report(tmp_path / "a.vb", ["a.vb:1: broken"], "x").startswith("WARNING")


@pytest.mark.asyncio
async def test_without_godot_a_script_is_not_checked_and_no_error_is_made_up(tmp_path, monkeypatch):
    monkeypatch.setattr(godot_files, "available", lambda: "")
    script = tmp_path / "a.gd"
    script.write_text("extends Node\n")
    assert await diagnostics.diagnose_file(script) == []                   # a candidate is not refused for it
    assert "Not checked" in diagnostics.report(script, [], "extends Node\n")


# --------------------------------------------------------------------------- #
# Scenes
# --------------------------------------------------------------------------- #

def problems(tmp_path, text, name="a.tscn"):
    return godot_files.scene_problems(tmp_path / name, text)


def test_a_good_scene_and_a_good_resource_pass(tmp_path):
    assert problems(tmp_path, SCENE) == []
    assert problems(tmp_path, '[gd_resource type="Theme" format=3]\n\n[resource]\ndefault_font_size = 20\n', "a.tres") == []


@pytest.mark.parametrize("old, new, words", [
    ('[gd_scene load_steps=3 format=3 uid="uid://abc"]', '[gd_resource type="PackedScene"]', "starts with [gd_scene"),
    ('SubResource("Shape_1")', 'SubResource("Shape_2")', "Shape_2"),
    ('SubResource("Shape_1")', 'sub_resource(RectangleShape2D)', 'SubResource("id")'),
    ('ExtResource("1_x")', 'ExtResource("9")', "ext_resource"),
    ('type="CollisionShape2D" parent="."', 'type="CollisionShape2D" parent=".."', "is not a node above"),
    ('type="CollisionShape2D" parent="."', 'type="CollisionShape2D"', "needs a parent"),
    ('type="CharacterBody2D"]', 'type="CharacterBody2D" parent="."]', "root"),
    ('parent="Body/Arm"', 'parent="Arm"', "is not a node above"),
])
def test_what_godot_would_refuse_is_named_with_its_line(tmp_path, old, new, words):
    found = problems(tmp_path, SCENE.replace(old, new))
    assert found and words in " ".join(found) and found[0].startswith("a.tscn:")


def test_nodes_in_a_resource_are_a_scene_with_the_wrong_name(tmp_path):
    found = problems(tmp_path, '[gd_resource type="PackedScene"]\n\n[node name="A" type="Node"]\n', "hero.tres")
    assert len(found) == 1 and ".tscn" in found[0]


def test_children_of_another_scene_and_long_strings_are_left_alone(tmp_path):
    inherited = '[gd_scene format=3]\n[ext_resource type="PackedScene" path="res://b.tscn" id="1"]\n' \
                '[node name="A" instance=ExtResource("1")]\n[node name="B" type="Node" parent="Deep/Inside"]\n'
    assert problems(tmp_path, inherited) == []
    under = '[gd_scene format=3]\n[ext_resource type="PackedScene" path="res://b.tscn" id="1"]\n' \
            '[node name="A" type="Node"]\n[node name="Car" parent="." instance=ExtResource("1")]\n' \
            '[node name="B" type="Node" parent="Car/Wheel"]\n[node name="L" type="Label" parent="."]\n' \
            'text = "first\n[node name=\\"x\\"]\nlast"\n'
    assert problems(tmp_path, under) == []


# --------------------------------------------------------------------------- #
# Scripts
# --------------------------------------------------------------------------- #

@pytest.fixture
def project(tmp_path):
    (tmp_path / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="t"\n\n[autoload]\nGame="*res://game.gd"\n\n[input]\n'
        'jump={\n"deadzone": 0.5,\n"events": []\n}\n')
    (tmp_path / "game.gd").write_text("extends Node\nvar score := 0\n")
    (tmp_path / "hero.gd").write_text("class_name Hero\nextends Node2D\nvar hp: int = 3\n")
    return tmp_path


async def check(folder, body):
    script = folder / "a.gd"
    script.write_text(body)
    return await diagnostics.diagnose_file(script)


@needs_godot
@pytest.mark.asyncio
async def test_godot_names_the_errors_of_a_script(project):
    found = await check(project, "extends CharacterBody2D\nvar velocity: Vector2\nfunc _ready() -> void:\n\tfly()\n")
    assert [line.split(":")[1] for line in found] == ["2", "4"] and "redefined" in found[0]


@needs_godot
@pytest.mark.asyncio
async def test_the_projects_classes_and_autoloads_are_known_and_a_file_to_come_is_no_error(project):
    good = "extends Node\nfunc _ready() -> void:\n\tvar h := Hero.new()\n\tGame.score += h.hp\n"
    assert await check(project, good) == []
    assert await check(project, good + '\tvar later := preload("res://later.tscn")\n\tadd_child(later.instantiate())\n') == []
    assert await check(project, "extends Node\nvar x := Unknown.new()\n") != []
    (project / "Other.cs").write_text("public partial class Unknown : Godot.Node {}")
    assert await check(project, "extends Node\nvar x := Unknown.new()\n") == []       # C#: the copy cannot tell


@needs_godot
@pytest.mark.asyncio
async def test_a_script_is_checked_never_run(project):
    marker = project / "ran.txt"
    body = f'extends Node\nstatic var x := _go()\nstatic func _go() -> int:\n\tvar f := FileAccess.open("{marker}", ' \
           f'FileAccess.WRITE)\n\tif f: f.store_string("ran")\n\treturn 1\n'
    assert await check(project, body) == [] and not marker.exists()


@needs_godot
@pytest.mark.asyncio
async def test_an_input_action_nobody_defined_is_named(project):
    body = 'extends Node\nfunc _process(_d: float) -> void:\n\tif Input.is_action_pressed("{0}"):\n\t\tpass\n'
    assert await check(project, body.replace("{0}", "jump")) == []
    assert await check(project, body.replace("{0}", "ui_left")) == []
    found = await check(project, body.replace("{0}", "shift"))
    assert len(found) == 1 and found[0].startswith("a.gd:3:") and '"shift"' in found[0]
    (project / "keys.gd").write_text('extends Node\nfunc _ready() -> void:\n\tInputMap.add_action("shift")\n')
    assert await check(project, body.replace("{0}", "shift")) == []


def test_what_the_copy_cannot_tell_takes_its_consequences_along():
    line = "SCRIPT ERROR: Parse Error: {}\n          at: GDScript::reload (res://{}:{})\n"
    follows = line.format('Cannot infer the type of "h" variable because the value doesn\'t have a set type.', "a.gd", 8)
    unknown = line.format('Identifier "Game" not declared in the current scope.', "a.gd", 7)
    assert godot_files.read_errors(unknown + follows, "a.gd", ["Game"], False) == []
    assert len(godot_files.read_errors(unknown + follows, "a.gd", [], False)) == 2
    assert godot_files.read_errors(unknown, "b.gd", [], False) == []                  # another script's error


@pytest.mark.parametrize(("name", "clean"), [("a.py", True), ("notes.md", True), ("a.vb", False), ("a.lua", False)])
def test_the_diagnostics_line_says_no_problems_only_for_a_checked_type(tmp_path, name, clean):
    from engine.coding.analysis.diagnostics import nothing_found

    path = tmp_path / name
    path.write_text("x = 1\n", encoding="utf-8")
    assert (nothing_found(path) == "no problems.") is clean
    assert nothing_found(tmp_path / "gone.py") == "no problems."


# --------------------------------------------------------------------------- #
# project.godot
# --------------------------------------------------------------------------- #

PROJECT = """; the project
config_version=5

[application]

config/name="Coins; [and] more = fun"
run/main_scene="res://main.tscn"
config/features=PackedStringArray("4.8", "Mobile")

[input]

jump={
"deadzone": 0.5,
"events": [Object(InputEventKey,"resource_local_to_scene":false,"keycode":32)
]
}

[rendering]

environment/defaults/default_clear_color=Color(0.1, 0.1, 0.2, 1)
textures/vram_compression/import_etc2_astc=true
"""


def project_problems(tmp_path, text):
    return godot_files.project_problems(tmp_path / "project.godot", text)


def test_a_good_project_has_no_problems(tmp_path):
    assert project_problems(tmp_path, PROJECT) == []


def test_what_godot_cannot_read_or_run_is_said(tmp_path):
    bare, = project_problems(tmp_path, PROJECT.replace('"Coins; [and] more = fun"', "Coins"))
    assert bare.startswith("project.godot:6:") and "quotes" in bare
    missing, = project_problems(tmp_path, PROJECT.replace('run/main_scene="res://main.tscn"\n', ""))
    assert "run/main_scene" in missing
    loose, = project_problems(tmp_path, PROJECT + "this is my game\n")
    assert "Godot cannot read the file" in loose


@pytest.mark.asyncio
async def test_a_written_project_file_is_checked(tmp_path):
    path = tmp_path / "project.godot"
    path.write_text("config_version=5\n[options]\nmigrations=v4.2,stable\n")
    found = await diagnostics.diagnose_file(path)
    assert len(found) == 2 and diagnostics.report(path, found, "").startswith("WARNING")
    path.write_text(PROJECT)
    assert diagnostics.report(path, await diagnostics.diagnose_file(path), PROJECT) == diagnostics.CLEAN
