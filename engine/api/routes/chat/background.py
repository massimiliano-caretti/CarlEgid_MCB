"""
Background tasks of a chat (engine/agents/runs/background_registry.py): what keeps running after the tool call that
started it (shell_session start), for the interface and the clients. Per user: every route checks that the chat
belongs to the caller (404 otherwise, as for the other chat routes).

  GET  /api/chat/{id}/background-tasks                 the chat's background tasks, in start order
  POST /api/chat/{id}/background-tasks/{task}/stop     stops a running one (shell: as shell_session action='stop');
                                                       a stopped task never wakes the chat
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from engine.api.contracts import typed
from engine.api.contracts.chat import BackgroundTasks, StoppedBackgroundTask
from engine.api.dependencies import current_user_id, get_services, owned_conversation
from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda

router = APIRouter(prefix="/api", tags=["background-tasks"])


@router.get("/chat/{conversation_id}/background-tasks", **typed(BackgroundTasks))
async def list_background_tasks(conversation_id: str, user_id: str | None = Depends(current_user_id),
                                services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return {"tasks": [task.public() for task in services.background_tasks.tasks(conversation_id)]}


@router.post("/chat/{conversation_id}/background-tasks/{task_id}/stop", **typed(StoppedBackgroundTask))
async def stop_background_task(conversation_id: str, task_id: str, user_id: str | None = Depends(current_user_id),
                               services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    registry = services.background_tasks
    task = registry.get(conversation_id, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=msg("Background task not found"))
    stopped = await registry.stop(conversation_id, task_id)
    return {"stopped": stopped, "task": task.public()}
