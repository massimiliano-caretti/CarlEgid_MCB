"""
The status line from the owner's own script (engine/coding/workspace/status_line.py):

  POST /api/status-line   {conversation_id, model?, context_used?, context_window?, seconds?, last_seconds?, effort?}
                          -> {configured, text, error, interval_s}; configured false = no script (or another
                          user's chat): the interface shows nothing and stops asking. Owner only (403 from the network)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.records import StatusLine
from engine.api.dependencies import current_user_id, get_access, get_services, require_owner
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api", tags=["system"], dependencies=[Depends(require_owner)])


class StatusLineBody(BaseModel):
    conversation_id: str
    model: str | None = Field(default=None, max_length=200)
    context_used: int | None = Field(default=None, ge=0)
    context_window: int | None = Field(default=None, ge=0)
    seconds: float | None = Field(default=None, ge=0)          # time spent answering in this chat
    last_seconds: float | None = Field(default=None, ge=0)     # the last answer
    effort: str | None = Field(default=None, max_length=20)


@router.post("/status-line", **typed(StatusLine))
async def status_line(body: StatusLineBody, user_id: str | None = Depends(current_user_id),
                      access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    from engine.coding.workspace import status_line as script

    conversation = services.conversations.get_conversation(body.conversation_id)
    if conversation is not None and not services.conversations.belongs_to(conversation, user_id):
        conversation = None
    owner = access.owner and not access.restricted
    result = await script.status_line(services, conversation, owner, body.model_dump(exclude={"conversation_id"}))
    interval = float(getattr(services.settings.interface, "status_line_interval_s", 30) or 0)
    return {**result, "interval_s": interval if result["configured"] else 0.0}
