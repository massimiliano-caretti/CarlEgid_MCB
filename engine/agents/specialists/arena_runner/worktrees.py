"""Each attempt in its own git worktree with isolated services."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

from engine.coding.workspace.worktrees import FileChange, Worktree, WorktreeManager, text_hash
from engine.tools.framework.base import ToolContext
from engine.core.service_views import PermissionsSandbox, TurnServices

from engine.agents.specialists.arena_runner.common import ISOLATION_NOTE


class IsolatedServices:
    """
    View of the engine services for an agent working in a worktree: everything is shared except the
    restore points (changes in a temporary copy must not end up in the undo list of the chat).
    """

    checkpoints = None

    def __init__(self, base: TurnServices):
        self._base = base

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)


def worktree_manager(services: PermissionsSandbox) -> WorktreeManager:
    """The worktree manager of the engine (created on first use, kept on the services)."""
    manager = getattr(services, "worktrees", None)
    if manager is None:
        manager = WorktreeManager(services.settings.paths.data_dir / "worktrees")
        services.worktrees = manager
    return manager


# --------------------------------------------------------------------------- #
# One attempt
# --------------------------------------------------------------------------- #

def isolated_task(task: str, worktree: Worktree, hint: str) -> str:
    return task + ISOLATION_NOTE.format(path=worktree.path, hint=f"\nApproach for this attempt: {hint}" if hint else "")


def write_changes(root: Path, changes: list[FileChange], *, before: bool = False) -> None:
    """Writes the `after` (or, with before=True, the `before`) side of the changes into an isolated copy."""
    for change in changes:
        content = change.before if before else change.after
        target = root / change.path
        if content is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.encode("utf-8"))        # as it is: no line-ending translation (Windows)


def drop_bytecode(root: Path, changed: list[str] = ()) -> None:
    """
    A stale .pyc of the baseline run must never be used for the attempt: a file rewritten in the same second with the
    same size passes the mtime+size check of Python's bytecode cache (also when the cache lives outside the copy,
    PYTHONPYCACHEPREFIX). The copy's caches are removed and the changed files get a distinct modification time.
    """
    for cache in list(root.rglob("__pycache__")):
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache, ignore_errors=True)
    stamp = time.time() + 2
    for relative in changed:
        path = root / relative
        if path.is_file() and not path.is_symlink():
            os.utime(path, (stamp, stamp))


def rebase_changes(changes: list[FileChange], base: list[FileChange]) -> list[FileChange]:
    """
    Best-of-N: a worktree copied from the project WITH the turn's changes (`base`) was reset to the state before the
    turn; `changes` are relative to the copy as created. Returns the changes relative to the state before the turn.
    """
    found = {change.path: change for change in changes}
    turn = {change.path: change for change in base}
    result: list[FileChange] = []
    for path in sorted(set(found) | set(turn)):
        original = turn[path].before if path in turn else found[path].before
        # Not in `found`: the file is as the copy was created, i.e. exactly as the turn left it
        after = found[path].after if path in found else turn[path].after
        if after != original:
            result.append(FileChange(path, original, after, text_hash(original)))
    return result


def _work_context(context: ToolContext, services: IsolatedServices, root: Path) -> ToolContext:
    from engine.agents.delegation.authority import inherit

    return inherit(context, ToolContext(
        conversation_id=context.conversation_id, model_name=context.model_name, services=services,  # type: ignore[arg-type]
        emit=context.emit, computer_access=context.computer_access, agent_label=context.agent_label,
        user_id=context.user_id, restricted=context.restricted, project_root=root,
    ))
