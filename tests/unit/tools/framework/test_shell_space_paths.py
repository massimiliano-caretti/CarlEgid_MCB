"""
Paths with spaces (a project or CarlEgid itself in "~/PYTHON CODE/..."): an unquoted path in a shell command is split
in two by bash. The shell tool tells the model how to fix the command when that made it fail; tool outputs that report
a file give its quoted form; file tools accept a path pasted with its quotes (engine/tools/framework/base.py).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.tools.framework.base import path_note, resolve_target, shell_path, space_path_hint, unquoted_paths_with_spaces

WORKSPACE = "/home/me/PYTHON CODE/CarlEgid_MCB/data/workspace/6407b2cd"


@pytest.mark.parametrize("command, flagged", [
    (f"ls {WORKSPACE}/outputs", True),
    (f"cp {WORKSPACE}/shot.png /tmp && ls", True),
    (f'ls "{WORKSPACE}/outputs"', False),
    (f"ls '{WORKSPACE}/outputs'", False),
    ("ls /home/me/PYTHON\\ CODE/CarlEgid_MCB/data/workspace/6407b2cd", False),
    ("ls outputs/ && file outputs/shot.png", False),
    (f'echo "a b" && ls {WORKSPACE}', True),                    # a closed quote before does not protect the path
])
def test_unquoted_paths_with_spaces_are_found(command, flagged):
    found = unquoted_paths_with_spaces(command, [WORKSPACE, None, "/tmp/no-spaces"])
    assert (found == [WORKSPACE]) is flagged


def test_the_hint_appears_only_when_the_split_path_made_the_command_fail():
    command = f"ls {WORKSPACE}/outputs"
    hint = space_path_hint(command, "ls: cannot access '/home/me/PYTHON': No such file or directory", [WORKSPACE])
    assert "without quotes" in hint and f'"{WORKSPACE}/file.txt"' in hint and "read_file" in hint
    assert space_path_hint(command, "Permission denied", [WORKSPACE]) == ""
    assert space_path_hint(f'ls "{WORKSPACE}"', "No such file or directory", [WORKSPACE]) == ""


def test_tool_outputs_and_file_tools_handle_quotes(tmp_path):
    spaced = tmp_path / "My Project" / "shot.png"
    assert "'" in path_note(spaced) and str(spaced) in path_note(spaced)
    assert path_note(tmp_path / "plain.png") == ""
    assert shell_path("/a b/c") == "'/a b/c'"
    assert resolve_target(f'"{spaced}"', Path("/")) == Path(str(spaced))
    assert resolve_target(f"'{spaced}'", Path("/")) == Path(str(spaced))
    assert resolve_target("notes.txt", tmp_path) == tmp_path / "notes.txt"
