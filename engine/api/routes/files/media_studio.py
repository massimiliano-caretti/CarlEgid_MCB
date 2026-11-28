"""
The Media studio page (UNS-11, interface/js/components/media_studio_page.js): Audio, Translate and Video over the
chat tools (engine/api/media_studio). Every signed-in account may use it, as it may use these tools in a chat: the
tools' own rules decide (the network user's restrictions in invoke_tool, the owner-only domain agents, the heavy-job
and text limits of engine/api/network_limits.py). Its files live in the account's studio chat, or in a temporary
studio chat when the page is opened in temporary mode.

  GET    /api/media-studio/catalog?temporary=   the page's chat (made at the first call), each action's readiness,
                                                the voices, the chat's files, the jobs, the limits
  POST   /api/media-studio/run   {operation, args, files, chat_id, language}   a job started (202)
  GET    /api/media-studio/jobs                 the account's jobs, newest first
  POST   /api/media-studio/jobs/{job_id}/stop   cancels a running job
  GET    /api/media-studio/stream               Server-Sent Events: the jobs once, then after each change, at most
                                                one event every THROTTLE_S; a comment every KEEPALIVE_S. Open only
                                                while the page is shown: nothing runs for a page nobody looks at
  DELETE /api/media-studio/temporary/{chat_id}  the temporary studio chat ends: its jobs stopped, then the chat
                                                removed with every trace (engine/api/chat_deletion.remove_temporary)
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.media_studio import MediaStudioCatalog, MediaStudioDone, MediaStudioJob, MediaStudioJobs
from engine.api.dependencies import get_access, get_services, owned_conversation
from engine.core.i18n import msg
from engine.core.service_views import ToolTurn
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/media-studio", tags=["media studio"])
GUEST = "_guest"                     # engine/api/media_studio/jobs.py GUEST: this computer with nobody signed in

THROTTLE_S = 0.5
KEEPALIVE_S = 20.0


class StudioRunBody(BaseModel):
    operation: str
    chat_id: str
    args: dict[str, Any] = {}
    files: dict[str, str] = {}
    language: str = ""


def _key(access: Access) -> str:
    return access.user_id or GUEST


def _registry() -> Any:
    from engine.api.media_studio import jobs              # the studio's code loads at its first use

    return jobs.registry()


def _studio(services: ToolTurn, chat_id: str, access: Access) -> dict:
    """The account's own studio chat with this id (404 for any other chat)."""
    from engine.api.media_studio import studio_chat

    chat = owned_conversation(services, chat_id, access.user_id)
    if not studio_chat.is_studio_chat(services, chat["id"], access.user_id):
        raise HTTPException(status_code=404, detail=msg("Conversation not found"))
    return chat


@router.get("/catalog", **typed(MediaStudioCatalog))
async def catalog(temporary: bool = False, language: str = Query("", max_length=16),
                  access: Access = Depends(get_access), services: ToolTurn = Depends(get_services)):
    from engine.api.media_studio import operations, readiness, runner, studio_chat
    from engine.api.network_limits import tts_max_chars

    make = studio_chat.temporary_chat if temporary else studio_chat.studio_chat
    chat = await asyncio.to_thread(make, services, access.user_id)
    owned_conversation(services, chat["id"], access.user_id)        # the rest runs in the chat's space
    context = runner.tool_context(services, chat, access, language, None)
    ready, voices, files = await asyncio.gather(asyncio.to_thread(readiness.report, services, context),
                                                asyncio.to_thread(readiness.voices, services, context),
                                                asyncio.to_thread(studio_chat.recent_files, services, chat["id"]))
    listed = [{**operations.public(op), **ready[op.id]} for op in operations.OPERATIONS.values()]
    return {"chat": {"id": chat["id"], "temporary": bool(chat.get("temporary"))}, "owner": access.owner,
            "operations": listed, "voices": voices, "files": files, "jobs": _registry().listed(_key(access)),
            "limits": {"tts_max_chars": tts_max_chars(services.settings, access),
                       "text_chars": operations.MAX_TEXT_CHARS, "segments": operations.MAX_SEGMENTS}}


@router.post("/run", status_code=202, **typed(MediaStudioJob))
async def run(body: StudioRunBody, access: Access = Depends(get_access), services: ToolTurn = Depends(get_services)):
    from engine.api.media_studio import runner

    chat = _studio(services, body.chat_id, access)                 # on the loop: its chat space reaches the job
    job = runner.start(services, access, body.operation, body.args, body.files, chat, body.language)
    return {"job": job.public()}


@router.get("/jobs", **typed(MediaStudioJobs))
async def jobs(access: Access = Depends(get_access)):
    return {"jobs": _registry().listed(_key(access))}


@router.post("/jobs/{job_id}/stop", **typed(MediaStudioDone))
async def stop(job_id: str, access: Access = Depends(get_access)):
    if not _registry().stop(_key(access), job_id):
        raise HTTPException(status_code=404, detail=msg("Nothing to stop"))
    return {"ok": True}


async def updates(registry: Any, key: str, throttle_s: float = THROTTLE_S,
                  keepalive_s: float = KEEPALIVE_S):
    """The job events of one listener (the generator ends when the client goes: Starlette cancels it)."""
    while True:
        changed = registry.changed(key)               # taken before the list: no change is missed
        yield f"data: {json.dumps({'jobs': registry.listed(key)}, ensure_ascii=False)}\n\n"
        while True:
            try:
                await asyncio.wait_for(changed.wait(), timeout=keepalive_s)
                break
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
        await asyncio.sleep(throttle_s)               # status lines coming together make one event


@router.get("/stream")
async def stream(access: Access = Depends(get_access)):
    return StreamingResponse(updates(_registry(), _key(access)), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.delete("/temporary/{chat_id}", **typed(MediaStudioDone))
async def end_temporary(chat_id: str, access: Access = Depends(get_access), services: ToolTurn = Depends(get_services)):
    from engine.api.chat_deletion import remove_temporary, temporary_of
    from engine.api.media_studio import studio_chat

    chat = temporary_of(services, chat_id, access.user_id)          # enters the chat's space for the removal
    if chat is None or not studio_chat.is_studio_chat(services, chat_id, access.user_id):
        raise HTTPException(status_code=404, detail=msg("Conversation not found"))
    await _registry().stop_chat(chat_id)
    await remove_temporary(services, chat_id)
    studio_chat.forget_temporary(chat_id)
    return {"ok": True}
