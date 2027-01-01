"""
Public (read-only) view of a shared conversation: no sign-in, only the link.

  GET /api/shared/{token}     the chat as the link's options allow (counts a view); 410 once the link expired
  GET /api/share-links        the signed-in user's own links (the guest's at this computer), for one-click revoke.
                              Deliberately NOT under /api/shared/: that prefix is open without sign-in.
  POST /api/share-links/{token}/copy   GRK-20, "Make a copy": a chat of the reader's OWN (signed in, or the guest at
                              this computer) with what the link shows now - the link's exclusions kept, no reasoning,
                              no tool output, no file (the files stay the owner's: a copy never reaches them, so a
                              revoked link stops them too). The copy has none of the source's folder, project,
                              collection or modes, and the default permission mode. A revoked or expired link copies
                              nothing. The source chat is only read.
"""

import re

from fastapi import APIRouter, Depends, HTTPException

from engine.api.contracts import typed
from engine.api.contracts.integrations import SharedConversation, SharedCopy, ShareLinks
from engine.api.dependencies import current_user_id, get_services
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.storage.share_store import SOURCE_KINDS, public_view

router = APIRouter(prefix="/api/shared", tags=["shared"])
links_router = APIRouter(prefix="/api/share-links", tags=["shared"])
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
MAX_TITLE_CHARS = 120                     # a chat name's limit (routes/chat/conversations.py MAX_CHAT_NAME_CHARS)


def _open(services: ConversationStorage, token: str) -> tuple[dict, dict]:
    """The link of a token and its chat, or the answer a visitor gets (404 unknown or revoked, 410 expired)."""
    link = services.shares.find(token) if TOKEN_PATTERN.match(token) else None
    conversation = services.conversations.get_conversation(link["conversation_id"]) if link else None
    if not conversation:
        raise HTTPException(status_code=404, detail=msg("This shared link does not exist or was revoked"))
    if link["expired"]:
        raise HTTPException(status_code=410, detail=msg("This shared link has expired"))
    return link, conversation


def _view(services: ConversationStorage, link: dict, conversation: dict) -> dict:
    owner = services.users.get(conversation["user_id"]) if conversation["user_id"] else None
    return public_view(conversation, services.conversations.list_messages(conversation["id"]),
                       owner["display_name"] if owner else "",
                       exclude_attachments=link["exclude_attachments"], exclude_sources=link["exclude_sources"])


@router.get("/{token}", **typed(SharedConversation))
async def shared_conversation(token: str, services: ConversationStorage = Depends(get_services)):
    link, conversation = _open(services, token)
    services.shares.record_view(token)
    return _view(services, link, conversation)


@links_router.get("", **typed(ShareLinks))
async def my_share_links(user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    return {"links": services.shares.list_for_user(user_id)}


@links_router.post("/{token}/copy", **typed(SharedCopy))
async def copy_shared_conversation(token: str, user_id: str | None = Depends(current_user_id),
                                   services: ConversationStorage = Depends(get_services)):
    link, conversation = _open(services, token)
    view = _view(services, link, conversation)
    messages, files_left = [], 0
    for message in view["messages"]:
        kept = [a for a in message["attachments"] if a.get("kind") in SOURCE_KINDS]   # the list of sources, no file
        files_left += len(message["attachments"]) - len(kept)
        if message["content"].strip() or kept:
            messages.append({"role": message["role"], "content": message["content"], "attachments": kept,
                             "model": message.get("model"), "created_at": message.get("created_at")})
    title = str(msg("{title} (copy)", title=view["title"]))[:MAX_TITLE_CHARS]
    # a blank source: the reader's chat, with nothing of the owner's folder, project, collection, persona or modes
    blank = {"user_id": user_id, "temporary": False, "plan_mode": False, "hints_mode": False,
             "documents_only": False, "permission_mode": "ask"}
    copy = services.conversations.fork_conversation(blank, messages, title)
    return {**copy, "copied": len(messages), "files_left": files_left}
