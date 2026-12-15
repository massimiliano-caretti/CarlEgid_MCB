"""
Routes of the editor integration (VS Code extension integrations/vscode-carlegid).
Only from the owner's computer: the editor is on their PC.

  POST /api/editor/context                       the extension sends the context (active file, selection, errors)
  GET  /api/editor/context                       the context as CarlEgid sees it
  GET  /api/editor/capabilities                  feature detection (older engines answer 404: the extension
                                                 falls back to what they offer)
  POST /api/editor/prewarm                       a chat panel opened: the engine may load the next turn's model in
                                                 advance (engine/integrations/editor_prewarm.py; off unless
                                                 residency.prewarm_on_open, never evicts or unloads a model)
  GET  /api/editor/changes/{chat}                files changed by the latest turn (or ?checkpoint=n) with original,
                                                 current text and hunks (engine/integrations/editor_review/)
  POST /api/editor/changes/{chat}/accept         accept hunks / a file / everything; with a note (the user's comment
                                                 on the kept change) the agent is told at its next turn
  POST /api/editor/changes/{chat}/reject         reject a hunk (original text back), a file, or everything;
                                                 the agent is told at its next turn
  POST /api/editor/changes/{chat}/undo           undo the whole turn (restore point), the agent is told
  POST /api/editor/review-diff                   review on demand: the uncommitted changes (one reviewer), or with
                                                 target / ref / reviewers the review panel of a branch or PR
                                                 (engine/coding/strategies/review_panel.py). Owner only, own chats only
  GET  /api/editor/notes/{chat}                  review notes waiting for the next turn of the agent
  GET  /api/editor/diagnostics/{chat}            problems with file:line found by the verification of the latest
                                                 coding turn (VS Code Problems panel)
  GET  /api/editor/evidence/{chat}               test runs of the latest turn with per-test results (Testing view)
  POST /api/editor/complete                      inline tab completion (fill-in-the-middle with a small model,
                                                 engine/integrations/editor_completion.py); a request whose client
                                                 went away (next keystroke) is cancelled, so Ollama stops too
  GET  /api/editor/complete/status               completion model and why completion is unavailable, if it is
  POST /api/editor/next-edit                     callers left behind by a signature change of the open file: the
                                                 next places to update (engine/integrations/editor_next_edit.py,
                                                 the signature watch of the coding agent; the extension asks only
                                                 with carlegid.completion.nextEdit on)
"""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from engine.agents.chat.runner import ChatRunner
from engine.api.dependencies import get_chat_runner, get_services, owned_conversation, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.integrations import editor_prewarm, editor_review as review
from engine.api.contracts.editor import (
    Accepted, Changes, Completion, CompletionStatus, ContextSaved, CurrentContext, Diagnostics, EditorCapabilities,
    Evidence, NextEdit, Prewarm, Rejected, Review,
)
from engine.api.contracts.conversations import RestoredFiles
from engine.api.contracts import typed
from engine.core.service_views import (ChatAgenda, ChatModels, ChatWorkspace, ConversationStorage, EditorAccess,
    EditorWork, SettingsView)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/editor", tags=["editor"])

EDITOR_API_VERSION = 3
FEATURES = ["context", "changes", "hunks", "undo_turn", "review_notes", "diagnostics", "evidence", "complete",
            "context_cards", "review_diff", "review_panel", "init", "compact", "hunk_notes", "prewarm", "next_edit"]
DISCONNECT_POLL_S = 0.03
MAX_COMPLETION_TEXT = 200_000


class AcceptBody(BaseModel):
    path: str | None = None                  # None: every file of the restore point
    hunk_ids: list[str] | None = None        # None: every hunk of the file(s)
    checkpoint: int | None = None            # None: the latest turn that changed files
    note: str = Field(default="", max_length=4000)   # the user's comment on the kept change, for the agent


class RejectBody(BaseModel):
    path: str | None = None                  # None: every file of the restore point back to the original
    hunk_id: str | None = None               # one hunk (as listed by GET changes)
    hunk: dict[str, Any] | None = None       # or an explicit hunk {old_start, new_start, removed, added}
    checkpoint: int | None = None
    reason: str = ""                         # optional words of the user for the agent


class UndoBody(BaseModel):
    checkpoint: int


