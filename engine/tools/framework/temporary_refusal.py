"""
Tools that keep data beyond the chat (the account's calendar, contacts, reminders and scheduled tasks, memories,
skills, artifacts, project memory, installed packages and servers, a domain's own records) are refused in a temporary
chat, with a reason the model tells the person: nothing is saved there (the owner, 2026-11-24). Checked by the loop's
availability policy (access_guard.unavailable_reason: never offered) and by every call (check_restricted_call).

A tool declares it with `saves_beyond_chat` (True / False); None = its group or its name below. A tool with
operations that only sometimes save (a domain's records) is left to the run-time nets: the SQLite guard
(engine/storage/temporary_chat/sql_guard.py) and the write guard refuse the write itself, and the store reports it.
"""

from __future__ import annotations

from engine.core.temporary_scope import active

SAVING_GROUPS = frozenset({"calendar", "memory", "scheduler", "artifacts"})
SAVING_TOOLS = frozenset({
    "project_memory", "project_knowledge", "remember_for_project", "remember_where", "teach_memory", "save_skill",
    "save_voice", "add_mcp_server", "add_knowledge_source", "add_user_action", "artifact_comments", "artifact_data",
    "artifact_publish", "install_package", "schedule_reminder", "garmin_import", "health_import", "presence_diary",
    "fitness_log", "vehicle_log", "wiki_add", "translation_memory", "contacts_save",
})
CHAT_ONLY = frozenset({"update_working_memory"})       # in the memory group, but the chat's own rows


def saves_beyond_chat(tool) -> bool:
    declared = getattr(tool, "saves_beyond_chat", None)
    if declared is not None:
        return bool(declared)
    name = getattr(tool, "name", "")
    if name in CHAT_ONLY or getattr(tool, "read_only", False):
        return False
    return name in SAVING_TOOLS or getattr(tool, "group", "") in SAVING_GROUPS


def refusal(tool) -> str | None:
    """Why the tool cannot run in this temporary chat (None = it can, or the chat is not temporary)."""
    if not active() or not saves_beyond_chat(tool):
        return None
    return (f"this is a temporary chat: nothing is saved anywhere, so {tool.name} (it keeps data beyond this chat) "
            "is not available here. Tell the person; an ordinary chat can save it")


def with_notes(result, notes: list[str]):
    """The tool's result with the temporary chat's notes of its run (temporary_scope.tell) appended for the model."""
    if not notes or result is None or not isinstance(getattr(result, "output", None), str):
        return result
    result.output += "".join(f"\nTEMPORARY CHAT: {note}" for note in dict.fromkeys(notes))
    return result
