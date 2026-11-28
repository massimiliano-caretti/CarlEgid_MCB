"""
Remote access through a private VPN (Settings > Remote access), owner only.

  GET  /api/remote           Tailscale / WireGuard detected?, addresses of this computer, URLs for the phone, steps left
  POST /api/remote/actions   adds the steps left to "To do for you" (CarlEgid never runs them: sudo is the user's)
"""

from fastapi import APIRouter, Depends

from engine.api.contracts import typed
from engine.api.contracts.integrations import RemoteAccess, RemoteActions
from engine.api.dependencies import get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.integrations.remote_access import add_steps_to_user_actions, detect
from engine.core.service_views import MemoryKnowledge, SettingsView

router = APIRouter(prefix="/api/remote", tags=["remote"])


@router.get("", **typed(RemoteAccess))
async def remote_access(_: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    detection = await detect(services.settings)
    detection["steps"] = [{**step, "title": str(step["title"]), "why": str(step["why"])} for step in detection["steps"]]
    return detection


@router.post("/actions", **typed(RemoteActions))
async def add_actions(access: Access = Depends(require_owner), services: MemoryKnowledge = Depends(get_services)):
    detection = await detect(services.settings)
    return {"items": add_steps_to_user_actions(services, access.user_id, detection["steps"])}
