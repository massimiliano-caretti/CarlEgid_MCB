"""
The cloud step's state, owner only (engine/agents/strategy/cloud_step/report.py): Settings shows it next to the
escalation settings, the CLI reads it.

  GET /api/system/cloud-step   on, model, why it could not run now (problem), never-leaves, today's spend and budget,
                               the declared price, the last days
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import CloudStepState
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import ModelAccess

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_owner)])


@router.get("/cloud-step", **typed(CloudStepState))
async def cloud_step_state(services: ModelAccess = Depends(get_services)):
    from engine.agents.strategy.cloud_step.report import status

    return await asyncio.to_thread(status, services.settings, services.remote_models)
