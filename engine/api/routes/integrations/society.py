"""
Settings > News sources of the "Society & Culture" agent (engine/domains/humanities/society/sources.py). Owner only.

  GET   /api/society/sources              the list (data/society/sources.json, the defaults until changed)
  PUT   /api/society/sources              {sources: [...]}: replace the list (edit, enable / disable, remove, add)
  POST  /api/society/sources/reset        back to the default outlets
  GET   /api/society/sources/opml         the list as an OPML file (download)
  POST  /api/society/sources/opml         {opml: "<opml ...>"}: add the feeds of an OPML file not already listed

Owner only (require_owner): the agent is the owner's; a network user gets 403 on every route. Editing the list never
touches a user file.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import NewsSources
from engine.api.dependencies import get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.domains.humanities.society.personal import society_folder
from engine.domains.humanities.society.sources import Source, SourceError, SourceStore, export_opml, local_sources, merge, parse_opml
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/society", tags=["integrations"])


class SourcesBody(BaseModel):
    sources: list[dict]


class OpmlBody(BaseModel):
    opml: str


def _store(services: SettingsView) -> SourceStore:
    return SourceStore(society_folder(services.settings), local_sources(services.settings.society))


def _listing(sources: list[Source]) -> dict:
    return {"sources": [source.to_dict() for source in sources]}


@router.get("/sources", **typed(NewsSources))
async def list_sources(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    return _listing(_store(services).list())


@router.put("/sources", **typed(NewsSources))
async def replace_sources(body: SourcesBody, access: Access = Depends(require_owner),
                          services: SettingsView = Depends(get_services)):
    try:
        sources = [Source.from_dict(row) for row in body.sources if isinstance(row, dict)]
        return _listing(_store(services).save(sources))
    except SourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sources/reset")
async def reset_sources(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    return _listing(_store(services).reset())


@router.get("/sources/opml")
async def opml_export(access: Access = Depends(require_owner), services: SettingsView = Depends(get_services)):
    return Response(export_opml(_store(services).list()), media_type="text/x-opml",
                    headers={"Content-Disposition": 'attachment; filename="carlegid_news_sources.opml"'})


@router.post("/sources/opml")
async def opml_import(body: OpmlBody, access: Access = Depends(require_owner),
                      services: SettingsView = Depends(get_services)):
    store = _store(services)
    try:
        incoming = parse_opml(body.opml)
        merged, added = merge(store.list(), incoming)
        listing = _listing(store.save(merged))
    except SourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**listing, "added": [source.name for source in added], "in_file": len(incoming)}
