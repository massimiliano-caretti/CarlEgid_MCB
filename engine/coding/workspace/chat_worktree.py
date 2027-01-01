"""
User-facing worktree mode: "run this chat in an isolated git worktree", then merge or discard.

The chat's open code folder (the user's working tree) is never touched while the mode is on: the turns of the chat
work in an isolated copy made by engine/coding/workspace/worktrees.py (a `git worktree` on a new branch carlegid/chat-...,
with the uncommitted changes of the project copied over, or a filtered copy for a folder that is not a repository).
The copy lives in data/chat_worktrees/<chat>/ and, unlike the Arena's, is NOT removed when the engine restarts:
it holds the user's work until the user decides.

  start     creates the copy (owner only, a code folder must be open); from the next turn on the chat's project
            root is the copy (preparation._code_folder). A batch item (`carlegid batch`, PC-3.2) names its branch
            (carlegid/batch-...) and starts from the last commit, without the folder's uncommitted changes; discard
            never deletes such a branch (it is the item's result)
  leave     the chat works in its real folder again and the copy is KEPT as it is (the model's exit_worktree keep,
            engine/tools/code/worktree.py): status, merge and discard still see it, start enters it again
  status    the copy, its branch, the files changed in it compared with the start
  merge     carries the changed files back into the real folder, ONLY on the user's explicit confirmation (the API
            requires confirm=true and the interface shows the list first): a file the user changed in the real
            folder meanwhile is a conflict and NOTHING is written; every write has a restore point (Undo)
  discard   ends the mode, ONLY on the user's explicit confirmation: the copy is MOVED to CarlEgid's trash
            (restorable for safety.trash_days), never deleted; if it cannot be kept in the trash nothing is removed.
            The branch is deleted with `git branch -d` only, so a branch holding commits not merged is kept.
            The real folder (and its uncommitted work) is never touched by a discard.

No worktree started = the chat and its prompts are unchanged.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from pathlib import Path

from engine.coding.workspace.worktrees import METADATA_FILE, Worktree, WorktreeError, WorktreeManager, _git
from engine.core.i18n import msg
from engine.core.ids import is_valid_id, safe_child
from engine.core.service_views import ConversationStorage, PermissionsSandbox, SettingsView

logger = logging.getLogger(__name__)

CHAT_BRANCH_PREFIX = "carlegid/chat-"
BATCH_BRANCH = re.compile(r"^carlegid/batch-[a-z0-9][a-z0-9-]{0,80}$")      # a `carlegid batch` item's branch
FOLDER = "chat_worktrees"
MAX_LISTED_CHANGES = 300


class ChatWorktreeError(RuntimeError):
    """A refusal with a msg() text for the user."""


def manager(services: SettingsView) -> WorktreeManager:
    """One manager per engine, under data/chat_worktrees (never cleaned at start-up), safe branch deletion."""
    found = getattr(services, "_chat_worktrees", None)
    if found is None:
        found = WorktreeManager(Path(services.settings.paths.data_dir) / FOLDER, branch_prefix=CHAT_BRANCH_PREFIX,
                                force_branch_delete=False)
        setattr(services, "_chat_worktrees", found)
    return found


def current(services: SettingsView, conversation_id: str) -> Worktree | None:
    """The chat's worktree (the newest one when several are left), None when the mode is off."""
    if not is_valid_id(conversation_id):
        return None
    found = [w for w in manager(services).list(conversation_id) if w.path.is_dir()]
    return max(found, key=lambda w: w.number) if found else None


def main_folder(services: ConversationStorage, conversation: dict) -> Path | None:
    """The real code folder of the chat (open_project, or its project's folder)."""
    folder = conversation.get("code_folder")
    if not folder and conversation.get("project_id"):
        project = services.projects.get(conversation["project_id"])
        folder = project.get("folder") if project else None
    path = Path(folder) if folder else None
    return path if path and path.is_dir() else None


def active_root(services: SettingsView, conversation: dict, main: Path | None) -> Path | None:
    """The copy the chat works in when the mode is on for its current code folder, else None."""
    if main is None or not conversation.get("id") or getattr(getattr(services, "settings", None), "paths", None) is None:
        return None
    worktree = current(services, conversation["id"])
    if worktree is None or worktree.left:
        return None                                       # off, or left (kept) by exit_worktree keep
    try:
        if worktree.source.resolve() != Path(main).resolve():
            return None                                   # the chat opened another folder since: the mode does not apply
    except OSError:
        return None
    return worktree.path


def prompt_note(worktree: Worktree | None) -> str:
    """Line of the environment section while the mode is on ("" = off: the prompt is unchanged)."""
    if worktree is None:
        return ""
    branch = f" on the branch {worktree.branch}" if worktree.branch else ""
    return (f"\n- Isolated worktree of {worktree.source}{branch}: work only here; the user merges or discards it "
            "at the end (never change the original folder)")


def note_for(services: SettingsView, conversation: dict, root: Path | None) -> str:
    """The environment line when `root` (the turn's project root) is the chat's worktree, else ""."""
    if root is None or not conversation.get("id") or getattr(getattr(services, "settings", None), "paths", None) is None:
        return ""
    worktree = current(services, conversation["id"])
    return prompt_note(worktree) if worktree is not None and worktree.path == Path(root) else ""


