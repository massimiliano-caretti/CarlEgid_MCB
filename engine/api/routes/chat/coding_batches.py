"""
`carlegid batch` (PC-3.2): the engine's side of the parallel headless coding sessions (engine/coding/batch/). Owner
only: the items commit and push in the owner's repositories with the owner's forge sign-in
(engine/integrations/forge/batch_items.py).

  GET  /api/coding-batches/capacity?model=&session_ram_mb=   how many items may run at once, from measured RAM /
                                                              VRAM, the model's slots and the free turn slots
  GET  /api/coding-batches                                    the batches the CLIs report (carlegid monitor)
  PUT  /api/coding-batches/{batch_id}                         a CLI's report of its batch (title, folder, items)
  POST /api/coding-batches/items/{conversation_id}/issue      {number}: the item's task from an issue of the repository
  POST /api/coding-batches/items/{conversation_id}/commit     {message}: the item's changes as one local commit on
                                                              its branch, its diff stat and recorded tests
  POST /api/coding-batches/items/{conversation_id}/pull-request   {confirm: true, title, summary, issue?}: push the
                                                              branch and open a DRAFT pull request (--open-prs only)

The items' turns are ordinary chat turns (POST /api/chat) with the permission rules of any headless run; nothing here
approves a permission. Commit and pull request act only on a chat whose worktree is on a carlegid/batch- branch, and
never while its turn runs (a turn still closing is waited for, up to IDLE_WAIT_S).
"""

from __future__ import annotations

import asyncio
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.coding_batches import (BatchCapacity, BatchCommit, BatchIssue, BatchList, BatchPullRequest,
                                                 BatchView)
from engine.api.dependencies import current_user_id, get_chat_runner, get_services, owned_conversation, require_owner
from engine.coding.batch import capacity
from engine.coding.batch.registry import registry_of
from engine.coding.workspace import chat_worktree
from engine.integrations.forge import batch_items as items
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api/coding-batches", tags=["chat-workspace"], dependencies=[Depends(require_owner)])

BATCH_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
IDLE_WAIT_S = 15.0


class BatchReportBody(BaseModel):
    title: str = Field("", max_length=200)
    folder: str = Field("", max_length=500)
    jobs: int = Field(0, ge=0, le=64)
    finished: bool = False
    items: list[dict] = Field(default_factory=list, max_length=500)


class BatchIssueBody(BaseModel):
    number: int = Field(..., ge=1)


class BatchCommitBody(BaseModel):
    message: str = Field("", max_length=500)


class BatchPullRequestBody(BaseModel):
    confirm: bool = False
    title: str = Field("", max_length=300)
    summary: str = Field("", max_length=20_000)
    issue: int | None = Field(None, ge=1)


@router.get("/capacity", **typed(BatchCapacity))
async def batch_capacity(model: str = Query("", max_length=200), session_ram_mb: int = Query(0, ge=0, le=262_144),
                         services: ConversationStorage = Depends(get_services),
                         runner: ChatRunner = Depends(get_chat_runner)):
    return await capacity.measure(services, runner, model, session_ram_mb)


@router.get("", **typed(BatchList))
async def list_batches(services: ConversationStorage = Depends(get_services)):
    return {"batches": registry_of(services).list()}


@router.put("/{batch_id}", **typed(BatchView))
async def report_batch(batch_id: str, body: BatchReportBody, services: ConversationStorage = Depends(get_services)):
    if not BATCH_ID.match(batch_id):
        raise HTTPException(status_code=400, detail="batch id: a-z, 0-9 and -, at most 41 characters")
    return registry_of(services).report(batch_id, body.model_dump())


async def _item(services: ConversationStorage, runner: ChatRunner, conversation_id: str, user_id: str | None):
    """The item's chat and worktree once its turn has ended: the CLI asks right after the stream's end, while the
    turn may still be closing, so a busy chat is waited for up to IDLE_WAIT_S, then refused."""
    conversation = owned_conversation(services, conversation_id, user_id)
    deadline = time.monotonic() + IDLE_WAIT_S
    while runner.is_busy(conversation_id):
        if time.monotonic() >= deadline:
            raise HTTPException(status_code=409, detail=msg("Wait for the answer in progress to finish"))
        await asyncio.sleep(0.2)
    return conversation, chat_worktree.current(services, conversation_id)


@router.post("/items/{conversation_id}/issue", **typed(BatchIssue))
async def item_issue(conversation_id: str, body: BatchIssueBody, user_id: str | None = Depends(current_user_id),
                     services: ConversationStorage = Depends(get_services),
                     runner: ChatRunner = Depends(get_chat_runner)):
    conversation, _ = await _item(services, runner, conversation_id, user_id)
    folder = chat_worktree.main_folder(services, conversation)
    if folder is None:
        raise HTTPException(status_code=400, detail=msg("Open a code folder in this chat first"))
    try:
        return await items.issue_task(services, conversation, folder, body.number)
    except chat_worktree.ChatWorktreeError as exc:
        raise HTTPException(status_code=502, detail=exc.args[0]) from exc


@router.post("/items/{conversation_id}/commit", **typed(BatchCommit))
async def item_commit(conversation_id: str, body: BatchCommitBody, user_id: str | None = Depends(current_user_id),
                      services: ConversationStorage = Depends(get_services),
                      runner: ChatRunner = Depends(get_chat_runner)):
    _, worktree = await _item(services, runner, conversation_id, user_id)
    try:
        return await items.commit(services, conversation_id, worktree, body.message)
    except chat_worktree.ChatWorktreeError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc


@router.post("/items/{conversation_id}/pull-request", **typed(BatchPullRequest))
async def item_pull_request(conversation_id: str, body: BatchPullRequestBody, user_id: str | None = Depends(current_user_id),
                            services: ConversationStorage = Depends(get_services),
                            runner: ChatRunner = Depends(get_chat_runner)):
    if not body.confirm:
        raise HTTPException(status_code=400, detail=msg("Opening a pull request needs your explicit confirmation"))
    _, worktree = await _item(services, runner, conversation_id, user_id)
    try:
        return await items.pull_request(services, conversation_id, worktree, body.title, body.summary, body.issue)
    except chat_worktree.ChatWorktreeError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc

