"""
Crash-safe resume (engine/agents/runs/turn_journal.py): which chats were interrupted while CarlEgid
was working (computer shut down, engine stopped) and the "Dismiss" of the interface card.

  GET  /api/chat-interrupted                     interrupted chats of the user (most recent first)
  GET  /api/chat/{id}/interrupted                what was interrupted in the chat (null = nothing)
  POST /api/chat/{id}/interrupted/dismiss        forget it (the card disappears)

"Continue" is an ordinary POST /api/chat with resume=true (or a message like "continue").
"""

from fastapi import APIRouter, Depends

from engine.agents.chat.runner import ChatRunner
from engine.api.dependencies import current_user_id, get_chat_runner, get_services, owned_conversation
from engine.api.contracts.chat import Dismissed, Interrupted
from engine.api.contracts.chat_state import InterruptedChats
from engine.api.contracts import typed
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api", tags=["chat"])


@router.get("/chat-interrupted", **typed(InterruptedChats))
async def interrupted_chats(user_id: str | None = Depends(current_user_id), runner: ChatRunner = Depends(get_chat_runner),
                            services: ConversationStorage = Depends(get_services)):
    items = []
    for info in runner.journal.interrupted_for_user(user_id):
        conversation = services.conversations.get_conversation(info["conversation_id"])
        if conversation and services.conversations.belongs_to(conversation, user_id) and not runner.is_busy(conversation["id"]):
            items.append({**info, "title": conversation["title"]})
    return {"conversations": items}


@router.get("/chat/{conversation_id}/interrupted", **typed(Interrupted))
async def interrupted_chat(conversation_id: str, user_id: str | None = Depends(current_user_id),
                           runner: ChatRunner = Depends(get_chat_runner), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    if runner.is_busy(conversation_id):
        return {"interrupted": None}               # already working again
    return {"interrupted": runner.journal.interrupted(conversation_id)}


@router.post("/chat/{conversation_id}/interrupted/dismiss", **typed(Dismissed))
async def dismiss_interrupted(conversation_id: str, user_id: str | None = Depends(current_user_id),
                              runner: ChatRunner = Depends(get_chat_runner), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return {"dismissed": runner.journal.dismiss(conversation_id)}
