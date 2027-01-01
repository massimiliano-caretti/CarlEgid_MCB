"""
The permission mode of a chat (engine/security/permissions/permission_modes.py): ask | accept_edits | plan | auto (with
agent.auto_mode on), and the
named permission profile it uses (agent.permission_profiles, for the chat or its project).

  GET /api/permission-modes?conversation_id=   the chat's mode, its profile and the choices
  PUT /api/permission-modes                    {conversation_id, mode?, profile?}: a profile sets its mode too (unless
                                               a mode is given); "full" is refused here: it is chosen with each message
                                               and never remembered with the chat

Reserved for the owner: a network user's turns are ask or plan whatever is stored.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.system import PermissionModeState
from engine.api.dependencies import get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.security.auth.access_policy import Access
from engine.security.permissions import guardian, permission_modes as modes
from engine.core.service_views import ChatWorkspace, ConversationStorage

router = APIRouter(prefix="/api/permission-modes", tags=["permissions"])


class ModeBody(BaseModel):
    conversation_id: str
    mode: str | None = None              # ask | accept_edits | plan (None = unchanged, or the profile's)
    profile: str | None = None           # a profile name; "" = no profile for this chat; None = unchanged


# --------------------------------------------------------------------------- #
# The state shown to the clients
# --------------------------------------------------------------------------- #

def _state(services: ConversationStorage, conversation: dict) -> dict:
    problems: list[str] = []
    profiles = modes.profiles(services.settings, problems)
    name, source = modes.chosen_profile(services, conversation)
    if name and name not in profiles:
        problems.append(f"profile {name} is not defined in agent.permission_profiles: ignored")
    auto_on = modes.auto_enabled(services.settings)
    return {"conversation_id": conversation["id"], "mode": modes.public_mode(conversation, auto_on),
            "modes": modes.offered(services.settings),
            "profile": name if name in profiles else "", "profile_source": source if name in profiles else "",
            "profiles": [profile.public() for profile in profiles.values()],
            "guardian": guardian.level(services.settings), "problems": problems}


@router.get("", **typed(PermissionModeState))
async def get_mode(conversation_id: str, access: Access = Depends(require_owner),
                   services: ConversationStorage = Depends(get_services)):
    return _state(services, owned_conversation(services, conversation_id, access.user_id))


# --------------------------------------------------------------------------- #
# Switching
# --------------------------------------------------------------------------- #

@router.put("", **typed(PermissionModeState))
async def set_mode(body: ModeBody, access: Access = Depends(require_owner),
                   services: ChatWorkspace = Depends(get_services)):
    conversation = owned_conversation(services, body.conversation_id, access.user_id)
    fields: dict = {}
    mode = modes.normalise(body.mode) if body.mode is not None else None
    if body.mode is not None and mode is None:
        raise HTTPException(status_code=400, detail=msg("Unknown permission mode: {mode}", mode=body.mode))
    if mode == modes.FULL:
        raise HTTPException(status_code=400, detail=msg("Full access is chosen with each message and is never "
                                                        "remembered with the chat."))
    if mode == modes.AUTO and not modes.auto_enabled(services.settings):
        raise HTTPException(status_code=400, detail=msg("Auto mode is off (agent.auto_mode in the settings)."))
    if body.profile is not None:
        profiles = modes.profiles(services.settings)
        if body.profile and body.profile not in profiles:
            raise HTTPException(status_code=404, detail=msg("Permission profile not found: {name}", name=body.profile))
        fields["toolbox"] = modes.with_profile(conversation.get("toolbox"), body.profile)
        if mode is None and body.profile:
            mode = profiles[body.profile].mode
    if mode is not None:
        fields["plan_mode"] = mode == modes.PLAN
        if mode != modes.PLAN:
            fields["permission_mode"] = mode
        # A running turn follows at once for the edits (unless a project preset ignores "approve all"); "approve
        # all" ends with any mode chosen here
        from engine.agents.tool_choice import toolbox

        accept = mode == modes.ACCEPT_EDITS and not toolbox.blocks(
            toolbox.policy_for_conversation(services, conversation), "full_access")
        services.permissions.set_accept_edits(conversation["id"], accept)
        services.permissions.set_auto_mode(conversation["id"], mode == modes.AUTO and not toolbox.blocks(
            toolbox.policy_for_conversation(services, conversation), "full_access"))
        services.permissions.set_full_access(conversation["id"], False)
    if fields:
        conversation = services.conversations.update_conversation(conversation["id"], **fields)
    return _state(services, conversation)
