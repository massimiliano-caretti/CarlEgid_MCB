"""
A project's own MCP servers (.mcp.json, engine/integrations/mcp_project.py), owner only:

  GET    /api/mcp/project?folder=...    what the folder's .mcp.json lists and where the consent stands
  POST   /api/mcp/project/consent       {folder, digest, approved}: the owner's answer for the file as it is now (the
                                        digest of the status read); a changed file refuses (409)
  DELETE /api/mcp/project?folder=...    forgets the answer (the next chat turn in that folder asks again)
The same consent the chat's permission dialog records; an approved list joins the bridge at once.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.project_mcp import ProjectMcpStatus
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import McpTools, SettingsView

router = APIRouter(prefix="/api/mcp/project", tags=["mcp"], dependencies=[Depends(require_owner)])


class ConsentBody(BaseModel):
    folder: str
    digest: str
    approved: bool


def _folder(folder: str) -> Path:
    path = Path(folder).expanduser()
    if not folder.strip() or not path.is_absolute() or not path.is_dir():
        raise HTTPException(status_code=400, detail=msg("Folder not found"))
    return path


@router.get("", **typed(ProjectMcpStatus))
async def project_mcp_status(folder: str, services: SettingsView = Depends(get_services)):
    from engine.integrations.mcp_project import project_status

    return project_status(services.settings, _folder(folder))


@router.post("/consent", **typed(ProjectMcpStatus))
async def project_mcp_consent(body: ConsentBody, services: McpTools = Depends(get_services)):
    from engine.integrations.mcp_project import STATUS_NONE, apply_to_bridge, project_status, record_consent

    root = _folder(body.folder)
    state = project_status(services.settings, root)
    if state["status"] == STATUS_NONE or body.digest != state["digest"]:
        raise HTTPException(status_code=409, detail=msg("The project's .mcp.json changed: read it again first"))
    record_consent(services.settings, root, state["digest"], body.approved, [s["name"] for s in state["servers"]])
    await apply_to_bridge(services)
    return project_status(services.settings, root)


@router.delete("", **typed(ProjectMcpStatus))
async def project_mcp_forget(folder: str, services: McpTools = Depends(get_services)):
    from engine.integrations.mcp_project import apply_to_bridge, forget_consent, project_status

    root = _folder(folder)
    forget_consent(services.settings, root)
    await apply_to_bridge(services)
    return project_status(services.settings, root)