async def start(services: ConversationStorage, conversation: dict, branch: str = "", from_head: bool = False) -> Worktree:
    """Starts the mode (or returns the running worktree, entered again when it was left). ChatWorktreeError when no
    code folder is open. branch / from_head: a batch item's worktree (module docstring)."""
    if branch and not BATCH_BRANCH.match(branch):
        raise ChatWorktreeError(f"Not a batch branch name: {branch[:120]} (carlegid/batch-, then a-z, 0-9 and -)")
    existing = current(services, conversation["id"])
    if existing is not None:
        if existing.left:
            existing.left = False
            manager(services).save(existing)
        return existing
    main = main_folder(services, conversation)
    if main is None:
        raise ChatWorktreeError(msg("Open a code folder in this chat first"))
    try:
        # A new number every time: a branch kept by an earlier discard (commits not merged) is never reused
        # copy_include of the project now; its setup waits for the first turn (it may need a permission dialog)
        return await manager(services).create(main, conversation["id"], int(time.time()), defer_setup=True,
                                              branch=branch, from_head=from_head)
    except WorktreeError as exc:
        raise ChatWorktreeError(str(exc)) from exc


def leave(services: SettingsView, worktree: Worktree) -> None:
    """The chat works in its real folder again from its next step; the copy, its branch and its changes are kept."""
    worktree.left = True
    manager(services).save(worktree)


def changes_of(services: SettingsView, worktree: Worktree) -> tuple[list, list[str]]:
    return manager(services).collect_changes(worktree)


def status(services: ConversationStorage, conversation: dict) -> dict:
    worktree = current(services, conversation["id"])
    if worktree is None:
        return {"active": False, "main": str(main_folder(services, conversation) or "")}
    changes, skipped = changes_of(services, worktree)
    return {
        "active": True, "path": str(worktree.path), "source": str(worktree.source), "branch": worktree.branch,
        "kind": worktree.kind, "changes": [{"path": c.path, "status": c.status} for c in changes[:MAX_LISTED_CHANGES]],
        "change_count": len(changes), "skipped": skipped[:50], "setup": worktree.setup, "left": worktree.left,
    }


def merge(services: PermissionsSandbox, conversation_id: str, worktree: Worktree) -> dict:
    """
    Writes the files changed in the copy into the real folder, with a restore point. ChatWorktreeError (nothing
    written) on conflicts: a file the user changed in the real folder after the start.
    """
    from engine.core.atomic_write import atomic_write, remove_file, replace_problem

    changes, skipped = changes_of(services, worktree)
    root = worktree.source.resolve()
    if not root.is_dir():
        raise ChatWorktreeError(msg("Project folder not found: {path}", path=root))
    targets, conflicts = [], []
    for change in changes:
        target = (root / change.path).resolve()
        if not target.is_relative_to(root):
            raise ChatWorktreeError(msg("Path outside the project: {path}", path=change.path))
        current_bytes = target.read_bytes() if target.is_file() else None
        if (hashlib.sha1(current_bytes).hexdigest() if current_bytes is not None else "") != change.before_hash:
            conflicts.append(change.path)
        if current_bytes is not None and replace_problem(target):
            raise ChatWorktreeError(msg("A file cannot be replaced safely, nothing was applied: {problem}",
                                        problem=replace_problem(target)))
        targets.append((target, change, current_bytes))
    if conflicts:
        raise ChatWorktreeError(msg("These files changed in the project after the worktree started: {files}. "
                                    "Nothing was applied.", files=", ".join(conflicts[:8])))
    checkpoints = getattr(services, "checkpoints", None)
    checkpoint_id = checkpoints.begin(conversation_id, f"Worktree merge: {worktree.branch or worktree.path}") \
        if checkpoints is not None and targets else None
    written = []
    for target, change, current_bytes in targets:
        if checkpoints is not None:
            checkpoints.save_original(conversation_id, target, current_bytes)
        if change.after is None:
            remove_file(target)                # shown as "deleted" in the list the user confirmed; Undo restores it
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(target, change.after)
        written.append(change.path)
    file_reads = getattr(services, "file_reads", None)
    if file_reads is not None and written:
        file_reads.forget_conversation(conversation_id)   # the changed files must be read again
    manager(services).rebaseline(worktree)                # merged: the next merge carries only newer changes
    return {"written": written, "skipped": skipped, "checkpoint_id": checkpoint_id}


async def discard(services: SettingsView, conversation_id: str, worktree: Worktree) -> dict:
    """
    Ends the mode: the copy goes to CarlEgid's trash (never deleted), the git registration is pruned and the branch
    deleted only when it holds no commit that is not merged. ChatWorktreeError when the copy cannot be kept.
    """
    from engine.storage.trash import Trash

    slots = manager(services)
    slot = safe_child(slots.root, conversation_id) / str(int(worktree.number))
    if not slot.resolve().is_relative_to(slots.root.resolve()) or not worktree.path.resolve().is_relative_to(slot.resolve()):
        raise ChatWorktreeError(msg("Refusing to remove a folder outside the worktree area"))
    if worktree.path.exists():
        entry = await asyncio.to_thread(Trash.for_services(services).keep, worktree.path,
                                        reason="worktree discarded by the user", conversation_id=conversation_id,
                                        source=str(worktree.source))
        if entry is None:
            raise ChatWorktreeError(msg("The worktree could not be kept in the trash: nothing was removed"))
    branch_kept = ""
    if worktree.kind == "git" and worktree.source.is_dir():
        await _git(["worktree", "prune"], worktree.source)        # the copy is gone: its registration goes too
        if worktree.branch.startswith(CHAT_BRANCH_PREFIX):
            code, _ = await _git(["branch", "-d", worktree.branch], worktree.source)
            if code != 0:
                branch_kept = worktree.branch                      # commits not merged: kept for the user
    metadata = slot / METADATA_FILE
    if metadata.is_file():
        metadata.unlink()
    if slot.is_dir() and not any(slot.iterdir()):
        slot.rmdir()
    group = slot.parent
    if group.is_dir() and not any(group.iterdir()):
        group.rmdir()
    return {"branch_kept": branch_kept}
