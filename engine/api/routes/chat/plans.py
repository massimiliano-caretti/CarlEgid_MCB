"""
Plans proposed in plan mode ("Plan first"): the user edits, approves or discards them.

The plan is an attachment (kind "plan") of the assistant message; approving it here
only records the status: the interface then sends the plan as a normal turn
(plan_approved=true in /api/chat).

research_router: the default sites of a deep research's plan (UNS-14), each user's own allowed and blocked sites,
used by every research of that user (the "/research" plan card, a deep_research the model chooses) unless a run sets
its own (in this module so that start-up imports nothing more).
    GET /api/research/sites    the user's saved lists (or the engine-wide ones when nothing is saved) and the
                               engine-wide lists (agent.research_allowed_sites / research_blocked_sites)
    PUT /api/research/sites    saves the user's lists ({allow, block}: patterns, see engine/tools/web/site_rules.py);
                               a guest from the network cannot save (the guest's lists are the owner's computer's)
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.agents.modes.plan_mode import STATUSES, update_plan
from engine.api.dependencies import current_user_id, get_access, get_services, owned_conversation
from engine.core.i18n import msg
from engine.api.contracts.chat import PlanAttachment, ResearchSites
from engine.api.contracts import typed
from engine.core.service_views import ConversationStorage, SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/plans", tags=["plans"])


class PlanUpdate(BaseModel):
    text: str | None = None             # edited text of the plan
    status: str | None = None           # pending | approved | discarded


@router.patch("/{message_id}/{attachment_id}", **typed(PlanAttachment))
async def edit_plan(message_id: str, attachment_id: str, body: PlanUpdate, user_id: str | None = Depends(current_user_id),
                    services: ConversationStorage = Depends(get_services)):
    message = services.conversations.get_message(message_id)
    if not message or message["role"] != "assistant":
        raise HTTPException(status_code=404, detail=msg("Plan not found"))
    owned_conversation(services, message["conversation_id"], user_id)
    if body.status is not None and body.status not in STATUSES:
        raise HTTPException(status_code=400, detail=msg("Invalid plan status: {status}", status=body.status))
    if body.text is not None and not body.text.strip():
        raise HTTPException(status_code=400, detail=msg("The plan is empty"))
    updated = update_plan(services.database, message, attachment_id, text=body.text, status=body.status)
    if not updated:
        raise HTTPException(status_code=404, detail=msg("Plan not found"))
    return updated


# --------------------------------------------------------------------------- #
# The default sites of a deep research (UNS-14)
# --------------------------------------------------------------------------- #

research_router = APIRouter(prefix="/api/research", tags=["research"])


class SitesBody(BaseModel):
    allow: list[str] | str = []
    block: list[str] | str = []


def _view(settings, user_id: str | None) -> dict:
    from engine.agents.specialists import research_plan          # on first use: nothing at start-up
    engine_allow, engine_block = research_plan.engine_sites(settings)
    saved = research_plan.saved_sites(settings, user_id)
    return {"allow": saved["allow"] if saved else engine_allow, "block": saved["block"] if saved else [],
            "saved": saved is not None, "engine_allow": engine_allow, "engine_block": engine_block,
            "review_plan": research_plan.review_enabled(settings)}


@research_router.get("/sites", **typed(ResearchSites))
async def sites(access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    return _view(services.settings, access.user_id)


@research_router.put("/sites", **typed(ResearchSites))
async def save_sites(body: SitesBody, access: Access = Depends(get_access), services: SettingsView = Depends(get_services)):
    if access.restricted and not access.user_id:
        raise HTTPException(status_code=403, detail=msg("Sign in to save your research sites"))
    from engine.agents.specialists import research_plan
    from engine.tools.web.site_rules import parse_patterns

    allow, bad_allow = parse_patterns(body.allow)
    block, bad_block = parse_patterns(body.block)
    if bad_allow or bad_block:
        raise HTTPException(status_code=400, detail=msg("Not a site pattern: {sites}",
                                                        sites=", ".join((bad_allow + bad_block)[:5])))
    research_plan.save_sites(services.settings, access.user_id, allow, block)
    return _view(services.settings, access.user_id)
