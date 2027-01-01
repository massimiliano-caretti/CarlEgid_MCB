"""
Plugins of Claude Code's format (engine/integrations/plugins/), owner only (network users are refused):

  GET    /api/plugins                      the installed plugins: status, contents, approvals in force
  POST   /api/plugins/marketplace          {location, confirmed}: the plugins a marketplace lists (a git URL is
                                           downloaded ONLY with confirmed = true)
  POST   /api/plugins/preview              {kind: folder | git | marketplace, location, entry, confirmed}: stages a
                                           copy and answers its preview (preview_id); nothing is installed yet
  POST   /api/plugins/install              {preview_id, digest}: installs (or, for an installed name, updates) the
                                           previewed copy; its hooks and MCP servers stay off
  POST   /api/plugins/{name}/update        {confirmed}: stages the plugin again from its source, answers the preview
  POST   /api/plugins/{name}/enabled       {enabled, digest}: on / off (a plugin changed on disk needs its digest)
  POST   /api/plugins/{name}/consent       {group: hooks | mcp, digest, approved}
  DELETE /api/plugins/{name}               uninstall: the folder to the trash, the record removed
A change of the approved MCP servers of the enabled plugins restarts the connectors with the new list.
"""

from __future__ import annotations

import asyncio
import shutil

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.plugins import MarketplaceListing, PluginList, PluginPreviewAnswer
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.integrations.mcp_oauth import user_key
from engine.integrations.plugins import installing
from engine.security.auth.access_policy import Access
from engine.storage.plugins.manifest import PluginError
from engine.storage.plugins.registry import PluginRegistry
from engine.core.service_views import McpTools, SettingsView

router = APIRouter(prefix="/api/plugins", tags=["plugins"], dependencies=[Depends(require_owner)])
_previews = installing.PluginPreviews()


class MarketplaceBody(BaseModel):
    location: str
    confirmed: bool = False               # the owner confirmed downloading this repository


class PreviewBody(BaseModel):
    kind: str
    location: str
    entry: str = ""
    confirmed: bool = False


class InstallBody(BaseModel):
    preview_id: str
    digest: str


class UpdateBody(BaseModel):
    confirmed: bool = False


class EnabledBody(BaseModel):
    enabled: bool
    digest: str = ""


class ConsentBody(BaseModel):
    group: str
    digest: str
    approved: bool


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _registry(services: SettingsView) -> PluginRegistry:
    return PluginRegistry(services.settings.paths.data_dir)


def _refused(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=exc.args[0] if exc.args else str(exc))


def _needs_download(kind: str, location: str) -> bool:
    return kind == installing.SOURCE_GIT or location.strip().lower().startswith("https://")


def _ask_download(location: str) -> HTTPException:
    return HTTPException(status_code=409, detail=msg(
        "Confirm downloading {url}: its plugins are shown for review, nothing in it is run", url=location.strip()))


def _servers(services: SettingsView) -> dict:
    from engine.integrations.plugins.mcp_servers import plugin_server_configs
    return plugin_server_configs(services.settings)


async def _apply_mcp(services: McpTools, before: dict) -> None:
    """The connectors again when the approved servers of the enabled plugins changed (and the bridge runs)."""
    bridge = getattr(services, "mcp", None)
    if bridge is not None and getattr(services, "mcp_config", None) is not None and _servers(services) != before:
        await bridge.reload(services.mcp_config.merged_with(services.settings.mcp_servers), services.tools,
                            services.permissions)


async def _staged(services: SettingsView, access: Access, kind: str, location: str, entry: str) -> dict:
    data_dir = services.settings.paths.data_dir
    try:
        folder, source = await asyncio.to_thread(installing.stage, services.settings, data_dir, kind, location, entry)
    except ValueError as exc:                    # PluginError, package_catalog.CatalogError
        raise _refused(exc) from exc
    try:
        shown = await asyncio.to_thread(installing.staged_preview, folder, _registry(services))
    except PluginError as exc:
        shutil.rmtree(folder.parent, ignore_errors=True)
        raise _refused(exc) from exc
    return {"preview_id": _previews.add(user_key(access.user_id), folder, source, shown), "preview": shown}


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@router.get("", **typed(PluginList))
async def plugin_list(services: SettingsView = Depends(get_services)):
    return {"plugins": await asyncio.to_thread(installing.rows, _registry(services))}


