"""
The chat inside an artifact (docs/ARTIFACTS.md §7; engine/assistant/artifacts/chats.py): the conversation the
artifact's chat pane continues, one per artifact and account.

  GET    /api/artifacts/{id}/chat         {artifact_id, chat_id}: its chat (null: none yet)
  POST   /api/artifacts/{id}/chat         {model?} -> {artifact_id, chat_id, created}: its chat, made now when missing

The messages go through POST /api/chat with that conversation_id and the artifact_id (chat_turn.py reads the current
version for every turn). 404 for an artifact the caller may not open (owner or an account it is shared with).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.artifact_collab import ArtifactChat
from engine.api.dependencies import get_access, get_services
from engine.api.routes.files.artifacts import _run, _viewer
from engine.assistant.artifacts.chats import ArtifactChats
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(tags=["artifacts"])


class ArtifactChatBody(BaseModel):
    model: str | None = Field(None, max_length=200)


@router.get("/api/artifacts/{artifact_id}/chat", **typed(ArtifactChat))
async def artifact_chat(artifact_id: str, access: Access = Depends(get_access),
                        services: ConversationStorage = Depends(get_services)):
    return await _run(ArtifactChats(services).find, artifact_id, _viewer(access))


@router.post("/api/artifacts/{artifact_id}/chat", **typed(ArtifactChat))
async def open_artifact_chat(artifact_id: str, body: ArtifactChatBody | None = None, access: Access = Depends(get_access),
                             services: ConversationStorage = Depends(get_services)):
    return await _run(ArtifactChats(services).open, artifact_id, _viewer(access), (body.model if body else None))
