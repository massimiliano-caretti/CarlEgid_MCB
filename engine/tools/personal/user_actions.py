"""
"To do for you" tools (engine/memory/user_actions/): the things the USER has to do.

  add_user_action    records an action handed over to the user (a sudo command, software to install, signing in,
                     a physical action, a decision) in their persistent to-do list; the chat shows it as a card
  list_user_actions  the open items (e.g. "what's left for me to do?"), optionally marking one done / dismissed
                     when the user says so

Both change no file of the computer: read-only for the permission policy.
"""

from __future__ import annotations

from engine.memory.user_actions import (
    DISMISSED, DONE, OPEN, PRIORITIES, action_card, check_item, is_snoozed, user_action_store,
)
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import ConversationStorage


def _project_id(context: ToolContext) -> str | None:
    try:
        services: ConversationStorage = context.services
        conversation = services.conversations.get_conversation(context.conversation_id)
        return (conversation or {}).get("project_id")
    except Exception:
        return None


class AddUserActionTool(Tool):
    name = "add_user_action"
    group = "memory"
    read_only = True
    description = (
        "Adds an item to the USER's persistent to-do list ('To do for you') when you hand over something you cannot "
        "do yourself: a command needing sudo/admin rights, installing software, signing in, a physical action, a "
        "decision. Put the exact command in 'command'. Use it also when the user asks to be reminded of an action. "
        "Not for your steps (update_todos) or timed reminders (schedule_task)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Short imperative title (user's language)"},
            "details": {"type": "string", "description": "How to do it (optional)"},
            "command": {"type": "string", "description": "Exact command(s), one per line (optional)"},
            "why": {"type": "string", "description": "Why it is needed"},
            # No enum: normalize_priority maps synonyms ('urgent', 'medium') and any other value to normal (TM-5)
            "priority": {"type": "string", "default": "normal", "description": "|".join(PRIORITIES)},
            "due": {"type": "string", "description": "Optional due date YYYY-MM-DD"},
        },
        "required": ["title", "why"],
    }
    # CarlEgid's read_only = no file of the computer changes; the user's list does change (a persistent record)
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return f"add_user_action: {str(arguments.get('title') or '')[:80]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = user_action_store(context.services)
        try:
            item, created = store.create(
                context.user_id, str(arguments.get("title") or ""), details=str(arguments.get("details") or ""),
                command=str(arguments.get("command") or ""), why=str(arguments.get("why") or ""),
                priority=str(arguments.get("priority") or "normal"), due=arguments.get("due") or None,
                status=OPEN, conversation_id=context.conversation_id, project_id=_project_id(context), origin="tool")
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        if item.get("status") != OPEN:
            return ToolResult(f"Already in the user's list as {item.get('status')} (id {item['id']}): not added again.")
        verb = "Added to" if created else "Already in"
        return ToolResult(f"{verb} the user's to-do list (id {item['id']}, priority {item['priority']}). "
                          "The user sees it in the sidebar panel 'To do for you'.", cards=[action_card(item)])


class ListUserActionsTool(Tool):
    name = "list_user_actions"
    group = "memory"
    read_only = True
    description = (
        "The USER's persistent to-do list ('To do for you'): open items with commands and due dates. "
        "With id + status it closes an item, ONLY when the user says it is done or not needed."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Item to close"},
            "status": {"type": "string", "enum": [DONE, DISMISSED], "description": "With id"},
        },
        "required": [],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = user_action_store(context.services)
        item_id, status = str(arguments.get("id") or "").strip(), str(arguments.get("status") or "").strip()
        notes = []
        if item_id:
            item = store.get(item_id)
            if not item or item.get("user_id") != context.user_id:
                return ToolResult.failure(f"No to-do item with id {item_id}")
            if status not in (DONE, DISMISSED):
                return ToolResult.failure("status must be done or dismissed")
            store.set_status(item_id, status)
            notes.append(f"Item '{item['title']}' marked {status}.")
        items = store.list(context.user_id, OPEN)
        lines = []
        for item in items[:20]:
            line = f"- id {item['id']} [{item['priority']}] {item['title']}"
            if item.get("command"):
                line += f" — command: `{item['command'].replace(chr(10), ' ; ')[:200]}`"
            if item.get("due"):
                line += f" — due {item['due']}"
            if is_snoozed(item):
                line += " — snoozed"
            detection = None if context.restricted else await check_item(context.services, item, cached_only=True)
            if detection and detection.get("done"):
                line += f" — looks done ({detection.get('reason')}): ask the user to confirm"
            lines.append(line)
        body = "\n".join(lines) if lines else "The user's to-do list is empty."
        return ToolResult("\n".join([*notes, f"Open items ({len(items)}):", body]))
