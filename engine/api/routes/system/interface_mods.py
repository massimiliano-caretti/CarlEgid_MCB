"""
The interface mods of the owner's account (RG-9, engine/assistant/interface_mods/), Settings > Mods
(interface/js/components/interface_mods_settings.js). Owner only (403 from the network); with interface.mods off
the list answers on=false and every change is refused (409).

  GET    /api/interface-mods                   {on, mods (a panel with its frame_url), theme (the enabled theme's
                                               tokens or None), tokens allowed}
  PUT    /api/interface-mods                   {manifest: {name, kind, version, title?, description?, ...}, css?,
                                               html?}: creates or updates a mod (400 with the reason: a theme's
                                               value that is not a token or text under 4.5:1 on a surface, a panel
                                               without its page, a command that is a built-in one, a status
                                               segment's template naming a value outside the fixed list)
  POST   /api/interface-mods/{name}/enable     only one theme is enabled at a time, at most 4 panels and 3 status
                                               segments (400 beyond)
  POST   /api/interface-mods/{name}/disable
  DELETE /api/interface-mods/{name}            the mod's folder to CarlEgid's Trash
  GET    /api/interface-mods/{name}/data/{collection}   what a panel declared it reads ("todos": the account's open
                                               to-do items), read only; 403 for anything it did not declare

A panel's page itself is served at /a/_mod/... by the artifacts' page route (panel.py: the key in the address).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.interface_mods import InterfaceModsView, PanelData
from engine.api.dependencies import current_user_id, get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import MemoryKnowledge, SettingsView

router = APIRouter(prefix="/api/interface-mods", tags=["system"], dependencies=[Depends(require_owner)])


class ModBody(BaseModel):
    manifest: dict
    css: str = Field("", max_length=20_000)            # a theme's tokens
    html: str = Field("", max_length=200_000)          # a panel's page


def _view(settings, user_id: str | None) -> dict:
    from engine.assistant.interface_mods import panel, store, theme

    if not store.on(settings):
        return {"on": False, "mods": [], "theme": None, "tokens": []}
    mods = [{**mod, "frame_url": panel.frame_path(settings, user_id, mod["name"])} if mod["kind"] == "panel" else mod
            for mod in store.listing(settings, user_id)]
    return {"on": True, "mods": mods, "theme": store.enabled_theme(settings, user_id),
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
        await asyncio.to_thread(store.save, services.settings, user_id, body.manifest, body.css, body.html)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=msg("The mod was not saved: {reason}", reason=error)) from error
    return await asyncio.to_thread(_view, services.settings, user_id)


async def _change(services: SettingsView, user_id: str | None, name: str, action) -> dict:
    _switched_on(services.settings)
    try:
        await asyncio.to_thread(action)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=msg("No mod named {name}", name=name)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=msg("The mod was not saved: {reason}", reason=error)) from error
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


def _panel_reads(settings, user_id: str | None, name: str, collection: str) -> dict:
    from engine.assistant.interface_mods import store

    try:
        mod = store.get(settings, user_id, name)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=msg("No mod named {name}", name=name)) from error
    if mod["kind"] != "panel" or collection not in (mod.get("reads") or []):
        raise HTTPException(status_code=403, detail=msg("The panel did not declare that it reads {collection}",
                                                        collection=collection[:40]))
    return mod


@router.get("/{name}/data/{collection}", **typed(PanelData))
async def panel_data(name: str, collection: str, user_id: str | None = Depends(current_user_id),
                     services: MemoryKnowledge = Depends(get_services)):
    from engine.assistant.interface_mods import panel
    from engine.memory.user_actions.store import OPEN, user_action_store

    _switched_on(services.settings)
    await asyncio.to_thread(_panel_reads, services.settings, user_id, name, collection)
    items = await asyncio.to_thread(user_action_store(services).list, user_id, OPEN)
    return panel.todos(items)
