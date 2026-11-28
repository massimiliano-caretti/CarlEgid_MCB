"""update_todos: an item naming a known id without its text keeps the text it had (live 2026-11-20, qwen3.5:9b)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.review.todos import TODO_STORE, parse_items
from engine.tools.personal.todos import UpdateTodosTool


def test_parse_items_fills_a_known_id():
    items, problems = parse_items([{"id": "1", "status": "done"}, {"id": "9", "status": "done"}], {"1": "Create .venv"})
    assert [(i.id, i.text, i.status) for i in items] == [("1", "Create .venv", "done")]
    assert problems == ["item 2 ignored: empty text"]


def test_the_tool_ticks_a_step_sent_by_id_only():
    tool, context = UpdateTodosTool(), SimpleNamespace(conversation_id="todo-known-ids")
    asyncio.run(tool.run({"items": [{"id": "1", "text": "Create .venv", "status": "in_progress"},
                                    {"id": "2", "text": "Write config.py"}]}, context))
    out = asyncio.run(tool.run({"items": [{"id": "1", "status": "done"}, {"id": "2", "status": "in_progress"}]}, context))
    assert "1 done, 1 in progress" in out.output and "ignored" not in out.output
    assert [i.text for i in TODO_STORE.board("todo-known-ids").items] == ["Create .venv", "Write config.py"]
