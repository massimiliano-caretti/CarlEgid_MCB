"""
The official skill catalogs of the Skills page (SKC-1, engine/integrations/skill_catalog.py). The owner's only
(require_owner: 403 for a network user before anything is read); his Internet work, so the WEB button blocks it.

  GET  /api/skill-catalog?refresh=false      the skills of the configured repositories (agent.skill_catalog_sources;
                                             cached a day, revalidated with ETags); fetched only when called, and the
                                             page calls it only when the owner presses Load
  POST /api/skill-catalog/install            {source, path, location, conversation_id, name, confirm_bytes}: downloads
                                             that one skill (confirm_bytes = the total the owner saw, else 409) and
                                             installs it through the strict import (skill_editor/creator.bring_in):
                                             validated, never run, never over an existing skill. dry_run: only the
                                             check and the safety review (install_review), shown before Install; an
                                             install whose review found something needs accept_review = its digest
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.skill_editor import SkillCatalog, SkillImport
from engine.api.dependencies import get_access, get_services, require_owner
from engine.core.i18n import msg
from engine.core.platform import net_block
from engine.core.service_views import ChatContext
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/skill-catalog", tags=["memory"], dependencies=[Depends(require_owner)])


class InstallBody(BaseModel):
    source: str
    path: str
    location: str = "home_agents"
    conversation_id: str | None = None
    name: str = ""
    confirm_bytes: int
    dry_run: bool = False        # True: download and check only (the safety review shown before Install)
    accept_review: str = ""      # the digest of the safety review the user read and accepted ("" = none)


@router.get("", **typed(SkillCatalog))
async def skill_catalog(refresh: bool = False, access: Access = Depends(get_access),
                        services: ChatContext = Depends(get_services)):
    from engine.integrations import skill_catalog as catalogs

    with net_block.acting_for(access.user_id):
        return await catalogs.catalog(services.settings, refresh=refresh)


@router.post("/install", **typed(SkillImport))
async def install_from_catalog(body: InstallBody, access: Access = Depends(get_access),
                               services: ChatContext = Depends(get_services)):
    from engine.api.routes.knowledge.skill_editor import _fail, _project_root
    from engine.integrations import skill_catalog as catalogs
    from engine.memory.skill_editor import creator, editor

    root = _project_root(services, access, body.conversation_id)
    try:
        _, entry = catalogs.listed(services.settings, body.source, body.path)
        if int(entry.get("total_bytes") or 0) != body.confirm_bytes:
            raise HTTPException(status_code=409, detail=msg("The skill changed since you saw it: load the catalog again"))
        creator.location_root(body.location, root)                  # an unknown location: refused before downloading
        with net_block.acting_for(access.user_id):
            package = await catalogs.download(services.settings, body.source, body.path)
        return creator.bring_in(services, package, location=body.location, name=body.name, dry_run=body.dry_run,
                                project_root=root, accept_review=body.accept_review)
    except catalogs.CatalogError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from error
    except editor.EditorError as error:
        raise _fail(error) from error
