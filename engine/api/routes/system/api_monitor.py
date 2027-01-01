"""
The API monitor (UNS-21, interface/js/components/api_monitor_page.js), owner only: what the /v1 endpoints served
since the engine started, from memory (engine/api/compat/monitor.py), never a prompt or an answer.

  GET /api/api-monitor?limit=N    the snapshot: the last N requests (endpoint, client, caller, model, status, time to
                                  the first token, total, tokens, error line), per endpoint and model over the kept
                                  window (count, errors, p50 / p95) and since the start (count, errors, means, tokens)
  GET /api/api-monitor/stream     Server-Sent Events: the snapshot once, then again after new requests, at most one
                                  every THROTTLE_S (requests coming together make one event); a comment every
                                  KEEPALIVE_S while nothing happens. Nothing is sent and nothing runs while no page
                                  listens: the page opens it only while it is shown.
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from engine.api.compat import monitor
from engine.api.contracts import typed
from engine.api.contracts.api_monitor import ApiMonitorSnapshot
from engine.api.dependencies import require_owner

router = APIRouter(prefix="/api/api-monitor", tags=["api monitor"], dependencies=[Depends(require_owner)])

THROTTLE_S = 1.0
KEEPALIVE_S = 20.0
STREAM_LIMIT = 100


def _log(request: Request) -> monitor.RequestLog:
    return getattr(request.app.state, "v1_monitor", None) or monitor.request_log()


@router.get("", **typed(ApiMonitorSnapshot))
async def snapshot(request: Request, limit: int = Query(200, ge=0, le=monitor.MAX_SIZE)):
    return _log(request).snapshot(limit)


async def updates(log: monitor.RequestLog, throttle_s: float = THROTTLE_S, keepalive_s: float = KEEPALIVE_S):
    """The snapshot events of one listener (the generator ends when the client goes: Starlette cancels it)."""
    while True:
        changed = log.changed()                       # taken before the snapshot: no request is missed
        yield f"data: {json.dumps(log.snapshot(STREAM_LIMIT), ensure_ascii=False)}\n\n"
        while True:
            try:
                await asyncio.wait_for(changed.wait(), timeout=keepalive_s)
                break
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
        await asyncio.sleep(throttle_s)               # what comes meanwhile joins the next event


@router.get("/stream")
async def stream(request: Request):
    return StreamingResponse(updates(_log(request)), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
