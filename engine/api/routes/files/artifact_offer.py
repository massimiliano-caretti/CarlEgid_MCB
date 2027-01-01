"""
"Open as artifact" under a long answer (docs/ARTIFACTS.md §8; engine/assistant/artifacts/proactive.py):

  POST /api/conversations/{conversation_id}/messages/{message_id}/artifact
       -> {artifact_id, title, kind, version, created}: the answer as an artifact of the chat, made at the first
          click, the same artifact at the next ones (its card is saved on the answer)

Per user: the chat must be the caller's own (owned_conversation, 404 otherwise) and the message one of its answers.
403 while interface.artifact_answer_offer is off.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from engine.api.contracts import typed
from engine.api.contracts.artifact_collab import AnswerArtifact
from engine.api.dependencies import get_access, get_services, owned_conversation
from engine.api.routes.files.artifacts import _run, _viewer
from engine.assistant.artifacts import proactive
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(tags=["artifacts"])


@router.post("/api/conversations/{conversation_id}/messages/{message_id}/artifact", **typed(AnswerArtifact))
async def answer_as_artifact(conversation_id: str, message_id: str, access: Access = Depends(get_access),
                             services: ConversationStorage = Depends(get_services)):
    if not proactive.offer_on(services.settings):
        raise HTTPException(status_code=403, detail=msg("Keep in the Showcase is off"))
    owned_conversation(services, conversation_id, access.user_id)
    made = await _run(proactive.make_from_message, services, _viewer(access), conversation_id, message_id)
    if made is None:
        raise HTTPException(status_code=404, detail=msg("Message not found"))
    record, created = made
    return {"artifact_id": record["id"], "title": record["title"], "kind": record["kind"],
            "version": record["current_version"], "created": created}
