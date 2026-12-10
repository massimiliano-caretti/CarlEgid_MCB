"""
The agents board (PC-3.5, interface/js/components/agents_map_board.js, engine/agents/chat/agent_sessions.py).

  GET /api/agent-sessions     the caller's chats whose turn runs now, one card each: state, step, tokens, sub-agents,
                              the size of the turn's changes, the permission requests waiting, the batch item; the
                              owner also gets the `carlegid batch` runs with their counts. Read only, polled by the
                              board every few seconds while it is open and the tab visible.

Per user, like the sidebar's "still working" (GET /api/chat-active): a person sees only his own sessions, the ones
he may stop (POST /api/chat/{id}/stop) and whose permissions he may decide (POST /api/permissions/{request_id}): the
board acts only through those routes.
"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.chat_state import AgentSessions
from engine.api.dependencies import get_access, get_chat_runner, get_services
from engine.core.service_views import ChatWorkspace
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api", tags=["agents board"])


@router.get("/agent-sessions", **typed(AgentSessions))
async def agent_sessions(access: Access = Depends(get_access), runner: ChatRunner = Depends(get_chat_runner),
                         services: ChatWorkspace = Depends(get_services)):
    from engine.agents.chat import agent_sessions as board

    rows = board.sessions(runner, services, access.user_id)            # memory: read on the event loop
    if rows:
        await asyncio.to_thread(board.diff_counter().add, services, rows)   # the restore points' files
    return {"now": round(time.time(), 3), "sessions": rows,
            "batches": board.batches_view(services) if access.owner else None}
