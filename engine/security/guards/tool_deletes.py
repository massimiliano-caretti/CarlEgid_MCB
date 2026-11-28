"""
Deletion guard for tools that are not shell lines or Python code: MCP connectors and CarlEgid's own tools.

MCP servers can be anything (a filesystem server, git, a cloud drive): their tools are classified by what they
declare, never trusted to be harmless:

  - annotations.destructiveHint true (MCP tool annotations), or
  - a name whose words say delete / remove / move / rename / overwrite / truncate / purge / wipe... (delete_file,
    moveFile, git_rm, rename-note), or a description that STARTS with such a verb ("Delete a file", "Move or rename",
    "Create a new file or completely overwrite an existing file")

Such a call needs the EXPLICIT destructive confirmation naming its arguments (paths), whatever the server's
"permission: auto", "Approve all", "Always allow", presets or automations say (the tool confirms itself:
Tool.permission_plan confirms_itself, so the normal dialog is not shown twice). An "overwrite" tool (write_file of the
filesystem server) is confirmed only when one of its path arguments is an existing file. readOnlyHint is never a
reason to skip a confirmation: a remote hint can only make a tool more restricted, never less.

confirm_tool_delete() is the shared entry point for CarlEgid's own tools that delete user files themselves (undo of
a turn, refactors whose language server deletes files): the explicit confirmation with the exact targets.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool, ToolContext, ToolResult

KIND_DELETE, KIND_OVERWRITE = "delete", "overwrite"
DELETE_WORDS = {"delete", "del", "remove", "rm", "rmdir", "unlink", "trash", "purge", "erase", "wipe", "destroy",
                "drop", "move", "mv", "rename", "truncate", "shred", "clean", "prune", "empty", "clear"}
OVERWRITE_WORDS = {"overwrite", "replace"}
DESCRIPTION_VERBS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?(delete|deletes|remove|removes|move|moves|rename|renames|erase|"
                               r"erases|purge|purges|wipe|wipes|destroy|destroys|truncate|truncates|trash|empty)\b",
                               re.IGNORECASE)
OVERWRITE_DESCRIPTION = re.compile(r"\boverwrit(e|es|ing)\b", re.IGNORECASE)
PATH_KEYS = re.compile(r"(path|file|dir|folder|source|destination|target|src|dst|name)", re.IGNORECASE)


def _words(name: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return {word.lower() for word in re.split(r"[^A-Za-z0-9]+", spaced) if word}


def mcp_kind(name: str, description: str = "", annotations: Any = None) -> str | None:
    """
    KIND_DELETE / KIND_OVERWRITE / None for an MCP tool. annotations: the canonical ToolAnnotations, a dict, or the
    MCP SDK's object (snake_case or camelCase fields), read through ToolAnnotations.from_mcp. The hints only add
    caution: destructiveHint true classifies the tool as deleting; readOnlyHint never removes a classification that
    the name or the description gives (a server's hint is untrusted, MCP spec 2025-11-25 server/tools).
    """
    from engine.tools.framework.definition import ToolAnnotations

    hints = annotations if isinstance(annotations, ToolAnnotations) else ToolAnnotations.from_mcp(annotations)
    if hints is not None and hints.destructive_hint is True:
        return KIND_DELETE
    words = _words(name)
    if words & DELETE_WORDS:
        return KIND_DELETE
    if DESCRIPTION_VERBS.search(description or ""):
        return KIND_DELETE
    if words & OVERWRITE_WORDS or OVERWRITE_DESCRIPTION.search(description or ""):
        return KIND_OVERWRITE
    return None


def argument_paths(arguments: Any, limit: int = 20) -> list[str]:
    """The string values of path-like arguments (nested lists and objects included)."""
    found: list[str] = []

    def walk(value: Any, key: str = "") -> None:
        if len(found) >= limit:
            return
        if isinstance(value, dict):
            for inner_key, inner in value.items():
                walk(inner, str(inner_key))
        elif isinstance(value, (list, tuple)):
            for inner in value:
                walk(inner, key)
        elif isinstance(value, str) and value and (PATH_KEYS.search(key) or value.startswith(("/", "~"))):
            found.append(value[:300])

    walk(arguments)
    return found


def overwrites_existing(arguments: dict) -> bool:
    for raw in argument_paths(arguments):
        try:
            if os.path.isfile(os.path.expanduser(raw)):
                return True
        except (OSError, ValueError):
            continue
    return False


async def confirm_tool_delete(tool: "Tool", arguments: dict, context: "ToolContext", targets: list[str],
                              lines: list[str] | None = None, approved_paths: list[Path] | None = None
                              ) -> "ToolResult | None":
    """
    The explicit destructive confirmation for a tool that deletes, moves away or overwrites user files itself.
    None = confirmed (go ahead); otherwise the refusal to return. targets: what the dialog names.
    """
    from engine.security.guards.destructive_guard import confirm_assessment
    from engine.security.guards.destructive_model import SEVERITY_FULL, T_TOOL_DELETE, Assessment, Finding

    shown = ", ".join(targets[:6]) + (" ..." if len(targets) > 6 else "")
    title = msg(T_TOOL_DELETE, tool=tool.name, targets=shown or "?")
    finding = Finding("delete", tool.name, title, SEVERITY_FULL, list(lines or targets)[:16], len(targets) or None,
                      targets=[str(p) for p in approved_paths] if approved_paths is not None else None)
    permissions = getattr(context.services, "permissions", None)
    if permissions is not None and hasattr(permissions, "take_deferred"):
        permissions.take_deferred(context.conversation_id, tool.name, arguments)   # this dialog replaces the normal one
    return await confirm_assessment(tool, arguments, context, Assessment([finding]))