class ReviewDiffBody(BaseModel):
    conversation_id: str | None = None       # the chat whose project (and model) is used; None: a temporary one
    path: str | None = None                  # project root (default: the chat's code folder)
    max_seconds: float | None = None         # time limit of the review (default: the verification level's)
    # Review panel (engine/coding/strategies/review_panel.py): any of these set = several reviewers, verified and ranked findings
    target: str | None = None                # working_tree | branch | pr | commit
    ref: str | None = Field(default=None, max_length=200)      # the branch, the commit, or the PR / MR number
    base: str | None = Field(default=None, max_length=200)     # the branch to compare with (default: the main one)
    reviewers: list[str] | None = Field(default=None, max_length=8)   # correctness, security, simplification


class PrewarmBody(BaseModel):
    conversation_id: str | None = None       # the panel's chat (its model, else the model of its last answer)
    model: str | None = Field(default=None, max_length=200)   # the model the panel sends with its next turn


class CompleteBody(BaseModel):
    prefix: str = Field(default="", max_length=MAX_COMPLETION_TEXT)       # text before the cursor (windowed)
    suffix: str = Field(default="", max_length=MAX_COMPLETION_TEXT)       # text after the cursor
    language: str = Field(default="", max_length=64)                      # VS Code language id
    path: str = Field(default="", max_length=1024)
    related: list[dict[str, Any]] = Field(default_factory=list, max_length=8)   # [{path, text}] of other open files
    multiline: bool | None = None                                          # None: decided from the cursor position


class NextEditBody(BaseModel):
    root: str = Field(max_length=4096)                                     # the workspace folder of the file
    path: str = Field(max_length=4096)                                     # the open file (absolute)
    text: str = Field(default="", max_length=MAX_COMPLETION_TEXT)         # its current (maybe unsaved) text
    before: str | None = Field(default=None, max_length=MAX_COMPLETION_TEXT)   # None: the last commit, else disk
    limit: int = Field(default=20, ge=1, le=50)


def completion_service(services: EditorWork):
    """The completion service of the engine (created on first use)."""
    if services.editor_completion is None:
        from engine.integrations.editor_completion import EditorCompletion
        services.editor_completion = EditorCompletion(services.settings.editor_completion, services.ollama,
                                                      services.models, services.residency)
    return services.editor_completion


def _error(exc: review.ReviewError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))      # English: the extension translates it


def _idle(runner: ChatRunner, conversation_id: str) -> None:
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for CarlEgid to finish answering"))


@router.post("/context", **typed(ContextSaved))
async def update_context(body: dict[str, Any], access: Access = Depends(require_owner),
                         services: EditorAccess = Depends(get_services)):
    context = services.editor.update(access.user_id, body)
    return {"ok": True, "file": context.file}


@router.get("/context", **typed(CurrentContext))
async def current_context(access: Access = Depends(require_owner), services: EditorAccess = Depends(get_services)):
    context = services.editor.current(access.user_id)
    return {"context": context.describe() if context else None}


