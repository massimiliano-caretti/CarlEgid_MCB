"""
Extra working folders of a chat ("/add-dir"): work that spans two repositories, or a repository plus a data folder.

The open code folder (open_project) stays the root of the relative paths and of the searches; the added folders are
reached with absolute paths. Every permission check treats them EXACTLY like the open project, nothing more:

  - adding one goes through the same checks as opening a project (validate_code_folder: an existing folder, not a
    system folder, not the home or a hidden folder of it) plus the user's folder rules (a "deny" on the folder
    refuses it), and only the owner can add folders of the computer (the API route is owner-only);
  - inside a turn they join the open project in engine/coding/paths.working_roots: freely writable for the edit
    tools, writable in the sandbox, inside the impact zone of the shell, outside CarlEgid's protected folders, covered
    by the deletion snapshot net. The path rules (allow / ask / deny) keep applying to every call inside them;
  - a path outside the working folder, the project and every added folder is judged as before (asked or refused).

Stored per chat (conversations.extra_folders, JSON). Never for network users: their turns get no added folders.
No added folder = the turn and its prompts are unchanged.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import ChatWorkspace, ConversationStorage, PermissionsSandbox

MAX_ADDED_FOLDERS = 8


def stored_folders(conversation: dict | None) -> list[str]:
    return list((conversation or {}).get("extra_folders") or [])


def extra_roots_for(conversation: dict | None, restricted: bool = False, main: Path | None = None) -> tuple[Path, ...]:
    """The added folders of the chat that still exist (none for network users; the main folder is not repeated)."""
    if restricted:
        return ()
    roots: list[Path] = []
    main_real = Path(os.path.realpath(main)) if main else None
    for raw in stored_folders(conversation):
        path = Path(os.path.realpath(os.path.expanduser(raw)))
        if path.is_dir() and path != main_real and path not in roots:
            roots.append(path)
    return tuple(roots)


def folder_refusal(services: PermissionsSandbox, user_id: str | None, project_id: str | None, folder: Path) -> str | None:
    """A "deny" folder rule of the user covering the folder (any use) refuses adding it, as it refuses open_project."""
    from engine.security.permissions.path_rules import ACTION_DENY, SCOPES, match_rule

    store = getattr(services, "path_rules", None)
    if store is None:
        return None
    rules = store.list(user_id, project_id)
    for scope in SCOPES:
        decision = match_rule(rules, scope, Path(os.path.realpath(folder)), None)
        if decision is not None and decision.action == ACTION_DENY:
            return msg("A folder rule denies {path} (rule: {rule})", path=folder, rule=decision.rule.path)
    return None


def add_folder(services: ChatWorkspace, conversation: dict, raw: str, user_id: str | None) -> list[str]:
    """Validates and adds a folder to the chat; returns the new list. ValueError (msg() text) when it is refused."""
    from engine.coding.workspace.project import validate_code_folder

    folder = validate_code_folder(raw)                    # same rules as opening a project
    refusal = folder_refusal(services, user_id, conversation.get("project_id"), folder)
    if refusal:
        raise ValueError(refusal)
    current = stored_folders(conversation)
    if str(folder) in current:
        return current
    main = conversation.get("code_folder")
    if main and Path(os.path.realpath(main)) == folder:
        raise ValueError(msg("This folder is already the open project of the chat"))
    if len(current) >= MAX_ADDED_FOLDERS:
        raise ValueError(msg("At most {count} added folders per chat", count=MAX_ADDED_FOLDERS))
    updated = current + [str(folder)]
    services.conversations.update_conversation(conversation["id"], extra_folders=updated)
    return updated


def remove_folder(services: ConversationStorage, conversation: dict, raw: str) -> list[str]:
    """Removes a folder from the chat's list (the folder itself is never touched); returns the new list."""
    target = os.path.realpath(os.path.expanduser((raw or "").strip())) if raw else ""
    updated = [item for item in stored_folders(conversation) if item != raw and os.path.realpath(item) != target]
    services.conversations.update_conversation(conversation["id"], extra_folders=updated)
    return updated


def prompt_line(roots: tuple[Path, ...] | list[Path]) -> str:
    """Line of the environment section ("" = no added folder: the prompt is unchanged)."""
    if not roots:
        return ""
    return ("\n- Added working folders (same rules as the project; use absolute paths): "
            + ", ".join(str(root) for root in roots))
