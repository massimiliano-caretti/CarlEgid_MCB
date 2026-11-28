"""
Quiet benchmark mode (engine/llm/residency/quiet.py, TODO B1): a bench turns it on before its first turn, renews it,
and turns it off at the end; the state it records in its run says what was held back. Owner only: it pauses the
background work of every user.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.system import QuietState
from engine.api.dependencies import require_owner
from engine.llm.residency import quiet

router = APIRouter(prefix="/api/bench/quiet", tags=["bench"], dependencies=[Depends(require_owner)])


class QuietBody(BaseModel):
    on: bool
    label: str = "bench"                      # the run's name, shown in the state
    ttl_s: float = quiet.DEFAULT_TTL_S        # renewed by every call: it ends by itself if the bench dies


@router.get("", **typed(QuietState))
async def quiet_state():
    return quiet.state()


@router.post("", **typed(QuietState))
async def set_quiet(body: QuietBody):
    return quiet.hold(body.label, body.ttl_s) if body.on else quiet.release()
