"""
update_todos tool: the model's checklist for multi-step tasks (like Claude Code's TodoWrite).

Every call replaces the whole list: items {id, text, status} with status pending | in_progress | done |
cancelled. The list is kept per chat (engine/agents/review/todos.py) and shown live under the turn as a
compact checklist; unfinished items are flagged at the end of the turn. It changes no file: read-only.
"""

from __future__ import annotations

from engine.agents.review.todos import TODO_STORE, parse_items, todos_card
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations


class UpdateTodosTool(Tool):
    name = "update_todos"
    group = "general"
    read_only = True
    # parse_items: the first MAX_ITEMS items and MAX_TEXT_CHARS of each text are kept, an item without text is
    # skipped, a plain string is a pending item, status synonyms ('completed') are mapped and an unknown one is pending
    description = (
        "Your live todo list for a multi-step task (not trivial requests). Send the WHOLE list each time; keep one "
        "item in_progress; mark items done once finished."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "description": "Whole list",
                "items": {
                    "anyOf": [
                        {"type": "object",
                         "properties": {
                             "id": {"type": "string", "description": "Id"},
                             "text": {"type": "string", "description": "Step"},
                             "status": {"type": "string", "default": "pending",
                                        "description": "pending|in_progress|done|cancelled"},
                         }},
                        {"type": "string"},
                    ],
                },
            },
        },
        "required": ["items"],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return f"update_todos: {len(arguments.get('items') or [])} items"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        previous = {item.id: item.text for item in TODO_STORE.board(context.conversation_id).items}
        items, problems = parse_items(arguments.get("items"), previous)
        if not items and problems:
            return ToolResult.failure("; ".join(problems))
        board = TODO_STORE.update(context.conversation_id, items)
        counts = {status: sum(1 for item in items if item.status == status)
                  for status in ("pending", "in_progress", "done", "cancelled")}
        summary = (f"Todo list updated: {counts['done']} done, {counts['in_progress']} in progress, "
                   f"{counts['pending']} pending, {counts['cancelled']} cancelled.")
        if problems:
            summary += "\nNotes: " + "; ".join(problems)
        return ToolResult(summary, cards=[todos_card(context.conversation_id, board)])
