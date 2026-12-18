"""
Signed outbound webhooks (Settings > Integrations > Webhooks): engine/integrations/webhooks.py. Owner only.

  GET    /api/webhooks                 {"enabled", "endpoints"} (never the secrets)
  POST   /api/webhooks                 new endpoint {name, url, allow_lan, include_report}; the signing secret is in
                                       the answer ONLY here (and after a rotation)
  POST   /api/webhooks/{id}/rotate     new signing secret (the old one stops working at once)
  POST   /api/webhooks/{id}/test       sends a signed "webhook.test" event now (only when webhooks are turned on)
  DELETE /api/webhooks/{id}            removes the endpoint and its secret
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import WebhookCreated, Webhooks
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.integrations.webhooks import EVENT_TEST, send_event, webhook_options
from engine.core.service_views import Scheduling

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"], dependencies=[Depends(require_owner)])


class EndpointBody(BaseModel):
    name: str = ""
    url: str
    allow_lan: bool = False              # a private (LAN) address or this computer: only when asked explicitly
    include_report: bool = False         # the payload carries the report excerpt (secrets masked)


def _store(services: Scheduling):
    if services.webhooks is None:
        raise HTTPException(status_code=503, detail=msg("Webhooks are not available"))
    return services.webhooks


def _endpoint(services: Scheduling, endpoint_id: str) -> dict:
    endpoint = _store(services).get(endpoint_id)
    if endpoint is None:
        raise HTTPException(status_code=404, detail=msg("Webhook not found"))
    return endpoint


@router.get("", **typed(Webhooks))
async def list_endpoints(services: Scheduling = Depends(get_services)):
    return {"enabled": bool(webhook_options(services.settings).get("enabled")), "endpoints": _store(services).list()}


@router.post("", dependencies=[Depends(recent_sign_in)], **typed(WebhookCreated))
async def create_endpoint(body: EndpointBody, services: Scheduling = Depends(get_services)):
    try:
        record, secret = _store(services).create(body.name, body.url, body.allow_lan, body.include_report)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Invalid webhook: {reason}", reason=str(exc))) from exc
    return {"endpoint": record, "secret": secret}


@router.post("/{endpoint_id}/rotate", dependencies=[Depends(recent_sign_in)])
async def rotate_secret(endpoint_id: str, services: Scheduling = Depends(get_services)):
    _endpoint(services, endpoint_id)
    return {"secret": _store(services).rotate(endpoint_id)}


@router.post("/{endpoint_id}/test")
async def test_endpoint(endpoint_id: str, services: Scheduling = Depends(get_services)):
    endpoint = _endpoint(services, endpoint_id)
    if not webhook_options(services.settings).get("enabled"):
        raise HTTPException(status_code=409, detail=msg("Webhooks are turned off (integrations.webhooks.enabled in settings.yaml)"))
    payload = {"event": EVENT_TEST, "delivery_id": new_id(), "sent_at": utc_now_iso()}
    return {"status": await send_event(services, endpoint, EVENT_TEST, payload)}


@router.delete("/{endpoint_id}")
async def delete_endpoint(endpoint_id: str, services: Scheduling = Depends(get_services)):
    if not _store(services).delete(endpoint_id):
        raise HTTPException(status_code=404, detail=msg("Webhook not found"))
    return {"deleted": True}
