"""
Where a chat works on this computer (owner only: these are folders of the computer).

Added folders ("/add-dir", engine/coding/workspace/added_folders.py):
  GET    /api/conversations/{id}/folders            {main, folders}
  POST   /api/conversations/{id}/folders            {path}: adds a folder (same checks as opening a project)
  DELETE /api/conversations/{id}/folders?path=...   removes it from the chat's list (the folder is not touched)

Code references of the answers (`path/file.py:42`, engine/coding/workspace/code_excerpt.py):
  GET    /api/conversations/{id}/code?path=...&line=..&end=..   read-only excerpt of a file of the chat's folders

Isolated worktree ("/worktree", engine/coding/workspace/chat_worktree.py):
  GET  /api/conversations/{id}/worktree             state: active, branch, the files changed in the copy
  POST /api/conversations/{id}/worktree             starts the mode (a code folder must be open); {branch, from_head}:
                                                    a `carlegid batch` item's branch, from the last commit
  POST /api/conversations/{id}/worktree/merge       {confirm: true, close?}: writes the changes into the real folder
  POST /api/conversations/{id}/worktree/discard     {confirm: true}: ends the mode, the copy goes to the trash
Merge and discard act only with confirm=true (the interface asks first, showing the files) and never while a turn of
the chat is running.

Commands of the "/" menus (engine/agents/custom/slash_invocation.py):
  GET  /api/conversations/{id}/commands             {commands, warnings}: the skills and file commands of the chat's
                                                    folder and of the owner, "/name" in the web composer and VS Code
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from engine.agents.chat.runner import ChatRunner
from engine.api.dependencies import current_user_id, get_chat_runner, get_services, owned_conversation, require_owner
from engine.coding.workspace import added_folders, chat_worktree, code_excerpt
from engine.core.i18n import msg
from engine.api.contracts.conversations import ChatCommands, ChatFolders, CodeExcerpt, WorktreeState
from engine.api.contracts.chat_state import WorktreeOutcome
from engine.api.contracts import typed
from engine.core.service_views import ChatMemory, ChatWorkspace, ConversationStorage, SettingsView

router = APIRouter(prefix="/api/conversations", tags=["chat-workspace"], dependencies=[Depends(require_owner)])


class FolderBody(BaseModel):
    path: str


class WorktreeStartBody(BaseModel):
    branch: str = Field("", max_length=100)     # a batch item's new branch, carlegid/batch-... ("" = carlegid/chat-...)
    from_head: bool = False                     # from the last commit, without the folder's uncommitted changes


class ConfirmBody(BaseModel):
    confirm: bool = False
    close: bool = False                     # merge: also end the mode afterwards (the copy goes to the trash)


def _folders(services: SettingsView, conversation: dict) -> dict:
    return {"main": conversation.get("code_folder") or "", "folders": added_folders.stored_folders(conversation),
            "max": added_folders.MAX_ADDED_FOLDERS}


@router.get("/{conversation_id}/folders", **typed(ChatFolders))
async def list_folders(conversation_id: str, user_id: str | None = Depends(current_user_id),
                       services: ConversationStorage = Depends(get_services)):
    return _folders(services, owned_conversation(services, conversation_id, user_id))


@router.post("/{conversation_id}/folders", **typed(ChatFolders))
async def add_folder(conversation_id: str, body: FolderBody, user_id: str | None = Depends(current_user_id),
                     services: ChatWorkspace = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, user_id)
    try:
        added_folders.add_folder(services, conversation, body.path, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return _folders(services, services.conversations.get_conversation(conversation_id))


@router.delete("/{conversation_id}/folders", **typed(ChatFolders))
async def remove_folder(conversation_id: str, path: str, user_id: str | None = Depends(current_user_id),
                        services: ConversationStorage = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, user_id)
    added_folders.remove_folder(services, conversation, path)
    return _folders(services, services.conversations.get_conversation(conversation_id))


@router.get("/{conversation_id}/code", **typed(CodeExcerpt))
async def code_excerpt_of(conversation_id: str, path: str = Query(..., max_length=code_excerpt.MAX_PATH_LENGTH),
                          line: int | None = Query(None, ge=1), end: int | None = Query(None, ge=1),
                          user_id: str | None = Depends(current_user_id), services: ChatWorkspace = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, user_id)
    try:
        return await asyncio.to_thread(code_excerpt.read_excerpt, services, conversation, user_id, path, line, end)
    except code_excerpt.CodeExcerptError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.args[0]) from exc


def _idle(runner: ChatRunner, conversation_id: str) -> None:
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer in progress to finish"))


@router.get("/{conversation_id}/worktree", **typed(WorktreeState))
async def worktree_state(conversation_id: str, user_id: str | None = Depends(current_user_id),
                         services: ConversationStorage = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, user_id)
    return await asyncio.to_thread(chat_worktree.status, services, conversation)


@router.post("/{conversation_id}/worktree", **typed(WorktreeState))
async def start_worktree(conversation_id: str, body: WorktreeStartBody | None = None,
                         user_id: str | None = Depends(current_user_id),
                         services: ConversationStorage = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    conversation = owned_conversation(services, conversation_id, user_id)
    _idle(runner, conversation_id)
    body = body or WorktreeStartBody()
    try:
        await chat_worktree.start(services, conversation, branch=body.branch, from_head=body.from_head)
    except chat_worktree.ChatWorktreeError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return await asyncio.to_thread(chat_worktree.status, services, conversation)


def _active(services: SettingsView, conversation_id: str):
    worktree = chat_worktree.current(services, conversation_id)
    if worktree is None:
        raise HTTPException(status_code=404, detail=msg("This chat is not running in a worktree"))
    return worktree


@router.post("/{conversation_id}/worktree/merge", **typed(WorktreeOutcome))
async def merge_worktree(conversation_id: str, body: ConfirmBody, user_id: str | None = Depends(current_user_id),
                         services: ChatWorkspace = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    conversation = owned_conversation(services, conversation_id, user_id)
    if not body.confirm:
        raise HTTPException(status_code=400, detail=msg("Confirm the merge first"))
    _idle(runner, conversation_id)
    worktree = _active(services, conversation_id)
    try:
        result = await asyncio.to_thread(chat_worktree.merge, services, conversation_id, worktree)
        if body.close:
            result.update(await chat_worktree.discard(services, conversation_id, worktree))
    except chat_worktree.ChatWorktreeError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    return {**result, "state": await asyncio.to_thread(chat_worktree.status, services, conversation)}


@router.post("/{conversation_id}/worktree/discard", **typed(WorktreeOutcome))
async def discard_worktree(conversation_id: str, body: ConfirmBody, user_id: str | None = Depends(current_user_id),
                           services: ConversationStorage = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    conversation = owned_conversation(services, conversation_id, user_id)
    if not body.confirm:
        raise HTTPException(status_code=400, detail=msg("Confirm the discard first"))
    _idle(runner, conversation_id)
    worktree = _active(services, conversation_id)
    try:
        result = await chat_worktree.discard(services, conversation_id, worktree)
    except chat_worktree.ChatWorktreeError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    return {**result, "state": await asyncio.to_thread(chat_worktree.status, services, conversation)}


@router.get("/{conversation_id}/commands", **typed(ChatCommands))
async def list_commands(conversation_id: str, user_id: str | None = Depends(current_user_id),
                        services: ChatMemory = Depends(get_services)):
    """The skills and file commands the chat can run as "/name [arguments]" (project first, then the owner's)."""
    from pathlib import Path
    from engine.agents.custom import slash_invocation

    conversation = owned_conversation(services, conversation_id, user_id)
    folder = conversation.get("code_folder")
    root = Path(folder) if folder and Path(folder).is_dir() else None
    return await asyncio.to_thread(slash_invocation.menu, services, root)
