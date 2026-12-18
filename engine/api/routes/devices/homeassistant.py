"""
Settings > Integrations > Home Assistant (owner only): the connection of the Home Assistant agent (engine/domains/everyday/homeassistant).

  GET    /api/homeassistant          {"url", "verify_tls", "local", "token_set", "token_source", "network_users"}
                                     (the token itself is never returned)
  PUT    /api/homeassistant          {url?, verify_tls?, network_users?} saved in data/homeassistant/connection.json
  PUT    /api/homeassistant/token    {token}: the long-lived access token, saved as a secret (mode 600)
  DELETE /api/homeassistant/token    removes the saved token (an environment variable, if set, still wins)
  POST   /api/homeassistant/test     the owner's explicit check: contacts the server once (/api/ and /api/config)
                                     and answers its version, or the reason it failed
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.device_inputs import HomeAssistantConnection
from engine.api.dependencies import get_services, require_owner, recent_sign_in
from engine.core.i18n import msg
from engine.domains.everyday.homeassistant import config
from engine.domains.everyday.homeassistant.client import HAClient, HAError
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/homeassistant", tags=["homeassistant"], dependencies=[Depends(require_owner)])


class ConnectionBody(BaseModel):
    url: str | None = None
    verify_tls: bool | None = None
    network_users: dict[str, dict] | None = None    # {user_id: {"areas": [...], "entities": [...], "control": bool}}


class TokenBody(BaseModel):
    token: str


def _state(services: SettingsView) -> dict:
    connection = config.load(services.settings)
    store = config.token_store(services.settings)
    return {"url": connection.url, "verify_tls": connection.verify_tls, "local": connection.local if connection.url
            else None, "token_set": bool(store.token()), "token_source": store.source(),
            "token_env": store.env_var,
            "network_users": {key: value.to_dict() for key, value in connection.network_users.items()}}


@router.get("", **typed(HomeAssistantConnection))
async def get_connection(services: SettingsView = Depends(get_services)):
    return _state(services)


@router.put("", **typed(HomeAssistantConnection))
async def put_connection(body: ConnectionBody, services: SettingsView = Depends(get_services)):
    try:
        config.save(services.settings, body.url, body.verify_tls, body.network_users)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Invalid Home Assistant address: {reason}",
                                                        reason=str(exc))) from exc
    return _state(services)


@router.put("/token", dependencies=[Depends(recent_sign_in)], **typed(HomeAssistantConnection))
async def put_token(body: TokenBody, services: SettingsView = Depends(get_services)):
    try:
        config.token_store(services.settings).save(body.token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _state(services)


@router.delete("/token", dependencies=[Depends(recent_sign_in)], **typed(HomeAssistantConnection))
async def delete_token(services: SettingsView = Depends(get_services)):
    config.token_store(services.settings).delete()
    return _state(services)


@router.post("/test")
async def test_connection(services: SettingsView = Depends(get_services)):
    connection = config.load(services.settings)
    token = config.token_store(services.settings).token()
    if not connection.url or not token:
        raise HTTPException(status_code=409, detail=msg("Set the Home Assistant address and token first"))
    try:
        async with HAClient(connection.url, token, connection.verify_tls, connection.timeout_s,
                            connection.local, ca_bundle=connection.ca_bundle) as client:
            await client.status()
            info = await client.config()
    except HAError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "version": info.get("version"), "location_name": info.get("location_name"),
            "local": connection.local}
