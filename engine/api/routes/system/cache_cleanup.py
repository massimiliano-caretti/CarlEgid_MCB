"""
The cache cleanup (UNS-25, interface/js/components/cache_cleanup_page.js), owner only: what CarlEgid's caches and
regenerable data take, and freeing what the owner picks into the Trash (engine/maintenance/cache_cleanup/).

  GET  /api/cache-cleanup           the catalog (no disk walk: the last sizes measured in this engine's life), why
                                    nothing can be freed now (a chat turn, a person's free time) and the Trash's days
  GET  /api/cache-cleanup/sizes     Server-Sent Events: one {"type": "size", "id", bytes, files, ms...} per item as it is
                                    measured, {"type": "waiting", "reason"} while a chat turn or a person's free time
                                    runs (the walk waits: it never competes with a turn for the disk), then
                                    {"type": "done", "ms"}; it stops when the page goes away
  POST /api/cache-cleanup/plan      {items: [ids]} -> the exact moves, what is left in use, what is refused, and a
                                    one-time token; nothing moves
  POST /api/cache-cleanup/free      {token} -> the plan's moves into the Trash, after the owner's confirmation
Both writes are refused (409) while a chat turn runs or a person is busy.
"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.cache_cleanup import CacheCatalog, CacheFreed, CachePlan
from engine.api.dependencies import get_chat_runner, get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/cache-cleanup", tags=["cache cleanup"], dependencies=[Depends(require_owner)])
WAIT_S = 1.0                         # how often a waiting measurement looks again


class PlanBody(BaseModel):
    items: list[str] = Field(default_factory=list, max_length=64)


class FreeBody(BaseModel):
    token: str = Field(min_length=1, max_length=64)


def _busy(runner, services: SettingsView) -> str:
    from engine.maintenance.cache_cleanup import cleanup

    try:
        return cleanup.busy_reason(runner, services)
    except RuntimeError:                         # the turns changed while read from a worker thread: wait, to be sure
        return msg("A chat turn is running: try again when it ends")


@router.get("", **typed(CacheCatalog))
async def catalog_view(services: SettingsView = Depends(get_services), runner=Depends(get_chat_runner)):
    import os

    from engine.maintenance.cache_cleanup import catalog, measure
    from engine.storage.trash import Trash

    items = [{"id": place.item.id, "group": place.item.group, "title": place.item.title, "what": place.item.what,
              "note": place.item.note, "mode": place.item.mode, "chosen": place.item.chosen, "path": str(place.root),
              "exists": os.path.lexists(place.root), "protected": place.protected,
              "last": measure.LAST.get(place.item.id)} for place in catalog.places(services.settings)]
    return {"items": items, "busy": _busy(runner, services), "trash_days": Trash.for_services(services).days}


async def size_events(services: SettingsView, runner, wait_s: float = WAIT_S):
    """The measurement stream (module docstring); Starlette cancels it when the page goes away."""
    from engine.maintenance.cache_cleanup import catalog, measure

    started = time.perf_counter()
    for place in catalog.places(services.settings):
        announced = False
        while reason := _busy(runner, services):
            if not announced:
                yield f"data: {json.dumps({'type': 'waiting', 'reason': reason}, ensure_ascii=False)}\n\n"
                announced = True
            await asyncio.sleep(wait_s)
        size = await asyncio.to_thread(measure.measure_place, place)
        yield f"data: {json.dumps({'type': 'size', 'id': place.item.id, **size.as_dict()})}\n\n"
    yield f"data: {json.dumps({'type': 'done', 'ms': round((time.perf_counter() - started) * 1000, 1)})}\n\n"


@router.get("/sizes")
async def sizes(services: SettingsView = Depends(get_services), runner=Depends(get_chat_runner)):
    return StreamingResponse(size_events(services, runner), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/plan", **typed(CachePlan))
async def plan(body: PlanBody, services: SettingsView = Depends(get_services), runner=Depends(get_chat_runner)):
    from engine.maintenance.cache_cleanup import cleanup

    if reason := _busy(runner, services):
        raise HTTPException(status_code=409, detail=reason)
    try:
        made = await asyncio.to_thread(cleanup.make_plan, body.items, services.settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Unknown items: {items}", items=str(exc))) from None
    return made.public()


@router.post("/free", **typed(CacheFreed))
async def free(body: FreeBody, services: SettingsView = Depends(get_services), runner=Depends(get_chat_runner)):
    from engine.maintenance.cache_cleanup import cleanup
    from engine.storage.trash import Trash

    if reason := _busy(runner, services):
        raise HTTPException(status_code=409, detail=reason)
    found = cleanup.take_plan(body.token)
    if found is None:
        raise HTTPException(status_code=410, detail=msg("This choice expired: look at the list again and confirm"))
    return await asyncio.to_thread(cleanup.free, found, services.settings, Trash.for_services(services),
                                   lambda: _busy(runner, services))