@router.post("/marketplace", **typed(MarketplaceListing))
async def plugin_marketplace(body: MarketplaceBody, services: SettingsView = Depends(get_services)):
    if _needs_download("", body.location) and not body.confirmed:
        raise _ask_download(body.location)
    try:
        return await asyncio.to_thread(installing.marketplace, services.settings, services.settings.paths.data_dir,
                                       body.location)
    except ValueError as exc:
        raise _refused(exc) from exc


@router.post("/preview", **typed(PluginPreviewAnswer))
async def plugin_preview(body: PreviewBody, access: Access = Depends(require_owner),
                         services: SettingsView = Depends(get_services)):
    if _needs_download(body.kind, body.location) and not body.confirmed:
        raise _ask_download(body.location)
    return await _staged(services, access, body.kind, body.location, body.entry)


@router.post("/install", **typed(PluginList))
async def plugin_install(body: InstallBody, access: Access = Depends(require_owner),
                         services: McpTools = Depends(get_services)):
    from engine.storage.trash import Trash

    pending = _previews.take(body.preview_id, user_key(access.user_id))
    if pending is None:
        raise HTTPException(status_code=404, detail=msg("This preview is unknown or expired: preview the plugin again"))
    registry, before = _registry(services), _servers(services)
    try:
        await asyncio.to_thread(installing.install, registry, pending, body.digest, Trash.for_services(services),
                                pending.preview.get("installed") is not None)
    except PluginError as exc:
        _previews.discard(pending)
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    await _apply_mcp(services, before)
    return {"plugins": await asyncio.to_thread(installing.rows, registry)}


@router.post("/{name}/update", **typed(PluginPreviewAnswer))
async def plugin_update(name: str, body: UpdateBody, access: Access = Depends(require_owner),
                        services: SettingsView = Depends(get_services)):
    record = _registry(services).get(name)
    source = (record or {}).get("source") or {}
    if record is None or source.get("kind") not in installing.SOURCE_KINDS:
        raise HTTPException(status_code=404, detail=msg("This plugin cannot be updated from its source"))
    if _needs_download(source["kind"], str(source.get("location") or "")) and not body.confirmed:
        raise _ask_download(str(source.get("location") or ""))
    return await _staged(services, access, source["kind"], str(source.get("location") or ""),
                         str(source.get("entry") or ""))


@router.post("/{name}/enabled", **typed(PluginList))
async def plugin_enabled(name: str, body: EnabledBody, services: McpTools = Depends(get_services)):
    registry, before = _registry(services), _servers(services)
    try:
        installing.set_enabled(registry, name, body.enabled, body.digest)
    except PluginError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    await _apply_mcp(services, before)
    return {"plugins": await asyncio.to_thread(installing.rows, registry)}


@router.post("/{name}/consent", **typed(PluginList))
async def plugin_consent(name: str, body: ConsentBody, services: McpTools = Depends(get_services)):
    registry, before = _registry(services), _servers(services)
    try:
        installing.set_consent(registry, name, body.group, body.digest, body.approved)
    except PluginError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    if body.group == "mcp":
        await _apply_mcp(services, before)
    return {"plugins": await asyncio.to_thread(installing.rows, registry)}


@router.delete("/{name}", **typed(PluginList))
async def plugin_uninstall(name: str, services: McpTools = Depends(get_services)):
    from engine.storage.trash import Trash

    registry, before = _registry(services), _servers(services)
    try:
        removed = await asyncio.to_thread(installing.uninstall, registry, name, Trash.for_services(services))
    except PluginError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=msg("No plugin named {name}", name=name))
    await _apply_mcp(services, before)
    return {"plugins": await asyncio.to_thread(installing.rows, registry)}
