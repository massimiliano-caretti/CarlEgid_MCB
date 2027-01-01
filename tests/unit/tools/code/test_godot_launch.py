"""A Godot line that would never end is answered before it runs (engine/tools/code/godot_launch.py)."""
from __future__ import annotations

import pytest

from engine.tools.code.godot_launch import refusal


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "game").mkdir()
    (tmp_path / "game" / "project.godot").write_text("config_version=5\n")
    return tmp_path


@pytest.mark.parametrize("line", ["godot", "godot --headless --path .", "godot4 -e", "mkdir -p new && cd new && godot --headless",
                                  "godot --headless --path=missing", "~/.local/bin/godot --headless"])
def test_without_a_project_the_file_to_write_is_named(folder, line):
    assert "no project.godot" in refusal(line, folder)


@pytest.mark.parametrize("line, what", [("cd game && godot --headless", "the game"), ("godot --path game", "the game"),
                                        ('cd "game" && godot -e', "the Godot editor")])
def test_a_game_or_an_editor_left_open_gets_the_missing_option(folder, line, what):
    said = refusal(line, folder)
    assert what in said and "--quit-after" in said


@pytest.mark.parametrize("line", [
    "godot --version", "which godot && godot --version", "godot --headless --path game --quit-after 60", "timeout 9 godot",
    "godot --headless --path game --check-only --script res://a.gd", "godot --headless --path game --import",
    "godot --headless --path game --export-release Linux out", "godot --headless -s tool.gd", "godot --path $GAME",
    "nohup godot --path game &", "echo godot", "grep -r godot .", "ls godot", "", "printf x > project.godot; godot --quit"])
def test_every_other_line_runs(folder, line):
    assert refusal(line, folder) == ""


def test_an_unknown_folder_is_left_to_the_run():
    assert refusal("godot", None) == ""
