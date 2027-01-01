"""Web Push routes: public key, subscription of a device, test notification."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.device_inputs import PushKey, PushSubscribed, PushTested, PushUnsubscribed
from engine.api.dependencies import current_user_id, get_access, get_services
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.core.platform.network import check_public_url
from engine.core.service_views import Scheduling

router = APIRouter(prefix="/api/push", tags=["push"])


class SubscriptionBody(BaseModel):
    subscription: dict[str, Any]


class EndpointBody(BaseModel):
    endpoint: str


@router.get("/key", **typed(PushKey))
async def public_key(user_id: str | None = Depends(current_user_id), services: Scheduling = Depends(get_services)):
    """The VAPID key, or available=false when neither pywebpush nor `cryptography` is installed (in-page notifications)."""
    if not services.push.available:
        return {"key": None, "available": False, "backend": None, "devices": services.push.count(user_id)}
    return {"key": services.push.public_key(), "available": True, "backend": services.push.backend,
            "devices": services.push.count(user_id)}


@router.post("/subscribe", **typed(PushSubscribed))
async def subscribe(body: SubscriptionBody, access: Access = Depends(get_access),
                    services: Scheduling = Depends(get_services)):
    # Users connected from the network: the engine will POST to this endpoint, so it must be a public site (no SSRF)
    if access.restricted and await check_public_url(str(body.subscription.get("endpoint") or "")):
        raise HTTPException(status_code=400, detail=msg("Invalid push subscription"))
    try:
        services.push.subscribe(access.user_id, body.subscription, restricted=access.restricted)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Invalid push subscription")) from exc
    return {"ok": True, "devices": services.push.count(access.user_id)}


@router.post("/unsubscribe", **typed(PushUnsubscribed))
async def unsubscribe(body: EndpointBody, user_id: str | None = Depends(current_user_id),
                      services: Scheduling = Depends(get_services)):
    services.push.unsubscribe(body.endpoint, user_id=user_id, any_user=False)   # only the user's own devices
    return {"ok": True}


@router.post("/test", **typed(PushTested))
async def test_notification(user_id: str | None = Depends(current_user_id), services: Scheduling = Depends(get_services)):
    delivered = await services.push.send(user_id, "CarlEgid", "Push notifications are working.")
    return {"delivered": delivered}
