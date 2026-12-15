"""
The interface mods of the owner's account (RG-9, engine/assistant/interface_mods/), Settings > Mods
(interface/js/components/interface_mods_settings.js). Owner only (403 from the network); with interface.mods off
the list answers on=false and every change is refused (409).

  GET    /api/interface-mods                   {on, mods, theme (the enabled theme's tokens or None), tokens allowed}
  PUT    /api/interface-mods                   {manifest: {name, kind: "theme", version, title?, description?}, css}:
                                               creates or updates a mod (400 with the reason: not a token, a value
                                               that is not plain, text under 4.5:1 on a surface)
  POST   /api/interface-mods/{name}/enable     only one theme is enabled at a time
  POST   /api/interface-mods/{name}/disable
  DELETE /api/interface-mods/{name}            the mod's folder to CarlEgid's Trash
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.interface_mods import InterfaceModsView
from engine.api.dependencies import current_user_id, get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/interface-mods", tags=["system"], dependencies=[Depends(require_owner)])


class ModBody(BaseModel):
    manifest: dict
    css: str = Field(max_length=20_000)


def _view(settings, user_id: str | None) -> dict:
    from engine.assistant.interface_mods import store, theme

    if not store.on(settings):
        return {"on": False, "mods": [], "theme": None, "tokens": []}
    return {"on": True, "mods": store.listing(settings, user_id), "theme": store.enabled_theme(settings, user_id),
            "tokens": sorted(theme.allowed_tokens())}


def _switched_on(settings) -> None:
    from engine.assistant.interface_mods import store

    if not store.on(settings):
        raise HTTPException(status_code=409, detail=msg("Interface mods are off (interface.mods in the settings)"))


@router.get("", **typed(InterfaceModsView))
async def mods(user_id: str | None = Depends(current_user_id), services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(_view, services.settings, user_id)


@router.put("", **typed(InterfaceModsView))
async def save_mod(body: ModBody, user_id: str | None = Depends(current_user_id),
                   services: SettingsView = Depends(get_services)):
    from engine.assistant.interface_mods import store

    _switched_on(services.settings)
    try:
        await asyncio.to_thread(store.save, services.settings, user_id, body.manifest, body.css)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=msg("The mod was not saved: {reason}", reason=error)) from error
    return await asyncio.to_thread(_view, services.settings, user_id)


async def _change(services: SettingsView, user_id: str | None, name: str, action) -> dict:
    _switched_on(services.settings)
    try:
        await asyncio.to_thread(action)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=msg("No mod named {name}", name=name)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=msg("The mod was not saved: {reason}", reason=error)) from error
    return await asyncio.to_thread(_view, services.settings, user_id)


@router.post("/{name}/enable", **typed(InterfaceModsView))
async def enable_mod(name: str, user_id: str | None = Depends(current_user_id),
                     services: SettingsView = Depends(get_services)):
    from engine.assistant.interface_mods import store

    return await _change(services, user_id, name, lambda: store.set_enabled(services.settings, user_id, name, True))


@router.post("/{name}/disable", **typed(InterfaceModsView))
async def disable_mod(name: str, user_id: str | None = Depends(current_user_id),
                      services: SettingsView = Depends(get_services)):
    from engine.assistant.interface_mods import store

    return await _change(services, user_id, name, lambda: store.set_enabled(services.settings, user_id, name, False))


@router.delete("/{name}", **typed(InterfaceModsView))
async def remove_mod(name: str, user_id: str | None = Depends(current_user_id),
                     services: SettingsView = Depends(get_services)):
    from engine.assistant.interface_mods import store

    return await _change(services, user_id, name, lambda: store.remove(services.settings, user_id, name))
