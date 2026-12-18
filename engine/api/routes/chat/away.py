"""
Away mode of a chat (SG-9, engine/agents/away/): the interface's switch and the return card.

  GET  /api/chat/{id}/away            {away, since, via, items}: is the user away, and what waits for his return
  PUT  /api/chat/{id}/away            {away: bool}: the switch ("I'm away" / "I'm back")
  POST /api/chat/{id}/away/answers    the return card: {answers: {item: answer}, decisions: {item: true|false},
                                      discard}; the user is back, an allowed action is approved once for exactly its
                                      call, and the answer is the chat's next message (the interface sends it)

Each user reaches only his own chats (owned_conversation). Nothing is made on disk by a GET.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from engine.agents.away import desk as away_desk
from engine.api.contracts import typed
from engine.api.contracts.chat import AwayAnswered, AwayState
from engine.api.dependencies import current_user_id, get_services, owned_conversation
from engine.core.service_views import ChatWorkspace

router = APIRouter(prefix="/api", tags=["chat"])


class AwaySwitch(BaseModel):
    away: bool


class AwayAnswers(BaseModel):
    answers: dict[str, Any] = Field(default_factory=dict)       # item id -> the chosen label(s) or a typed answer
    decisions: dict[str, bool] = Field(default_factory=dict)    # held action id -> allowed
    discard: bool = False                                       # drop everything, send nothing


def _state(services: ChatWorkspace, conversation_id: str) -> dict:
    desk = away_desk.desk_of(services, create=False)
    if desk is None:
        return {"away": False, "since": None, "via": None, "items": []}
    return desk.state(conversation_id)


@router.get("/chat/{conversation_id}/away", **typed(AwayState))
async def away_state(conversation_id: str, user_id: str | None = Depends(current_user_id),
                     services: ChatWorkspace = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return _state(services, conversation_id)


@router.put("/chat/{conversation_id}/away", **typed(AwayState))
async def switch_away(conversation_id: str, body: AwaySwitch, user_id: str | None = Depends(current_user_id),
                      services: ChatWorkspace = Depends(get_services)):
    conversation = owned_conversation(services, conversation_id, user_id)
    desk = away_desk.desk_of(services)
    if desk is not None and not (body.away and conversation.get("temporary")):   # a temporary chat keeps nothing
        if body.away:
            desk.enter(conversation_id, user_id, away_desk.VIA_TOGGLE)
        else:
            desk.leave(conversation_id)
    return _state(services, conversation_id)


@router.post("/chat/{conversation_id}/away/answers", **typed(AwayAnswered))
async def answer_away(conversation_id: str, body: AwayAnswers, user_id: str | None = Depends(current_user_id),
                      services: ChatWorkspace = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    desk = away_desk.desk_of(services, create=False)
    if desk is None:
        return {"message": "", "approved": 0, "cleared": 0}
    return desk.settle(conversation_id, body.answers, body.decisions, discard=body.discard)
