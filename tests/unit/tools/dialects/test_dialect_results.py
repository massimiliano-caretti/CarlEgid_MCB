"""
Tool dialects: argument translation both ways and the harness-shaped result texts, rendered from the REAL results of
CarlEgid's tools (run in a temporary project), so a change of a CarlEgid result format that a renderer no longer reads
shows up here (the renderer then falls back to CarlEgid's text, never a guess).
"""

from __future__ import annotations

import asyncio

import pytest

from engine.tools.dialects.opencode import OPENCODE
from engine.tools.dialects.pi import PI
from engine.tools.framework.base import ToolContext

CORE = frozenset({"read_file", "write_file", "edit_file", "multi_edit", "run_shell", "search_code", "find_files",
                  "list_directory"})
SOURCE = "import os\n\ndef f():\n    return 1\n" + "".join(f"x{i} = {i}\n" for i in range(30))


@pytest.fixture()
def project(services, tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text(SOURCE, encoding="utf-8")

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          project_root=root)
    return services, context


def run_standard(dialect, project, name: str, arguments: dict) -> tuple[str, dict, str]:
    """The call translated, run as the CarlEgid tool, its result rendered: (CarlEgid tool, its arguments, text)."""
    services, context = project
    tool, translated = dialect.by_name[name].to_carlegid(arguments, CORE)
    result = asyncio.run(services.tools.get(tool).run(translated, context))
    return tool, translated, dialect.by_target[tool].render(tool, translated, result.output)


# --------------------------------------------------------------------------- #
# Translation
# --------------------------------------------------------------------------- #

def test_pi_arguments_translate_and_come_back():
    cases = [
        ("read", {"path": "a.py", "offset": 5.0, "limit": "10"}, "read_file",
         {"path": "a.py", "start_line": 5, "max_lines": 10}),
        ("bash", {"command": "ls", "timeout": 2.5}, "run_shell", {"command": "ls", "timeout_s": 5}),
        ("edit", {"path": "a.py", "edits": [{"oldText": "a", "newText": "b"}]}, "multi_edit",
         {"path": "a.py", "edits": [{"old_text": "a", "new_text": "b"}]}),
        ("write", {"path": "b/c.txt", "content": "x"}, "write_file", {"path": "b/c.txt", "content": "x"}),
        ("grep", {"pattern": "a.b(", "literal": True, "ignoreCase": True, "context": 2, "glob": "*.py"},
         "search_code", {"pattern": r"a\.b\(", "ignore_case": True, "context_lines": 2, "glob": "*.py",
                         "options": "limit=100"}),
        ("find", {"pattern": "*.py"}, "find_files", {"pattern": "**/*.py"}),
        ("ls", {}, "list_directory", {"path": "."}),
    ]
    for name, arguments, tool, expected in cases:
        assert PI.by_name[name].to_carlegid(arguments, CORE) == (tool, expected), name
    assert PI.by_name["read"].to_dialect("read_file", {"path": "a.py", "start_line": 5, "max_lines": 10}) == \
        {"path": "a.py", "offset": 5, "limit": 10}
    assert PI.by_name["edit"].to_dialect("edit_file", {"path": "a.py", "old_text": "a", "new_text": "b"}) == \
        {"path": "a.py", "edits": [{"oldText": "a", "newText": "b"}]}
    assert PI.by_name["bash"].to_dialect("run_shell", {"command": "ls", "timeout_s": 30}) == {"command": "ls", "timeout": 30}


def test_pi_edit_accepts_the_shapes_models_send():
    edit = PI.by_name["edit"]
    as_string = {"path": "a.py", "edits": '[{"oldText": "a", "newText": "b"}]'}
    one_object = {"path": "a.py", "edits": {"oldText": "a", "newText": "b"}}
    legacy = {"path": "a.py", "oldText": "a", "newText": "b"}
    expected = ("multi_edit", {"path": "a.py", "edits": [{"old_text": "a", "new_text": "b"}]})
    assert edit.to_carlegid(as_string, CORE) == edit.to_carlegid(one_object, CORE) == edit.to_carlegid(legacy, CORE) \
        == expected
    # only edit_file offered and one edit: edit_file
    assert edit.to_carlegid(legacy, frozenset({"edit_file"})) == ("edit_file", {"path": "a.py", "old_text": "a",
                                                                              "new_text": "b"})


