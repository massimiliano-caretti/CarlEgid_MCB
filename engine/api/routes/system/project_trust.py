"""
The per-project trust of the programs found inside a project (engine/coding/workspace/project_trust.py): the answers
the owner gave, listed and changeable (D4, a known limitation until 2026-11-14: only by editing project_trust.json).

  GET  /api/project-trust           every project answered: {root, allowed, at, reason}
  POST /api/project-trust           {root, allowed} changes the answer of a project already answered
  POST /api/project-trust/forget    {root} forgets it: the next use asks again

Owner only: the projects are folders of this computer.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import ProjectTrustList
from engine.api.dependencies import get_services, require_owner
from engine.coding.workspace import project_trust
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/project-trust", tags=["project_trust"], dependencies=[Depends(require_owner)])


class TrustBody(BaseModel):
    root: str
    allowed: bool = False


class ForgetBody(BaseModel):
    root: str


def _listed(services: SettingsView) -> dict:
    entries = project_trust.store_for(services.settings).entries()
    rows = [{"root": root, "allowed": bool(entry.get("allowed")), "at": int(entry.get("at") or 0),
             "reason": str(entry.get("reason") or "")} for root, entry in entries.items() if isinstance(entry, dict)]
    return {"projects": sorted(rows, key=lambda row: -row["at"]),
            "mode": project_trust.mode_of(services.settings)}


@router.get("", **typed(ProjectTrustList))
async def list_trust(services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(_listed, services)


@router.post("", **typed(ProjectTrustList))
async def set_trust(body: TrustBody, services: SettingsView = Depends(get_services)):
    store = project_trust.store_for(services.settings)
    if body.root not in store.entries():
        raise HTTPException(status_code=404, detail=msg("This project has no trust answer yet"))
    await asyncio.to_thread(store.set, body.root, body.allowed, "changed in Settings")
    project_trust.reset_cache()
    return await asyncio.to_thread(_listed, services)


@router.post("/forget", **typed(ProjectTrustList))
async def forget_trust(body: ForgetBody, services: SettingsView = Depends(get_services)):
    await asyncio.to_thread(project_trust.store_for(services.settings).forget, body.root)
    project_trust.reset_cache()
    return await asyncio.to_thread(_listed, services)
