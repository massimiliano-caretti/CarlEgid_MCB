"""
Arena routes: state of an arena (for the Arena card in the chat), apply an attempt, discard all.

Applying goes through the normal permission system: the answer is an event stream (like the chat)
that carries the permission_request of the "arena" tool; the interface shows the usual permission
dialog and the decision arrives at /api/permissions/{id}. Only then the changes are written, with
a restore point that undo_changes (or the restore-point list) can revert.
Only the owner of the computer can apply or discard: network users have no computer access.

Merge (SG-7): a ready isolated run's card lists the chat's other runs ready for the same project (merge_with); POST
/{arena_id}/merge merges them all (or the order given) one at a time after the same permission dialog
(engine/agents/delegation/run_merge.py), the stream carrying the status lines and, at the end, the report.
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


class MergeBody(BaseModel):
    order: list[str] = []                    # the runs to merge in this order (empty: every ready run of the chat)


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
    return {**record.public(), "merge_with": await asyncio.to_thread(_merge_with, services, record)}


def _merge_with(services: ChatWorkspace, record: ArenaRecord) -> list[str]:
    """The chat's OTHER runs ready to merge with this one into the same project ([] when it is not ready itself)."""
    from engine.coding.run_merge.runs import mergeable
    from engine.agents.delegation.run_merge import merge_candidates

    if not mergeable(record, record.project_root):
        return []
    return [other.id for other in merge_candidates(services, record.conversation_id, record.project_root)
            if other.id != record.id]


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


@router.post("/{arena_id}/merge")
async def merge_arena(arena_id: str, body: MergeBody, access: Access = Depends(get_access),
                      services: ToolTurn = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """Merges this run and the chat's other ready runs into the project (an event stream, like apply)."""
    from engine.agents.delegation.run_merge import NothingToMerge, chosen_records, merge_in_chat
    from engine.tools.framework.base import ToolContext

    _require_computer_access(access)
    record, conversation = _owned_record(services, arena_id, access.user_id)
    if runner.is_busy(record.conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for CarlEgid to finish answering"))
    folder = _project_folder(services, conversation)
    if folder is None or str(folder) != record.project_root:
        raise HTTPException(status_code=409, detail=msg("The project open in this chat is not the one of the arena ({path})",
                                                        path=record.project_root))
    order = [str(run_id) for run_id in body.order] or None      # None: every ready run, in the coordinator's order
    try:
        records = await asyncio.to_thread(chosen_records, services, record.conversation_id, record.project_root, order)
    except NothingToMerge as exc:
        raise HTTPException(status_code=409, detail=msg(
            "Nothing to merge: fewer than two isolated runs of this chat are ready for this project")) from exc
    tool = services.tools.get("arena")
    arguments = {"action": "merge", "arena_id": ",".join(order or [r.id for r in records])}
    summary = tool.permission_summary(arguments) if tool else msg("Merge the isolated runs of this chat into the project "
                                                                  "one at a time (a restore point first; a run whose "
                                                                  "merge breaks the tests is undone)")
    chosen = conversation.get("model")
    model = chosen if chosen not in (None, "", "auto") else services.settings.ollama.default_model

    async def events():
        queue: asyncio.Queue = asyncio.Queue()

        async def emit(event: stream_events.StreamEvent) -> None:
            await queue.put(event)

        async def work() -> None:
            try:
                allowed = await services.permissions.request(record.conversation_id, "arena", arguments, summary, emit,
                                                             force_ask=True)
                if not allowed:
                    await emit(stream_events.StreamEvent("arena_update", {"arena": record.public(), "denied": True}))
                    return
                context = ToolContext(conversation_id=record.conversation_id, model_name=model, services=services,
                                      emit=emit, user_id=access.user_id, project_root=folder)
                try:
                    # once allowed, never stopped halfway (a client gone does not leave a run half-merged)
                    report = await asyncio.shield(merge_in_chat(context, order))
                except NothingToMerge as exc:
                    await emit(stream_events.error(str(exc)))
                    return
                current = arena_store(services).get(record.id) or record
                await emit(stream_events.StreamEvent("arena_update", {"arena": current.public(),
                                                                      "merge": report.to_dict()}))
            finally:
                await queue.put(None)

        task = asyncio.create_task(work())
        try:
            while (event := await queue.get()) is not None:
                yield event.to_sse()
            yield stream_events.done().to_sse()
        finally:
            if not task.done():
                task.cancel()                                   # client gone: the pending request is withdrawn

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
