"""
Routes of the shared project assistant (engine/agents/specialists/project_assistant.py).

  GET    /api/projects/{id}/shared-memory              entries, switch and what the caller may do (members)
  PUT    /api/projects/{id}/shared-memory/settings     turn the shared assistant on/off (owner)
  POST   /api/projects/{id}/shared-memory              new entry (owner and editors)
  PATCH  /api/projects/{id}/shared-memory/{entry}      change an entry (owner and editors)
  DELETE /api/projects/{id}/shared-memory/{entry}      delete an entry (owner and editors)
  GET    /api/projects/{id}/member-roles               roles of the members (members)
  PUT    /api/projects/{id}/members/{member}/role      editor | viewer (owner)

Outsiders get 404, as for the other project routes.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.agents.specialists.project_assistant import project_memory_store
from engine.api.dependencies import current_user_id, get_services
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api/projects", tags=["project memory"])


class SharedSettingsBody(BaseModel):
    enabled: bool


class EntryBody(BaseModel):
    content: str | None = None
    description: str | None = None
    kind: str | None = None
    name: str | None = None


class RoleBody(BaseModel):
    role: str


def _project_for(services: ConversationStorage, project_id: str, user_id: str | None) -> dict:
    project = services.projects.get(project_id)
    if not project or not project_memory_store(services).can_read(project, user_id):
        raise HTTPException(status_code=404, detail=msg("Project not found"))
    return project


def _editable(services: ConversationStorage, project_id: str, user_id: str | None) -> dict:
    project = _project_for(services, project_id, user_id)
    store = project_memory_store(services)
    if not store.can_edit(project, user_id):
        raise HTTPException(status_code=403, detail=msg("Only the owner and the editors of the project can change its shared memory"))
    if not store.is_enabled(project):
        raise HTTPException(status_code=409, detail=msg("The shared assistant is turned off for this project"))
    return project


@router.get("/{project_id}/shared-memory")
async def shared_memory(project_id: str, user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    project = _project_for(services, project_id, user_id)
    store = project_memory_store(services)
    role = store.member_role(project, user_id)
    return {"enabled": store.is_enabled(project), "role": role, "can_edit": store.can_edit(project, user_id),
            "is_owner": role == "owner", "entries": store.list(project_id)}


@router.put("/{project_id}/shared-memory/settings")
async def set_shared(project_id: str, body: SharedSettingsBody, user_id: str | None = Depends(current_user_id),
                     services: ConversationStorage = Depends(get_services)):
    project = _project_for(services, project_id, user_id)
    if project["user_id"] != user_id:
        raise HTTPException(status_code=403, detail=msg("Only the owner of the project can turn the shared assistant on or off"))
    project_memory_store(services).set_enabled(project_id, body.enabled)
    return await shared_memory(project_id, user_id, services)


@router.post("/{project_id}/shared-memory")
async def add_entry(project_id: str, body: EntryBody, user_id: str | None = Depends(current_user_id),
                    services: ConversationStorage = Depends(get_services)):
    _editable(services, project_id, user_id)
    try:
        return project_memory_store(services).save(project_id, body.content or "", body.description or "", body.kind or "fact",
                                                   body.name, author_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.patch("/{project_id}/shared-memory/{entry_id}")
async def update_entry(project_id: str, entry_id: str, body: EntryBody, user_id: str | None = Depends(current_user_id),
                       services: ConversationStorage = Depends(get_services)):
    _editable(services, project_id, user_id)
    try:
        entry = project_memory_store(services).update(project_id, entry_id, content=body.content, description=body.description,
                                                      kind=body.kind, author_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    if not entry:
        raise HTTPException(status_code=404, detail=msg("Entry not found"))
    return entry


@router.delete("/{project_id}/shared-memory/{entry_id}")
async def delete_entry(project_id: str, entry_id: str, user_id: str | None = Depends(current_user_id),
                       services: ConversationStorage = Depends(get_services)):
    _editable(services, project_id, user_id)
    if not project_memory_store(services).delete(project_id, entry_id):
        raise HTTPException(status_code=404, detail=msg("Entry not found"))
    return {"deleted": True}


@router.get("/{project_id}/member-roles")
async def member_roles(project_id: str, user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    _project_for(services, project_id, user_id)
    return project_memory_store(services).member_roles(project_id)


@router.put("/{project_id}/members/{member_id}/role")
async def set_member_role(project_id: str, member_id: str, body: RoleBody, user_id: str | None = Depends(current_user_id),
                          services: ConversationStorage = Depends(get_services)):
    project = services.projects.get(project_id)
    if not project or project["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Project not found"))
    if not services.projects.is_member(project_id, member_id):
        raise HTTPException(status_code=404, detail=msg("No user with this name"))
    try:
        project_memory_store(services).set_member_role(project_id, member_id, body.role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return project_memory_store(services).member_roles(project_id)
