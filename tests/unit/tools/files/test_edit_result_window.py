"""
agent.edit_result_context_lines (engine/tools/files/edit.py): the unchanged lines shown after each changed region of an
edit_file result are configurable; the default renders the excerpt exactly as before (5 before, 8 after).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.tools.files.edit import CONTEXT_AFTER, CONTEXT_BEFORE, edit_excerpt, result_context_lines

BEFORE = "".join(f"line {n}\n" for n in range(1, 31))
AFTER = BEFORE.replace("line 15\n", "LINE 15\n")


def test_default_window_is_the_excerpt_as_always():
    assert (CONTEXT_BEFORE, CONTEXT_AFTER) == (5, 8)
    default = edit_excerpt(BEFORE, AFTER, "f.py")
    assert default == edit_excerpt(BEFORE, AFTER, "f.py", 8)
    assert default.startswith("Current f.py lines 10-23 of 30 (after the edit):")
    assert "   15  LINE 15" in default and "Line shift" not in default


def test_shorter_window_shows_fewer_unchanged_lines():
    short = edit_excerpt(BEFORE, AFTER, "f.py", 2)
    assert short.startswith("Current f.py lines 13-17 of 30 (after the edit):")        # 2 before, 2 after
    assert "   15  LINE 15" in short and len(short) < len(edit_excerpt(BEFORE, AFTER, "f.py"))
    only = edit_excerpt(BEFORE, AFTER, "f.py", 0)
    assert only.splitlines() == ["Current f.py lines 15-15 of 30 (after the edit):", "   15  LINE 15"]
    wide = edit_excerpt(BEFORE, AFTER, "f.py", 20)
    assert wide.startswith("Current f.py lines 10-30 of 30")                           # before stays at most 5


def test_two_close_regions_are_grouped_by_the_window():
    after = BEFORE.replace("line 10\n", "LINE 10\n").replace("line 16\n", "LINE 16\n")
    assert edit_excerpt(BEFORE, after, "f.py").count("Current f.py lines") == 1         # 5 lines apart: one window
    assert edit_excerpt(BEFORE, after, "f.py", 2).count("Current f.py lines") == 2      # two separate windows


def test_setting_read_from_the_tool_context():
    def context(agent):
        return SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))

    assert result_context_lines(context(SimpleNamespace(edit_result_context_lines=3))) == 3
    assert result_context_lines(context(SimpleNamespace())) == 8
    assert result_context_lines(context(SimpleNamespace(edit_result_context_lines="many"))) == 8
    assert result_context_lines(context(SimpleNamespace(edit_result_context_lines=-4))) == 0
    assert result_context_lines(SimpleNamespace()) == 8


def test_edit_file_result_follows_the_setting(services, tmp_path):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    path = tmp_path / "notes.txt"
    path.write_text(BEFORE, encoding="utf-8")
    cid = services.conversations.create_conversation()["id"]
    context = ToolContext(conversation_id=cid, model_name="m", services=services, emit=emit, project_root=tmp_path)
    read_file, edit_file = services.tools.get("read_file"), services.tools.get("edit_file")

    async def edit(old: str, new: str):
        await read_file.run({"path": str(path)}, context)
        return await edit_file.run({"path": str(path), "old_text": old, "new_text": new}, context)

    services.settings.agent.edit_result_context_lines = 2
    result = asyncio.run(edit("line 15\n", "LINE 15\n"))
    assert result.ok and "lines 13-17 of 30 (after the edit)" in result.output
    services.settings.agent.edit_result_context_lines = 8
    result = asyncio.run(edit("line 20\n", "LINE 20\n"))
    assert result.ok and "lines 15-28 of 30 (after the edit)" in result.output         # the window as always
