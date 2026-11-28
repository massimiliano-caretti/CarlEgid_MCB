"""
project_memory tool: the model keeps the open project's memory in `.carlegid/` (engine/coding/turn/project_memory.py).

  save    one fact per memory (the same name replaces it), the index .carlegid/MEMORY.md rewritten
  delete  a memory that is wrong or no longer holds
  list    the index with each memory's text

It writes only inside the project's own `.carlegid/memory/`, never elsewhere, so it asks no permission; it refuses
in a project that is not the user's own (cloned / downloaded and not trusted), for a network user and in a temporary
chat (nothing may become a memory there).
"""

from __future__ import annotations

from engine.coding.turn import project_memory
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations


class ProjectMemoryTool(Tool):
    name = "project_memory"
    group = "coding"
    description = ("Memory of the open project in its .carlegid/ folder, shown at the start of every coding turn on it. "
                   "One fact per memory; the same name updates it.")
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["save", "delete", "list"], "default": "save", "description": "What to do"},
            "name": {"type": "string", "description": "kebab-case slug, e.g. 'work-state'"},
            "type": {"type": "string", "enum": list(project_memory.TYPES), "description": "Kind of fact"},
            "description": {"type": "string", "description": "One-line summary for the index"},
            "content": {"type": "string", "description": "The complete fact"},
        },
        "required": [],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        root = context.project_root
        if root is None:
            return ToolResult.failure("No project is open in this chat: there is no project memory to use.",
                                      "invalid_input")
        if context.restricted or not getattr(context, "learn", True):
            return ToolResult("Not saved: the project memory is off in this chat (network user, temporary chat or "
                              "test run).")
        settings = getattr(getattr(context, "services", None), "settings", None)
        if not project_memory.writable(root, settings):
            return ToolResult.failure("This project is not one of the user's own (cloned or downloaded and not "
                                      "trusted): CarlEgid keeps no .carlegid/ memory in it.", "execution")
        action = str(arguments.get("action") or "save").strip().lower()
        if action == "list":
            found = project_memory.memories(root)
            if not found:
                return ToolResult("The project memory is empty.")
            return ToolResult("\n\n".join(f"[{m['type']}] {m['name']}: {m['description']}\n{m['content']}"
                                          for m in found))
        if action == "delete":
            name = str(arguments.get("name") or "")
            if project_memory.delete(root, name):
                return ToolResult(f"Project memory deleted: {project_memory.slug(name)}")
            return ToolResult.failure(f"No project memory named '{name}' (action=list shows them).", "invalid_input")
        if action != "save":
            return ToolResult.failure("action must be save, delete or list.", "invalid_input")
        try:
            name, updated = project_memory.save(root, str(arguments.get("name") or ""), str(arguments.get("content") or ""),
                                                str(arguments.get("description") or ""), str(arguments.get("type") or ""))
        except ValueError as exc:
            return ToolResult.failure(f"Not saved: {exc}.", "invalid_input")
        except OSError as exc:
            return ToolResult.failure(f"Not saved: the project's .carlegid/ folder is not writable ({exc}).", "execution")
        verb = "updated" if updated else "saved"
        return ToolResult(f"Project memory {verb}: .carlegid/{project_memory.MEMORIES}/{name}.md")


__all__ = ["ProjectMemoryTool"]
