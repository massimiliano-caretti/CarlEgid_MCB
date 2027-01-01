"""
Rules that became automatic checks (SG-5, engine/memory/rule_hooks), for the memory panel:

  GET    /api/rule-hooks              the user's hooks (what each enforces, how many times and when it last fired,
                                      on / off) and, for every rule, its hook or what it would enforce or why it
                                      stays a sentence
  POST   /api/rule-hooks/offer        {"memory_id"}: the card "Make this rule an automatic check?" (a proposal,
                                      confirmed by /api/proposals/{id}/confirm); 409 with the reason when the rule
                                      cannot be checked by code
  PATCH  /api/rule-hooks/{hook_id}    {"enabled": bool}: switch it off / on
  DELETE /api/rule-hooks/{hook_id}    remove it (the rule stays a sentence of the memories)

Per user: every route reads and changes only the hooks of the signed-in user (a network user's own rules).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.records import Deleted, Proposal
from engine.api.contracts.rule_hooks import RuleHook, RuleHookStates
from engine.api.dependencies import current_user_id, get_services
from engine.core.i18n import msg
from engine.core.service_views import ChatMemory, MemoryKnowledge

router = APIRouter(prefix="/api", tags=["rule-hooks"])


class OfferBody(BaseModel):
    memory_id: str


class SwitchBody(BaseModel):
    enabled: bool


def _own_hook(services: MemoryKnowledge, hook_id: str, user_id: str | None) -> dict:
    from engine.memory.rule_hooks.store import rule_hook_store

    record = rule_hook_store(services).get(hook_id)
    if record is None or record.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail=msg("Automatic check not found"))
    return record


@router.get("/rule-hooks", **typed(RuleHookStates))
async def rule_hook_states(user_id: str | None = Depends(current_user_id),
                           services: ChatMemory = Depends(get_services)):
    from engine.memory.rule_hooks.offers import rule_states
    return rule_states(services, user_id)


@router.post("/rule-hooks/offer", **typed(Proposal))
async def offer_rule_hook(body: OfferBody, user_id: str | None = Depends(current_user_id),
                          services: ChatMemory = Depends(get_services)):
    from engine.memory.proposals import public
    from engine.memory.rule_hooks.offers import offer

    memory = services.long_term_memory.get(body.memory_id)
    if memory is None or memory.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail=msg("Memory not found"))
    proposal = offer(services, memory, user_id, None)
    if proposal is None:
        raise HTTPException(status_code=409, detail=msg("This rule cannot be checked by code: it stays a sentence"))
    return public(proposal)


@router.patch("/rule-hooks/{hook_id}", **typed(RuleHook))
async def switch_rule_hook(hook_id: str, body: SwitchBody, user_id: str | None = Depends(current_user_id),
                           services: MemoryKnowledge = Depends(get_services)):
    from engine.memory.rule_hooks.offers import public_hook
    from engine.memory.rule_hooks.store import rule_hook_store

    _own_hook(services, hook_id, user_id)
    return public_hook(rule_hook_store(services).set_enabled(hook_id, body.enabled) or {})


@router.delete("/rule-hooks/{hook_id}", **typed(Deleted))
async def remove_rule_hook(hook_id: str, user_id: str | None = Depends(current_user_id),
                           services: MemoryKnowledge = Depends(get_services)):
    from engine.memory.rule_hooks.store import rule_hook_store

    _own_hook(services, hook_id, user_id)
    return {"deleted": rule_hook_store(services).remove(hook_id)}
