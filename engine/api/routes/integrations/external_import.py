"""
Settings > Import from Claude Code / Cursor (owner only; engine/integrations/external_import):

  GET  /api/import/external                     the preview: every group with its items (new / present / shown),
                                                where a confirmed group is written, the problems of the files
  POST /api/import/external/apply               {group, digest}: writes that ONE group exactly as previewed (the
                                                digest of the preview the owner saw); a changed file refuses (409)
  POST /api/import/external/mcp/{name}/enable   starts one imported connector (added disabled by the mcp group)
  GET  /api/import/external/history             the chat sessions of Claude Code and Cursor (project, dates, messages,
                                                already imported or not); nothing is written
  POST /api/import/external/history/apply       {sessions: [{id, digest}]}: imports ONLY those sessions as the
                                                owner's chats (text only, never run); a session changed since the
                                                preview or already imported is skipped and named
Only the owner's own home folder is read; no path comes from the request.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.external_import import (HistoryImported, HistoryPreview, ImportApplied,
                                                  ImportedConnectorEnabled, ImportPreview)
from engine.api.dependencies import current_user_id, get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, McpTools, UserExtensions

router = APIRouter(prefix="/api/import/external", tags=["import"], dependencies=[Depends(require_owner)])


class ApplyBody(BaseModel):
    group: str
    digest: str


class ChosenSession(BaseModel):
    id: str
    digest: str


class HistoryBody(BaseModel):
    sessions: list[ChosenSession]


@router.get("", **typed(ImportPreview))
async def import_preview(services: UserExtensions = Depends(get_services)):
    from engine.integrations.external_import.preview import build_preview

    return build_preview(services)


@router.post("/apply", **typed(ImportApplied))
async def import_apply(body: ApplyBody, services: UserExtensions = Depends(get_services)):
    from engine.integrations.external_import.preview import ImportRefused, apply_group, build_preview

    try:
        result = apply_group(services, body.group, body.digest)
    except ImportRefused as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None
    except ValueError as exc:                          # the local settings file is not safe to edit
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    return {**result, "preview": build_preview(services)}


@router.post("/mcp/{name}/enable", **typed(ImportedConnectorEnabled))
async def enable_imported_connector(name: str, services: McpTools = Depends(get_services)):
    from engine.integrations.external_import.mcp_servers import enable_imported
    from engine.integrations.mcp_project import connector_configs

    if not enable_imported(services.mcp_config, name):
        raise HTTPException(status_code=404, detail=msg("Connector not found"))
    if services.mcp is not None:
        await services.mcp.sync(connector_configs(services), services.tools, services.permissions)
    return {"name": name, "enabled": True}


@router.get("/history", **typed(HistoryPreview))
async def history_preview(services: ConversationStorage = Depends(get_services)):
    from engine.integrations.external_import.history import build_history

    return await asyncio.to_thread(build_history, services)        # a long history is read off the event loop


@router.post("/history/apply", **typed(HistoryImported))
async def history_apply(body: HistoryBody, services: ConversationStorage = Depends(get_services),
                        user_id: str | None = Depends(current_user_id)):
    from engine.integrations.external_import.history import HistoryRefused, build_history, import_sessions

    chosen = [{"id": item.id, "digest": item.digest} for item in body.sessions]
    try:
        result = await asyncio.to_thread(import_sessions, services, user_id, chosen)
    except HistoryRefused as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from None
    return {**result, "history": await asyncio.to_thread(build_history, services)}
