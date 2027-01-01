"""The project's own .carlegid/ memory (engine/coding/turn/project_memory.py) and its project_memory tool."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.turn import project_memory as pm
from engine.tools.code.project_memory import ProjectMemoryTool
from engine.tools.framework.base import ToolContext

ON = SimpleNamespace(agent=SimpleNamespace(project_memory=True))


@pytest.fixture
def own(monkeypatch):
    monkeypatch.setattr(pm, "writable", lambda root, settings=None: True)


def test_ensure_creates_the_folder_and_keeps_what_exists(tmp_path):
    base = pm.ensure(tmp_path)
    assert (base / "README.md").is_file() and (base / "MEMORY.md").is_file() and (base / "memory").is_dir()
    (base / "README.md").write_text("mine")
    pm.ensure(tmp_path)
    assert (base / "README.md").read_text() == "mine"


def test_save_update_delete_and_index(tmp_path):
    name, updated = pm.save(tmp_path, "No Jinja", "Write the pages as plain text templates.", "Templates without Jinja")
    assert (name, updated) == ("no-jinja", False)
    text = (tmp_path / ".carlegid/memory/no-jinja.md").read_text()
    assert text.startswith("---\nname: no-jinja\n") and "type: requirement" in text
    index = (tmp_path / ".carlegid/MEMORY.md").read_text()
    assert "[No jinja](memory/no-jinja.md) - [requirement] Templates without Jinja" in index
    assert pm.save(tmp_path, "no-jinja", "Plain text only.", kind="decision") == ("no-jinja", True)
    assert pm.memories(tmp_path)[0]["type"] == "decision" and pm.memories(tmp_path)[0]["content"] == "Plain text only."
    assert pm.delete(tmp_path, "no-jinja") and not pm.delete(tmp_path, "no-jinja")
    assert "no-jinja" not in (tmp_path / ".carlegid/MEMORY.md").read_text()


def test_bad_input_is_refused(tmp_path):
    with pytest.raises(ValueError):
        pm.save(tmp_path, "x", "  ")
    with pytest.raises(ValueError):
        pm.save(tmp_path, "x", "a" * (pm.MAX_CONTENT + 1))
    assert pm.save(tmp_path, "", "A blank line between tables.", kind="nonsense")[0] == "a-blank-line-between-tables"
    assert pm.memories(tmp_path)[0]["type"] == pm.DEFAULT_TYPE


def test_note_has_index_requirements_in_full_and_work_state(tmp_path):
    assert pm.note(tmp_path) == pm.EMPTY_NOTE
    pm.save(tmp_path, "spec", "GARDEN_APP: watering planner, optional phone page.\nLogs in CSV.", "The specification")
    pm.save(tmp_path, "port", "Port 8123.", "Page port", kind="reference")
    pm.save(tmp_path, "work-state", "Planner done, page left.", "Where the work is", kind="state")
    note = pm.note(tmp_path)
    assert "memory/spec.md" in note and "memory/port.md" in note
    assert "Logs in CSV." in note and "Port 8123." not in note          # only requirement / feedback in full
    assert "work-state:\nPlanner done, page left." in note and "project_memory" in note


def test_for_turn_creates_only_where_allowed(tmp_path, monkeypatch, own):
    assert pm.for_turn(SimpleNamespace(agent=SimpleNamespace(project_memory=False)), tmp_path) == ""
    assert pm.for_turn(ON, tmp_path, restricted=True) == "" and pm.for_turn(ON, tmp_path, learn=False) == ""
    assert not (tmp_path / ".carlegid").exists()
    assert pm.for_turn(ON, tmp_path).startswith("[Project memory") and not (tmp_path / ".carlegid").exists()   # at the first save
    monkeypatch.setattr(pm, "writable", lambda root, settings=None: False)
    assert pm.for_turn(ON, tmp_path / "other") == ""


def _context(root, **options):
    return ToolContext(conversation_id="c", model_name="m", services=SimpleNamespace(settings=ON), emit=None, project_root=root,
                       **options)


def test_tool_saves_lists_deletes(tmp_path, own):
    tool = ProjectMemoryTool()
    out = asyncio.run(tool.run({"name": "work-state", "type": "state", "content": "Tests green."}, _context(tmp_path)))
    assert out.ok and "memory/work-state.md" in out.output
    assert "Tests green." in asyncio.run(tool.run({"action": "list"}, _context(tmp_path))).output
    assert asyncio.run(tool.run({"action": "delete", "name": "work-state"}, _context(tmp_path))).ok
    assert not asyncio.run(tool.run({"action": "delete", "name": "work-state"}, _context(tmp_path))).ok
    assert not asyncio.run(tool.run({"content": ""}, _context(tmp_path))).ok


def test_tool_refuses_without_project_or_for_network_and_temporary(tmp_path, own):
    tool = ProjectMemoryTool()
    assert not asyncio.run(tool.run({"content": "x"}, _context(None))).ok
    for options in ({"restricted": True}, {"learn": False}):
        out = asyncio.run(tool.run({"content": "x"}, _context(tmp_path, **options)))
        assert out.output.startswith("Not saved") and not (tmp_path / ".carlegid").exists()


def test_tool_refuses_a_foreign_project(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "writable", lambda root, settings=None: False)
    out = asyncio.run(ProjectMemoryTool().run({"content": "x"}, _context(tmp_path)))
    assert not out.ok and not (tmp_path / ".carlegid").exists()


def test_a_chat_gets_the_note_again_only_when_it_changed(tmp_path, own):
    assert pm.for_turn(ON, tmp_path, conversation_id="chat-a").startswith("[Project memory")
    assert pm.for_turn(ON, tmp_path, conversation_id="chat-a") == ""
    assert pm.for_turn(ON, tmp_path, conversation_id="chat-b") != ""          # another chat: its own first time
    pm.save(tmp_path, "work-state", "Planner done.", kind="state")
    assert "Planner done." in pm.for_turn(ON, tmp_path, conversation_id="chat-a")


def test_a_read_only_turn_gets_no_note_for_an_empty_memory(tmp_path, own):
    assert pm.for_turn(ON, tmp_path, conversation_id="q", read_only=True) == ""   # a question: nothing to read
    assert not (tmp_path / ".carlegid").exists()                                    # nothing written by a read
    pm.save(tmp_path, "spec", "Shelf(label, books).", kind="requirement")
    assert "Shelf(label, books)." in pm.for_turn(ON, tmp_path, conversation_id="q", read_only=True)
