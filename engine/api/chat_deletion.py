"""
What deleting a chat would take with it besides the chat itself, and the user's answer for each part.

Two things attached to a chat hold work the user may still want and are never removed by a plain "delete the chat":

  worktree    the isolated copy of the project (engine/coding/workspace/chat_worktree.py, data/chat_worktrees/<chat>/):
                merge     the existing confirmed merge into the real folder (with a restore point), then the copy goes
                          to CarlEgid's trash, as "Merge and close" does
                discard   the existing confirmed discard: the copy goes to CarlEgid's trash (restorable)
                keep      nothing is touched: the copy and its branch stay where they are
  recordings  the audio and transcripts of record mode (engine/assistant/speech/recording.py: <home>/media/
              meeting_recordings/<chat>/, or data/recordings/<chat>/ for one made before):
                delete    deleted with the chat (as the recording's own Delete does)
                keep      left in its folder

The delete route (engine/api/routes/chat/conversations.py) reports what is attached (`attached`) and refuses to delete the
chat while a part is attached and the request does not say what to do with it (`missing`): every client (web, VS Code,
API) can ask first, and an old client that does not know the new fields gets a refusal, never a silent removal.
A chat with neither is deleted exactly as before.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ChatRemoval, MediaBackends, SandboxMedia

logger = logging.getLogger(__name__)

WORKTREE_CHOICES = ("merge", "discard", "keep")
RECORDING_CHOICES = ("delete", "keep")
MAX_LISTED_CHANGES = 50
BUSY_RECORDING_STATES = ("finishing", "accurate", "queued", "notes")     # the notes are being written


class ChatDeletionError(RuntimeError):
    """The chosen action could not be carried out: nothing of the chat was deleted (the text is shown to the user)."""


def _recording_store(services: MediaBackends):
    from engine.assistant.speech.recording import FOLDER, RecordingStore

    service = getattr(services, "recordings", None)
    store = getattr(service, "store", None)
    return store if store is not None else RecordingStore(Path(services.settings.paths.data_dir) / FOLDER)


def attached(services: MediaBackends, conversation: dict) -> dict[str, Any]:
    """{worktree: {...} | None, recordings: [...]}: the parts of the chat that a deletion asks about."""
    from engine.coding.workspace import chat_worktree

    worktree_info = None
    worktree = chat_worktree.current(services, conversation["id"])
    if worktree is not None:
        try:
            changes, _ = chat_worktree.changes_of(services, worktree)
        except Exception:                                   # an unreadable copy is still reported (with no list)
            changes = []
        worktree_info = {"path": str(worktree.path), "source": str(worktree.source), "branch": worktree.branch,
                         "kind": worktree.kind, "change_count": len(changes),
                         "changes": [{"path": c.path, "status": c.status} for c in changes[:MAX_LISTED_CHANGES]]}
    recordings = [{"id": item.get("id"), "created_at": item.get("created_at"), "state": item.get("state"),
                   "chunks": len(item.get("chunks") or []), "document_title": item.get("document_title")}
                  for item in _recording_store(services).list_for_conversation(conversation["id"])]
    return {"worktree": worktree_info, "recordings": recordings}


def missing(found: dict[str, Any], worktree: str | None, recordings: str | None) -> list[str]:
    """The attached parts the request gives no valid answer for ([] = the deletion may go on)."""
    absent = []
    if found.get("worktree") and worktree not in WORKTREE_CHOICES:
        absent.append("worktree")
    if found.get("recordings") and recordings not in RECORDING_CHOICES:
        absent.append("recordings")
    return absent


def check_recordings(found: dict[str, Any], recordings: str | None) -> None:
    """Deleting recordings whose notes are being written is refused (as the recording's own Delete does)."""
    if recordings == "delete" and any(item.get("state") in BUSY_RECORDING_STATES for item in found.get("recordings") or []):
        raise ChatDeletionError(msg("Wait until the notes are written"))


async def settle(services: SandboxMedia, conversation_id: str, found: dict[str, Any], worktree: str | None,
                 recordings: str | None) -> dict[str, Any]:
    """
    Carries out the user's answers before the chat is deleted. ChatDeletionError when the worktree cannot be merged
    or kept in the trash: the caller then deletes nothing more.
    """
    from engine.coding.workspace import chat_worktree

    outcome: dict[str, Any] = {}
    if found.get("worktree"):
        current = chat_worktree.current(services, conversation_id)
        outcome["worktree"] = {"choice": worktree, "path": found["worktree"]["path"], "branch": found["worktree"]["branch"]}
        if current is not None and worktree in ("merge", "discard"):
            try:
                if worktree == "merge":
                    outcome["worktree"].update(await asyncio.to_thread(chat_worktree.merge, services, conversation_id, current))
                outcome["worktree"].update(await chat_worktree.discard(services, conversation_id, current))
            except chat_worktree.ChatWorktreeError as exc:
                raise ChatDeletionError(exc.args[0]) from exc
    if found.get("recordings"):
        store = _recording_store(services)
        kept = recordings != "delete"
        outcome["recordings"] = {"choice": recordings, "count": len(found["recordings"]),
                                 "folder": str(next(iter(store.chat_folders(conversation_id)), "")) if kept else ""}
        if not kept:
            for item in store.list_for_conversation(conversation_id):
                try:
                    await asyncio.to_thread(store.delete, item)
                except OSError as exc:
                    raise ChatDeletionError(msg("The recordings could not be deleted: {error}", error=str(exc))) from exc
            for folder in store.chat_folders(conversation_id):
                if not any(folder.iterdir()):
                    folder.rmdir()
    return outcome


async def forget_chat(services: ChatRemoval, conversation_id: str) -> None:
    """
    Removes the chat and everything of it the engine keeps (sessions, files, rows, working folder, restore points,
    review and Arena state, frozen prompt, /context snapshot): the delete route's path after `settle`, shared with the
    end of a temporary chat (remove_temporary).
    """
    import shutil

    from engine.agents.chat import context_usage
    from engine.agents.prompts import prompt_state
    from engine.coding import language_packs
    from engine.domains.computing.julia.session import manager as julia_sessions
    from engine.integrations.editor_review import forget_conversation
    from engine.storage.temporary_chat import chat_folder

    await services.kernels.reset(conversation_id)
    await julia_sessions().reset(conversation_id)                  # the chat's persistent Julia session
    language_packs.forget(conversation_id)
    await services.shells.close_conversation(conversation_id)       # its background tasks stop: none wakes it
    services.background_tasks.forget(conversation_id)
    await services.browsers.close_conversation(conversation_id)
    services.files.delete_conversation_files(conversation_id)
    workspace = chat_folder(services.settings.paths.workspace_dir, conversation_id, "workspace")
    services.conversations.delete_conversation(conversation_id)
    shutil.rmtree(workspace, ignore_errors=True)
    from engine.storage import media_home
    media_home.remove_chat(conversation_id, services.settings.paths.data_dir)   # in every home and at the legacy places
    if services.checkpoints:
        services.checkpoints.delete_conversation(conversation_id)
    forget_conversation(services, conversation_id)                 # review state of the VS Code extension
    if getattr(services, "arenas", None):
        services.arenas.delete_conversation(conversation_id)      # Arena attempts of the chat
    services.guard.forget(conversation_id)
    prompt_state.forget(services.settings.paths.data_dir, conversation_id)   # its frozen summary and memory index
    context_usage.forget(conversation_id)                          # "/context" snapshot of the chat


async def remove_temporary(services: ChatRemoval, conversation_id: str) -> dict:
    """
    The temporary chat ends, ALL of it: its turn stopped, the ordinary deletion, every row naming it or its runs, its
    folder, every path its manifest names outside it (what its turns made elsewhere, ComfyUI's copies included:
    engine/storage/temporary_chat/wipe.py), then a search of every store and of the data folder for its ids. Returns
    {"left": [what still names it], "outside": [paths it made outside its folder that could not be removed; its
    folder keeps only its manifest and the next sweep tries again]}: both empty when nothing is left.
    """
    from engine.storage.temporary_chat import container, forget, removal, wipe

    runner = getattr(getattr(services, "chat_links", None), "_runner", None)
    if runner is not None:
        await runner.stop_and_wait(conversation_id)       # a running turn must not write to a removed chat
    data_dir = services.settings.paths.data_dir
    found = await asyncio.to_thread(wipe.before, services.database, conversation_id,
                                    container(data_dir) / conversation_id)
    try:
        await forget_chat(services, conversation_id)
    except Exception as exc:                               # the rows and the folder go all the same
        logger.warning("A temporary chat's ordinary deletion stopped (%s)", type(exc).__name__)   # never its id
    await asyncio.to_thread(removal.delete_rows, services.database, conversation_id)
    outside = await asyncio.to_thread(wipe.after, data_dir, conversation_id, found)
    await asyncio.to_thread(removal.remove_folder, data_dir, conversation_id)
    forget(conversation_id)
    left = await asyncio.to_thread(wipe.leftovers, services.database, data_dir, conversation_id, found["runs"])
    if left or outside:
        logger.warning("A temporary chat left %d place(s) naming it and %d path(s) outside after its removal",
                       len(left), len(outside))
    return {"left": left, "outside": outside}


async def sweep_temporary(services: ChatRemoval, hours: float) -> int:
    """Removes the abandoned temporary chats and the orphan folders; the number of chats removed. Never raises."""
    import contextlib

    from engine.storage.chat_spaces import chat_space
    from engine.storage.temporary_chat import removal, wipe

    removed = 0
    try:
        runner = getattr(getattr(services, "chat_links", None), "_runner", None)
        for space, conversation_id in removal.abandoned(services.database, hours):
            if runner is not None and runner.is_busy(conversation_id):
                continue                                   # a turn still runs: the next sweep
            with chat_space(space) if space else contextlib.nullcontext():
                await remove_temporary(services, conversation_id)
            removed += 1
        for conversation_id in await asyncio.to_thread(removal.orphans, services):
            # an ended chat's paths it could not remove then are tried again first (wipe.retry)
            await asyncio.to_thread(wipe.retry, services.settings.paths.data_dir, conversation_id)
            await asyncio.to_thread(removal.remove_folder, services.settings.paths.data_dir, conversation_id)
    except Exception as exc:
        logger.warning("Temporary chats not swept: %s", type(exc).__name__)
    return removed


def temporary_of(services: ChatRemoval, conversation_id: str, user_id: str | None) -> dict | None:
    """
    The user's temporary chat with this id in ANY chat space (the request then runs in that space), or None: a
    temporary chat can always be deleted, even when the request's space or the registry would not find it.
    """
    from engine.core.ids import is_valid_id
    from engine.storage import space_routing

    if not is_valid_id(conversation_id):
        return None
    for space, conversation in space_routing.each(services.database,
                                                  lambda _space: services.conversations.get_conversation(conversation_id)):
        if conversation and conversation.get("temporary") and services.conversations.belongs_to(conversation, user_id):
            space_routing.enter(services.database, space or None)
            return conversation
    return None

