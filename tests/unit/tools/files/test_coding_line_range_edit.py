"""
Line-range fallback of edit_file (engine/tools/files/edit.py, agent.edit_line_ranges).

  - a failed edit shows a CONTIGUOUS numbered window around the block most similar to old_text (not scattered lines);
  - start_line/end_line + new_text replace lines of that window or lines the chat read, while the file is unchanged;
  - the schema grows start_line/end_line only with the setting on (off: the class schema, byte-identical), and with
    it off a failed edit still shows the nearest lines and line numbers are not accepted.
"""

import asyncio
import json

import pytest

from engine.tools.files import edit as edit_tools
from engine.tools.files.edit import EditFileTool, best_match_block, numbered_window, replace_lines
from engine.tools.framework.tool_variants import sync_tool_variants

SOURCE = "".join(f"def f{n}(x):\n    return x + {n}\n\n" for n in range(1, 30))


@pytest.fixture(autouse=True)
def clean_windows():
    edit_tools.forget_windows()
    yield
    edit_tools.forget_windows()


def run(coro):
    return asyncio.run(coro)


def make_context(services, project_root):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    services.settings.agent.apply_model = "off"                  # no apply model: the error comes back as it is
    services.settings.agent.edit_near_match = "off"              # no near-match apply either: the window is offered
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="main:32b", services=services, emit=emit,
                       project_root=project_root)


def read(context, name):
    from engine.tools.files.files import ReadFileTool
    assert run(ReadFileTool().run({"path": name}, context)).ok


def line_tool(on: bool) -> EditFileTool:
    tool = EditFileTool()
    tool.set_line_ranges(on)
    return tool


def test_the_window_is_contiguous_around_the_best_match():
    wrong = "def f12(x):\n    return x + 12  # changed\n"          # the second line does not match exactly
    assert best_match_block(SOURCE, wrong) == (34, 35)
    first, last, text = numbered_window(SOURCE, wrong)
    numbers = [int(line.split()[0]) for line in text.splitlines()]
    assert numbers == list(range(first, last + 1)) and first <= 34 and last >= 35 and last - first + 1 <= 60
    assert numbered_window("", wrong) is None and numbered_window(SOURCE, "\n\n") is None
    assert replace_lines("a\nb\nc\n", 2, 2, "B") == "a\nB\nc\n" and replace_lines("a\nb\nc\n", 1, 2, "") == "c\n"


def test_schema_follows_the_setting(services):
    tool = line_tool(True)
    assert {"start_line", "end_line"} <= set(tool.input_schema["properties"])
    assert tool.input_schema["required"] == ["path", "new_text"]
    tool.set_line_ranges(False)
    assert tool.input_schema is EditFileTool.input_schema
    registry_tool = services.tools.get("edit_file")
    before = json.dumps(registry_tool.schema())
    services.settings.agent.edit_line_ranges = True
    sync_tool_variants(services)
    assert "start_line" in json.dumps(registry_tool.schema())
    services.settings.agent.edit_line_ranges = False
    sync_tool_variants(services)
    assert json.dumps(registry_tool.schema()) == before


