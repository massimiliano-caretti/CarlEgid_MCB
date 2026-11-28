"""
Public (read-only) view of a shared conversation: no sign-in, only the link.

  GET /api/shared/{token}     the chat as the link's options allow (counts a view); 410 once the link expired
  GET /api/share-links        the signed-in user's own links (the guest's at this computer), for one-click revoke.
                              Deliberately NOT under /api/shared/: that prefix is open without sign-in.
"""

import re

from fastapi import APIRouter, Depends, HTTPException

from engine.api.contracts import typed
from engine.api.contracts.integrations import SharedConversation, ShareLinks
from engine.api.dependencies import current_user_id, get_services
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.storage.share_store import public_view

router = APIRouter(prefix="/api/shared", tags=["shared"])
links_router = APIRouter(prefix="/api/share-links", tags=["shared"])
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


@router.get("/{token}", **typed(SharedConversation))
async def shared_conversation(token: str, services: ConversationStorage = Depends(get_services)):
    link = services.shares.find(token) if TOKEN_PATTERN.match(token) else None
    conversation = services.conversations.get_conversation(link["conversation_id"]) if link else None
    if not conversation:
        raise HTTPException(status_code=404, detail=msg("This shared link does not exist or was revoked"))
    if link["expired"]:
        raise HTTPException(status_code=410, detail=msg("This shared link has expired"))
    services.shares.record_view(token)
    owner = services.users.get(conversation["user_id"]) if conversation["user_id"] else None
    return public_view(conversation, services.conversations.list_messages(conversation["id"]),
                       owner["display_name"] if owner else "",
                       exclude_attachments=link["exclude_attachments"], exclude_sources=link["exclude_sources"])


@links_router.get("", **typed(ShareLinks))
async def my_share_links(user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    return {"links": services.shares.list_for_user(user_id)}
