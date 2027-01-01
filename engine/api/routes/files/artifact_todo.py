"""
The owner's "What is left" page (engine/assistant/artifacts/todo_page.py; the artifacts page's + > What is left in
CarlEgid, owner only):

  POST /api/artifact-todo    {language?}: TODO_LIST.md read again and published as the owner's ONE tracker artifact
                             (made at the first call, a new version only when the list changed)
                             -> {artifact, changed, created, items}; 404 when this install has no TODO_LIST.md
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.artifacts import ArtifactTodo
from engine.api.dependencies import get_access, get_services, require_owner
from engine.assistant.artifacts import todo_page
from engine.assistant.artifacts.service import Viewer, artifact_service
from engine.assistant.artifacts.store import ArtifactError
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/artifact-todo", tags=["artifacts"], dependencies=[Depends(require_owner)])


class TodoBody(BaseModel):
    language: str = Field("", max_length=16)


@router.post("", **typed(ArtifactTodo))
async def refresh_todo(body: TodoBody | None = None, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    viewer = Viewer(user_id=access.user["id"] if access.user else None, local=access.local)
    try:
        return await asyncio.to_thread(todo_page.refresh, artifact_service(services), viewer,
                                       services.settings.paths.data_dir, (body or TodoBody()).language)
    except todo_page.TodoMissing:
        raise HTTPException(status_code=404, detail=msg("This copy of CarlEgid has no TODO_LIST.md")) from None
    except ArtifactError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from None
