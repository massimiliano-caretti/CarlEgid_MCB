"""
Reversible deletes and moves in the open project (safety.reversible_project_deletes, on by default).

With the deletion guard on, every delete of a user file asks the explicit confirmation. One narrow case gives
nothing to lose and runs without it: a FILE (never a folder) that is

  - inside the open project (not its root, not under .git),
  - tracked by git, with no uncommitted changes (git gives the exact bytes back),
  - covered by the git snapshot CarlEgid took before the first command of the current turn (the snapshot holds the
    same blob as HEAD),

is deleted (rm, git rm, os.remove, a move into a temporary folder) and its original is recorded in the turn's restore
point, so the undo card of the delivery report lists it and its Restore / `git restore` gives it back. Writing the
same content elsewhere in the turn and then deleting the original is a move: the report says so.

Everything else keeps the explicit confirmation: untracked or modified files, files outside the project, a turn
without a snapshot, folders (rm -r), critical paths. A refusal tells the model why, and when the intent looks like a
move it points to refactor(action='move'), the permitted form.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from engine.security.guards.destructive_model import GuardEnv, _git, _inside, git_toplevel


logger = logging.getLogger(__name__)

MAX_COMPARED_BYTES = 4 * 1024 * 1024          # a copy is recognised by its content up to this size

# Why a project file is not deleted without confirmation (model-facing, plain English)
WHY_FOLDER = "it is a folder (only single tracked files are deleted without confirmation)"
WHY_UNTRACKED = "it is not tracked by git (nothing could give it back)"
WHY_DIRTY = "it has uncommitted changes (git could not give the current content back)"
WHY_NO_SNAPSHOT = "no git snapshot of the project was taken in this turn"
WHY_NOT_IN_SNAPSHOT = "the turn's git snapshot does not hold this version of the file"
WHY_LINK = "it is a symbolic link"


def enabled(env: GuardEnv) -> bool:
    if not env.deletion_guard or env.project_root is None:
        return False
    from engine.security.guards.user_files import safety_settings

    return bool(getattr(safety_settings(env.services), "reversible_project_deletes", True))


def in_project(path: Path, env: GuardEnv) -> bool:
    root = env.project_root
    if root is None or not _inside(path, root):
        return False
    try:
        relative = path.relative_to(root.resolve())
    except ValueError:
        return False
    return bool(relative.parts) and ".git" not in relative.parts


def _turn_snapshot(env: GuardEnv, top: Path) -> dict | None:
    """The git snapshot of the current turn for the repository `top` (None = none was taken)."""
    store = getattr(env.services, "checkpoints", None)
    if store is None or not hasattr(store, "snapshots") or not hasattr(store, "turn_token"):
        return None
    try:
        token = str(store.turn_token(env.conversation_id) or "")
        items = store.snapshots(env.conversation_id)
    except Exception as exc:
        logger.debug("Snapshots not read for the reversible delete check: %s", exc)
        return None
    if not token:
        return None
    for item in items:                                           # most recent first
        if item.get("token") != token or item.get("kind") or not item.get("commit"):
            continue
        try:
            if Path(item.get("top") or "").resolve() == top.resolve():
                return item
        except OSError:
            continue
    return None


def why_not(path: Path, env: GuardEnv) -> str:
    """"" = the delete of `path` is reversible (see the module docstring); otherwise the reason it is not."""
    if not enabled(env) or not in_project(path, env):
        return "outside"
    if path.is_symlink():
        return WHY_LINK
    if path.is_dir():
        return WHY_FOLDER
    if not path.is_file():
        return "outside"
    top = git_toplevel(path)
    if top is None:
        return WHY_UNTRACKED
    relative = os.path.relpath(path, top.resolve())
    code, _ = _git(top, "ls-files", "--error-unmatch", "--", relative)
    if code != 0:
        return WHY_UNTRACKED
    _, status = _git(top, "status", "--porcelain", "--", relative)
    if status.strip():
        return WHY_DIRTY
    snapshot = _turn_snapshot(env, top)
    if snapshot is None:
        return WHY_NO_SNAPSHOT
    code_snap, in_snapshot = _git(top, "rev-parse", "--verify", "-q", f"{snapshot['commit']}:{relative}")
    code_head, in_head = _git(top, "rev-parse", "--verify", "-q", f"HEAD:{relative}")
    if code_snap != 0 or code_head != 0 or in_snapshot.strip() != in_head.strip():
        return WHY_NOT_IN_SNAPSHOT
    return ""


def _created_files(env: GuardEnv) -> list[Path]:
    """Files CarlEgid created in this turn (editing tools and commands), existing ones only."""
    from engine.security.guards.user_files import created_paths

    try:
        return [path for path in created_paths(env.services, env.conversation_id) if path.is_file()]
    except Exception:
        return []


def _same_content(first: Path, second: Path) -> bool:
    try:
        if first.stat().st_size != second.stat().st_size or first.stat().st_size > MAX_COMPARED_BYTES:
            return False
        return first.read_bytes() == second.read_bytes()
    except OSError:
        return False


def copy_of(path: Path, env: GuardEnv) -> Path | None:
    """A file created in this turn with exactly the content of `path` (deleting `path` then is a move)."""
    for created in _created_files(env):
        if created != path and _same_content(created, path):
            return created
    return None


def move_target(path: Path, env: GuardEnv) -> tuple[Path | None, bool]:
    """
    Where the intent seems to move `path`: (copy, True) for a file created this turn with the same content, (file,
    False) for one with the same name elsewhere; (None, False) when the delete does not look like a move.
    """
    copy = copy_of(path, env)
    if copy is not None:
        return copy, True
    for created in _created_files(env):
        if created != path and created.name == path.name:
            return created, False
    return None, False


def _shown(path: Path, env: GuardEnv) -> str:
    root = env.project_root
    try:
        return str(path.relative_to(root.resolve())) if root is not None else str(path)
    except ValueError:
        return str(path)


def refactor_hint(source: Path, env: GuardEnv, destination: Path | None = None) -> str:
    """The permitted form of a move (model-facing)."""
    target = _shown(destination, env) if destination is not None else "<new path>"
    hint = (f"to move a file use refactor(action='move', path='{_shown(source, env)}', new_path='{target}'): it moves "
            "the file, updates its imports and the undo card lists it")
    if destination is not None and destination.exists():
        hint += (f" ({target} already exists: CarlEgid created it in this turn, so deleting that copy first needs no "
                 "confirmation)")
    return hint


def refusal_hint(paths: list[Path], env: GuardEnv, *, move: bool = False) -> tuple[str, bool]:
    """
    (text, permitted_form) for a refused delete of project files: why each one was not deleted without the
    confirmation, and the refactor pointer when the intent looks like a move. permitted_form True = the text names a
    form that works (the refusal must not say "do not retry in another form").
    """
    if not enabled(env):
        return "", False
    reasons, pointer = [], ""
    for path in paths[:5]:
        if not in_project(path, env):
            continue
        reason = why_not(path, env)
        if reason and reason != "outside":
            reasons.append(f"{_shown(path, env)}: {reason}")
        if not pointer and not path.is_dir():
            destination, _ = move_target(path, env)
            if destination is not None or move:
                pointer = refactor_hint(path, env, destination)
    if not reasons and not pointer:
        return "", False
    text = "Not deleted without the user's confirmation: " + "; ".join(reasons) + "." if reasons else ""
    if pointer:
        text = (text + " " if text else "") + "A permitted form exists: " + pointer + "."
    return text, bool(pointer)


def record(env: GuardEnv, paths: list[Path]) -> list[dict[str, Any]]:
    """
    Before the command runs: the original of every reversible delete goes into the turn's restore point (the undo
    card lists it as deleted; Restore and `git restore` give it back). Returns what was recorded.
    """
    store = getattr(env.services, "checkpoints", None)
    recorded = []
    for path in paths:
        try:
            original = path.read_bytes()
        except OSError:
            continue
        if store is not None and hasattr(store, "save_original"):
            try:
                store.save_original(env.conversation_id, path, original)
            except Exception as exc:
                logger.warning("Original of %s not recorded in the restore point: %s", path, exc)
                continue
        copy = copy_of(path, env)
        recorded.append({"path": str(path), "moved_to": str(copy) if copy is not None else ""})
        logger.info("Reversible delete in the project (tracked, clean, in the turn's snapshot): %s%s", path,
                    f" (a move to {copy})" if copy is not None else "")
    return recorded