@router.get("/capabilities", **typed(EditorCapabilities))
async def capabilities(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    from engine.security.permissions.permission_modes import auto_enabled

    # "auto_mode": the chat permission mode auto is offered (agent.auto_mode on)
    return {"api": EDITOR_API_VERSION, "features": FEATURES + (["auto_mode"] if auto_enabled(services.settings) else [])}


@router.post("/prewarm", **typed(Prewarm))
async def prewarm_on_open(body: PrewarmBody, access: Access = Depends(require_owner),
                          services: ChatModels = Depends(get_services)):
    """A chat panel opened in an editor (PC-2.4): engine/integrations/editor_prewarm.py decides, answers at once."""
    if not editor_prewarm.enabled(services.settings):
        return {"state": "off", "model": "", "reason": "residency.prewarm_on_open is off"}
    conversation, messages = None, []
    if body.conversation_id:
        conversation = owned_conversation(services, body.conversation_id, access.user_id)
        if not body.model or body.model == editor_prewarm.AUTO:          # its messages only when they decide
            messages = services.conversations.list_messages(body.conversation_id)
    return await editor_prewarm.prewarm(services, body.model, conversation, messages)


@router.get("/changes/{conversation_id}", **typed(Changes))
async def list_changes(conversation_id: str, checkpoint: int | None = None, access: Access = Depends(require_owner),
                       services: ChatWorkspace = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    owned_conversation(services, conversation_id, access.user_id)
    try:
        result = review.changes(services, conversation_id, checkpoint)
    except review.ReviewError as exc:
        raise _error(exc) from exc
    return {**result, "busy": runner.is_busy(conversation_id)}


@router.post("/changes/{conversation_id}/accept", **typed(Accepted))
async def accept_changes(conversation_id: str, body: AcceptBody, access: Access = Depends(require_owner),
                         services: ChatWorkspace = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    try:
        return review.accept(services, conversation_id, body.path, body.hunk_ids, body.checkpoint, body.note)
    except review.ReviewError as exc:
        raise _error(exc) from exc


@router.post("/changes/{conversation_id}/reject", **typed(Rejected))
async def reject_changes(conversation_id: str, body: RejectBody, access: Access = Depends(require_owner),
                         services: ChatWorkspace = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    owned_conversation(services, conversation_id, access.user_id)
    _idle(runner, conversation_id)
    try:
        if body.path is None:
            return review.reject_all(services, conversation_id, body.checkpoint)
        return {"file": review.reject(services, conversation_id, body.path, body.hunk_id, body.hunk, body.checkpoint,
                                      body.reason)}
    except review.ReviewError as exc:
        raise _error(exc) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"File not restored: {exc}") from exc


@router.post("/changes/{conversation_id}/undo", **typed(RestoredFiles))
async def undo_turn(conversation_id: str, body: UndoBody, access: Access = Depends(require_owner),
                    services: ChatWorkspace = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    owned_conversation(services, conversation_id, access.user_id)
    _idle(runner, conversation_id)
    try:
        return review.undo_turn(services, conversation_id, body.checkpoint)
    except review.ReviewError as exc:
        raise _error(exc) from exc


@router.post("/review-diff", **typed(Review))
async def review_diff(body: ReviewDiffBody, access: Access = Depends(require_owner),
                      services: ChatModels = Depends(get_services)):
    """
    "Review my diff": the uncommitted changes of the project reviewed by the independent reviewer (findings). With a
    target, a ref or reviewers: the review panel (several reviewers, findings re-checked and ranked, a fix message each).
    """
    from engine.coding.strategies.review_on_demand import ReviewOnDemandError, review_working_tree

    try:
        if body.target or body.ref or body.reviewers:
            from engine.coding.strategies.review_panel import review_panel
            return await review_panel(services, body.conversation_id, body.path, access.user_id, target_kind=body.target,
                                      ref=body.ref, base=body.base, reviewers=body.reviewers, max_seconds=body.max_seconds)
        return await review_working_tree(services, body.conversation_id, body.path, access.user_id, body.max_seconds)
    except ReviewOnDemandError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


@router.get("/notes/{conversation_id}")
async def review_notes(conversation_id: str, access: Access = Depends(require_owner),
                       services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return {"notes": review.pending_notes(services, conversation_id)}


@router.get("/diagnostics/{conversation_id}", **typed(Diagnostics))
async def diagnostics_feed(conversation_id: str, access: Access = Depends(require_owner),
                           services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return review.diagnostics(services, conversation_id)


@router.get("/evidence/{conversation_id}", **typed(Evidence))
async def evidence_feed(conversation_id: str, run_id: str | None = None, access: Access = Depends(require_owner),
                        services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return review.evidence(services, conversation_id, run_id)


@router.get("/complete/status", **typed(CompletionStatus))
async def completion_status(access: Access = Depends(require_owner), services: EditorWork = Depends(get_services)):
    return await completion_service(services).status()


@router.post("/complete", **typed(Completion))
async def complete(body: CompleteBody, request: Request, access: Access = Depends(require_owner),
                   services: EditorWork = Depends(get_services)):
    engine = completion_service(services)
    task = asyncio.create_task(engine.complete(body.prefix, body.suffix, language=body.language, path=body.path,
                                               related=body.related, multiline=body.multiline))
    # The extension aborts the request at the next keystroke: stop waiting (and stop Ollama) at once
    while True:
        done, _ = await asyncio.wait({task}, timeout=DISCONNECT_POLL_S)
        if done:
            break
        if await request.is_disconnected():
            task.cancel()
            try:
                await task
            except BaseException:
                pass
            return Response(status_code=204)
    try:
        return task.result()
    except Exception as exc:                       # Ollama down / model error: no completion, never a 500 per keystroke
        logger.info("Completion failed: %s", exc)
        return {"completion": "", "model": None, "reason": "error", "cached": False, "elapsed_ms": 0,
                "error": str(exc)[:300]}


@router.post("/next-edit", **typed(NextEdit))
async def next_edit(body: NextEditBody, request: Request, access: Access = Depends(require_owner)):
    """The next places to update after a signature change (read-only, bounded; the extension aborts it on a keystroke)."""
    from engine.integrations.editor_next_edit import NextEditError, next_edit_targets

    if await request.is_disconnected():            # already superseded by a newer version of the document
        return Response(status_code=204)
    try:
        return await asyncio.to_thread(next_edit_targets, body.root, body.path, body.text, body.before, body.limit)
    except NextEditError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
