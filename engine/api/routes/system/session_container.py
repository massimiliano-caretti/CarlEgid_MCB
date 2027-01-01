"""
The session container's state, owner only (engine/sandbox/session/report.py): Settings > Programming shows it.

  GET /api/system/session-container   the setting (sandbox.session_container), the container runtime found, the image
                                      each open project declares with its state (present / missing, how to get it)
                                      and the containers running now. Read only: nothing is started, pulled or built
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import SessionContainerState
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_owner)])


@router.get("/session-container", **typed(SessionContainerState))
async def session_container_state(services: ConversationStorage = Depends(get_services)):
    from engine.api.routes.system.system import open_code_roots
    from engine.sandbox.session.report import status

    roots = await asyncio.to_thread(open_code_roots, services)
    return await asyncio.to_thread(status, services.settings, roots)
