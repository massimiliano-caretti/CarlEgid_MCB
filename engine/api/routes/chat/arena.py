"""
Arena routes: state of an arena (for the Arena card in the chat), apply an attempt, discard all.

Applying goes through the normal permission system: the answer is an event stream (like the chat)
that carries the permission_request of the "arena" tool; the interface shows the usual permission
dialog and the decision arrives at /api/permissions/{id}. Only then the changes are written, with
a restore point that undo_changes (or the restore-point list) can revert.
Only the owner of the computer can apply or discard: network users have no computer access.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.agents.chat.runner import ChatRunner
from engine.api.dependencies import get_access, get_chat_runner, get_services, owned_conversation
from engine.security.auth.access_policy import Access
from engine.coding.strategies.arena import ArenaError, ArenaRecord, arena_store
from engine.core import stream_events
from engine.core.i18n import msg
from engine.api.contracts import typed
from engine.api.contracts.chat_state import ArenaState
from engine.core.service_views import ChatWorkspace, ConversationStorage, ToolTurn

router = APIRouter(prefix="/api/arena", tags=["arena"])


class ApplyBody(BaseModel):
    attempt: int


def _owned_record(services: ChatWorkspace, arena_id: str, user_id: str | None) -> tuple[ArenaRecord, dict]:
    record = arena_store(services).get(arena_id)
    if not record:
        raise HTTPException(status_code=404, detail=msg("Arena not found"))
    conversation = owned_conversation(services, record.conversation_id, user_id)
    return record, conversation


def _require_computer_access(access: Access) -> None:
    if access.restricted:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))


def _project_folder(services: ConversationStorage, conversation: dict) -> Path | None:
    """Code folder open in the chat (open_project) or the one of its project."""
    folder = conversation.get("code_folder")
    if not folder and conversation.get("project_id") and services.projects:
        project = services.projects.get(conversation["project_id"])
        folder = project.get("folder") if project else None
    return Path(folder).resolve() if folder else None


@router.get("/{arena_id}", **typed(ArenaState))
async def get_arena(arena_id: str, access: Access = Depends(get_access), services: ChatWorkspace = Depends(get_services)):
    record, _ = _owned_record(services, arena_id, access.user_id)
    return record.public()


@router.post("/{arena_id}/discard", **typed(ArenaState))
async def discard_arena(arena_id: str, access: Access = Depends(get_access), services: ChatWorkspace = Depends(get_services)):
    _require_computer_access(access)
    record, _ = _owned_record(services, arena_id, access.user_id)
    try:
        arena_store(services).discard(record)
    except ArenaError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    return record.public()


@router.post("/{arena_id}/apply")
async def apply_arena(arena_id: str, body: ApplyBody, access: Access = Depends(get_access),
                      services: ToolTurn = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    _require_computer_access(access)
    record, conversation = _owned_record(services, arena_id, access.user_id)
    store = arena_store(services)
    try:
        store.check_applicable(record, body.attempt)
    except ArenaError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    if runner.is_busy(record.conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for CarlEgid to finish answering"))
    folder = _project_folder(services, conversation)
    if folder is None or str(folder) != record.project_root:
        raise HTTPException(status_code=409, detail=msg("The project open in this chat is not the one of the arena ({path})",
                                                        path=record.project_root))
    tool = services.tools.get("arena")
    arguments = {"action": "apply", "arena_id": record.id, "attempt": body.attempt}
    summary = tool.permission_summary(arguments) if tool else msg("Apply attempt {attempt} of the arena", attempt=body.attempt)

    async def events():
        queue: asyncio.Queue = asyncio.Queue()

        async def emit(event: stream_events.StreamEvent) -> None:
            await queue.put(event)

        async def decide() -> bool:
            try:
                return await services.permissions.request(record.conversation_id, "arena", arguments, summary, emit,
                                                          force_ask=True)
            finally:
                await queue.put(None)

        decision = asyncio.create_task(decide())
        try:
            while (event := await queue.get()) is not None:
                yield event.to_sse()
            yield _outcome(decision.result()).to_sse()
            yield stream_events.done().to_sse()
        finally:
            if not decision.done():
                decision.cancel()                               # client gone: the pending request is withdrawn

    def _outcome(allowed: bool) -> stream_events.StreamEvent:
        if not allowed:
            return stream_events.StreamEvent("arena_update", {"arena": record.public(), "denied": True})
        current = store.get(record.id) or record               # re-read: it may have changed while waiting
        try:
            written = store.apply(services, current, body.attempt)
        except ArenaError as exc:
            return stream_events.error(exc.args[0])
        return stream_events.StreamEvent("arena_update", {"arena": current.public(), "applied": written})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
