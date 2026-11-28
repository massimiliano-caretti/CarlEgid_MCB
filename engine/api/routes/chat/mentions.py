"""
The @file / @folder mentions of a chat's project folder (owner of CarlEgid), beside the conversation routes:
  GET  /api/conversations/{id}/mentions           "@file:" / "@folder:" completion from the chat's project folder
  POST /api/conversations/{id}/mentions/resolve   the mentions of a message as context cards
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import conversation_tools as tools, typed
from engine.api.dependencies import get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ChatWorkspace, ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


class MentionsBody(BaseModel):
    text: str = Field(default="", max_length=100_000)


def _project_folder(services: ConversationStorage, conversation_id: str, access: Access) -> Path:
    """The chat's code folder, which the @file / @folder mentions read (404 / 400 when the chat has none)."""
    conversation = owned_conversation(services, conversation_id, access.user_id)
    folder = conversation.get("code_folder")
    if not folder or not Path(folder).is_dir():
        raise HTTPException(status_code=400, detail=msg("Open a project folder in this chat first"))
    return Path(folder)


@router.get("/{conversation_id}/mentions", **typed(tools.MentionSuggestions))
async def mention_suggestions(conversation_id: str, kind: str = "file", q: str = "",
                              access: Access = Depends(require_owner), services: ConversationStorage = Depends(get_services)):
    """Files (or folders) of the chat's project folder matching what is typed after "@file:" / "@folder:"."""
    from engine.integrations import file_mentions

    root = _project_folder(services, conversation_id, access)
    if kind not in file_mentions.KINDS:
        raise HTTPException(status_code=400, detail=msg("Unknown mention: {kind}", kind=kind))
    return {"items": await asyncio.to_thread(file_mentions.suggest, root, kind, q[:200])}


@router.post("/{conversation_id}/mentions/resolve", **typed(tools.ResolvedMentions))
async def resolve_mentions(conversation_id: str, body: MentionsBody, access: Access = Depends(require_owner),
                           services: ChatWorkspace = Depends(get_services)):
    """The @file / @folder mentions of a message as context cards (deny rules, secrets and links outside respected)."""
    from engine.integrations import file_mentions
    from engine.security.permissions.path_rules import ACTION_DENY, match_rule
    from engine.tools.framework.base import PATH_SCOPE_READ

    root = _project_folder(services, conversation_id, access)
    conversation = services.conversations.get_conversation(conversation_id)
    rules = services.path_rules.list(access.user_id, conversation.get("project_id")) if services.path_rules else []

    def denied(path: Path) -> bool:
        decision = match_rule(rules, PATH_SCOPE_READ, path, root)
        return bool(decision and decision.action == ACTION_DENY)

    return await asyncio.to_thread(file_mentions.resolve, root, body.text, denied)
