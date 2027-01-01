"""
Morning briefing, "Picking up where you left off" (engine/assistant/personal/pick_up.py, memory.briefing_pick_up).

  GET  /api/briefing/pick-up                        the setting, the user's current cards and votes
  POST /api/briefing/pick-up/{card_id}/feedback     {vote: up | down | null}: thumbs on a card shown to the user

Per user: the cards and votes are the caller's own; a vote on a card that was never shown to the caller is a 404.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import PickUpCards, PickUpVote
from engine.api.dependencies import current_user_id, get_services
from engine.core.i18n import msg
from engine.assistant.personal.pick_up import enabled, pick_up_store
from engine.core.service_views import Presence

router = APIRouter(prefix="/api/briefing/pick-up", tags=["tasks"])


class FeedbackBody(BaseModel):
    vote: str | None = None          # up | down | None (taken back)


@router.get("", **typed(PickUpCards))
async def current_cards(user_id: str | None = Depends(current_user_id), services: Presence = Depends(get_services)):
    if not enabled(services):
        return {"enabled": False, "cards": [], "votes": {}}
    entry = pick_up_store(services).user(user_id)
    return {"enabled": True, "cards": entry["cards"], "votes": entry["votes"], "generated_at": entry["generated_at"]}


@router.post("/{card_id}/feedback", **typed(PickUpVote))
async def feedback(card_id: str, body: FeedbackBody, user_id: str | None = Depends(current_user_id),
                   services: Presence = Depends(get_services)):
    if body.vote not in (None, "up", "down"):
        raise HTTPException(status_code=400, detail=msg("The vote must be up or down"))
    result = pick_up_store(services).vote(user_id, card_id[:64], body.vote)
    if result is None:
        raise HTTPException(status_code=404, detail=msg("Card not found"))
    return result