def test_opencode_arguments_translate():
    assert OPENCODE.by_name["read"].to_carlegid({"filePath": "a.py", "offset": 10, "limit": 5}, CORE) == \
        ("read_file", {"path": "a.py", "start_line": 10, "max_lines": 5})
    assert OPENCODE.by_name["bash"].to_carlegid({"command": "ls", "timeout": 120001, "workdir": "sub"}, CORE) == \
        ("run_shell", {"command": "ls", "cwd": "sub", "timeout_s": 121})
    assert OPENCODE.by_name["edit"].to_carlegid({"filePath": "a.py", "oldString": "a", "newString": "b",
                                                 "replaceAll": True}, CORE) == \
        ("edit_file", {"path": "a.py", "old_text": "a", "new_text": "b", "replace_all": True})
    assert OPENCODE.by_name["write"].to_dialect("write_file", {"path": "a", "content": "x"}) == \
        {"content": "x", "filePath": "a"}


# --------------------------------------------------------------------------- #
# Results, from CarlEgid's real texts
# --------------------------------------------------------------------------- #

def test_pi_read_is_plain_text_with_the_continuation_note(project):
    _, _, whole = run_standard(PI, project, "read", {"path": "a.py"})
    assert whole == SOURCE.rstrip("\n")
    _, _, part = run_standard(PI, project, "read", {"path": "a.py", "offset": 3, "limit": 2})
    assert part == "def f():\n    return 1\n\n[30 more lines in file. Use offset=5 to continue.]"


def test_pi_bash_output_and_exit_code(project):
    assert run_standard(PI, project, "bash", {"command": "echo hi"})[2] == "hi"
    assert run_standard(PI, project, "bash", {"command": "true"})[2] == "(no output)"
    assert run_standard(PI, project, "bash", {"command": "echo err >&2; exit 3"})[2] == \
        "err\n\nCommand exited with code 3"


def test_pi_edit_and_write_say_what_they_did(project):
    services, context = project
    asyncio.run(services.tools.get("read_file").run({"path": "a.py"}, context))       # CarlEgid: read before edit
    edits = [{"oldText": "x1 = 1\n", "newText": "x1 = 11\n"}, {"oldText": "x2 = 2\n", "newText": "x2 = 22\n"}]
    tool, _, text = run_standard(PI, project, "edit", {"path": "a.py", "edits": edits})
    assert tool == "multi_edit" and text == "Successfully replaced 2 block(s) in a.py."
    assert "x1 = 11\nx2 = 22\n" in (context.project_root / "a.py").read_text()
    _, _, written = run_standard(PI, project, "write", {"path": "sub/b.txt", "content": "hello\n"})
    assert written == "Successfully wrote to sub/b.txt"
    assert (context.project_root / "sub" / "b.txt").read_text() == "hello\n"


def test_pi_search_listing_results(project):
    grep = run_standard(PI, project, "grep", {"pattern": "x1 = 1$"})[2]
    assert grep == "a.py:6: x1 = 1"
    assert run_standard(PI, project, "grep", {"pattern": "nothing_here_at_all"})[2] == "No matches found"
    assert run_standard(PI, project, "find", {"pattern": "*.py"})[2] == "a.py"
    assert run_standard(PI, project, "find", {"pattern": "*.rs"})[2] == "No files found matching pattern"
    assert "a.py" in run_standard(PI, project, "ls", {})[2].split("\n")


def test_opencode_results_have_its_shapes(project):
    text = run_standard(OPENCODE, project, "read", {"filePath": "a.py", "offset": 1, "limit": 2})[2]
    assert text == ("<path>a.py</path>\n<type>file</type>\n<content>\n1: import os\n2: \n\n"
                    "(Showing lines 1-2 of 34. Use offset=3 to continue.)\n</content>")
    whole = run_standard(OPENCODE, project, "read", {"filePath": "a.py"})[2]
    assert whole.endswith("\n\n(End of file - total 34 lines)\n</content>")
    assert run_standard(OPENCODE, project, "bash", {"command": "echo err >&2; exit 3"})[2] == "err"   # no exit code
    assert run_standard(OPENCODE, project, "bash", {"command": "true"})[2] == "(no output)"
    assert run_standard(OPENCODE, project, "grep", {"pattern": "x1 = 1$"})[2] == "Found 1 matches\na.py:\n  Line 6: x1 = 1"
    assert run_standard(OPENCODE, project, "grep", {"pattern": "nothing_here_at_all"})[2] == "No files found"
    root = project[1].project_root
    assert run_standard(OPENCODE, project, "glob", {"pattern": "*.py"})[2] == f"{root}/a.py"
    assert run_standard(OPENCODE, project, "glob", {"pattern": "*.rs"})[2] == "No files found"


def test_an_unknown_shape_is_passed_through_unchanged():
    for tool in PI.tools:
        target = tool.targets[0]
        assert tool.render(target, {}, "something CarlEgid never wrote") in ("something CarlEgid never wrote",
                                                                            "No matches found")