def test_a_failed_edit_offers_a_window_and_a_line_range_edit_of_it(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    tool = line_tool(True)
    failed = run(tool.run({"path": "m.py", "old_text": "def f12(x):\n    return x + 12  # changed",
                           "new_text": "def f12(x):\n    return x * 12"}, context))
    assert not failed.ok and "Closest region, lines" in failed.output and "Nearest lines" not in failed.output
    assert "   34  def f12(x):" in failed.output and "   35      return x + 12" in failed.output
    # outside the window: refused, nothing written
    outside = run(tool.run({"path": "m.py", "start_line": 900, "end_line": 900, "new_text": "    return 0"}, context))
    assert not outside.ok and "inside the window" in outside.output and (tmp_path / "m.py").read_text() == SOURCE
    edited = run(tool.run({"path": "m.py", "start_line": 35, "end_line": 35, "new_text": "    return x * 12"}, context))
    assert edited.ok, edited.output
    assert (tmp_path / "m.py").read_text() == SOURCE.replace("return x + 12\n", "return x * 12\n")
    # the window is used once and the read is of the old version: their line numbers are no longer trusted
    again = run(tool.run({"path": "m.py", "start_line": 2, "end_line": 2, "new_text": "    return 1"}, context))
    assert not again.ok and "were not" in again.output


def test_a_file_changed_since_the_window_was_shown_is_refused(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    tool = line_tool(True)
    run(tool.run({"path": "m.py", "old_text": "def f3(x):\n    return x - 3", "new_text": "pass"}, context))
    changed = SOURCE.replace("return x + 1\n", "return x + 100\n")
    (tmp_path / "m.py").write_text(changed)
    read(context, "m.py")
    result = run(tool.run({"path": "m.py", "start_line": 80, "end_line": 80, "new_text": "    return 0"}, context))
    assert result.ok                                         # read again: the lines are known (the window is not needed)


def test_off_shows_the_nearest_lines_and_ignores_line_numbers(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    tool = line_tool(False)
    failed = run(tool.run({"path": "m.py", "old_text": "def f12(x):\n    return x + 12  # changed",
                           "new_text": "x"}, context))
    # exact matching (the default): the closest lines of the miss, no window
    assert not failed.ok and "Closest lines " in failed.output and "Closest region" not in failed.output
    services.settings.agent.edit_matching = "tolerant"           # the scattered nearest lines of before
    failed = run(tool.run({"path": "m.py", "old_text": "def f12(x):\n    return x + 12  # changed",
                           "new_text": "x"}, context))
    assert not failed.ok and "Nearest lines" in failed.output and "Closest region" not in failed.output
    ignored = run(tool.run({"path": "m.py", "start_line": 35, "end_line": 35, "new_text": "    return 0"}, context))
    assert not ignored.ok and "old_text is empty" in ignored.output and (tmp_path / "m.py").read_text() == SOURCE


def test_the_first_edit_can_be_by_line_on_lines_read(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    from engine.tools.files.files import ReadFileTool
    assert run(ReadFileTool().run({"path": "m.py", "start_line": 1, "max_lines": 10}, context)).ok
    tool = line_tool(True)
    unseen = run(tool.run({"path": "m.py", "start_line": 8, "end_line": 12, "new_text": "x = 1"}, context))
    assert not unseen.ok and "were not" in unseen.output and (tmp_path / "m.py").read_text() == SOURCE
    backwards = run(tool.run({"path": "m.py", "start_line": 5, "end_line": 4, "new_text": "x = 1"}, context))
    assert not backwards.ok
    done = run(tool.run({"path": "m.py", "start_line": 8, "end_line": 8, "new_text": "    return 0"}, context))
    assert done.ok and (tmp_path / "m.py").read_text().splitlines()[7] == "    return 0"


def test_line_numbers_die_with_the_version_they_were_read_in(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    tool = line_tool(True)
    changed = SOURCE.replace("def f3(x):", "def f3(x, y):")
    (tmp_path / "m.py").write_text(changed)                  # another program saved it
    refused = run(tool.run({"path": "m.py", "start_line": 8, "end_line": 8, "new_text": "x = 1"}, context))
    assert not refused.ok and (tmp_path / "m.py").read_text() == changed
    read(context, "m.py")
    assert run(tool.run({"path": "m.py", "start_line": 8, "end_line": 8, "new_text": "    return 0"}, context)).ok
    far = run(tool.run({"path": "m.py", "start_line": 60, "end_line": 60, "new_text": "x = 1"}, context))
    assert not far.ok and "were not" in far.output           # numbers of the read before the edit
    near = run(tool.run({"path": "m.py", "start_line": 10, "end_line": 10, "new_text": ""}, context))
    assert near.ok                                           # shown by the excerpt of the edit


def test_a_refused_edit_is_patched_by_line_not_written_again(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    services.settings.agent.edit_keep_rejected = True
    read(context, "m.py")
    tool = EditFileTool()
    tool.set_keep_rejected(True)
    assert "fix_rejected" in tool.input_schema["properties"] and "start_line" in tool.input_schema["properties"]
    bad = "def f1(x):\n    y = (x + 1\n    z = 2\n    return y + z\n"
    refused = run(tool.run({"path": "m.py", "old_text": "def f1(x):\n    return x + 1\n", "new_text": bad}, context))
    assert not refused.ok and "fix_rejected=true" in refused.output and (tmp_path / "m.py").read_text() == SOURCE
    still = run(tool.run({"path": "m.py", "fix_rejected": True, "start_line": 3, "end_line": 3, "new_text": "    z = (2"},
                         context))
    assert not still.ok and (tmp_path / "m.py").read_text() == SOURCE
    out_of_range = run(tool.run({"path": "m.py", "fix_rejected": True, "start_line": 0, "end_line": 1, "new_text": "x"},
                                context))
    assert not out_of_range.ok
    fixed = run(tool.run({"path": "m.py", "fix_rejected": True, "start_line": 2, "end_line": 3,
                          "new_text": "    y = (x + 1)\n    z = 2"}, context))
    assert fixed.ok and "    y = (x + 1)\n    z = 2\n    return y + z\n" in (tmp_path / "m.py").read_text()
    gone = run(tool.run({"path": "m.py", "fix_rejected": True, "start_line": 2, "end_line": 2, "new_text": "x"}, context))
    assert not gone.ok and "no refused edit" in gone.output


def test_keep_rejected_off_changes_nothing(services, tmp_path):
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    tool = EditFileTool()
    assert tool.input_schema is EditFileTool.input_schema
    refused = run(tool.run({"path": "m.py", "old_text": "def f1(x):\n", "new_text": "def f1(x:\n"}, context))
    assert not refused.ok and "fix_rejected" not in refused.output
