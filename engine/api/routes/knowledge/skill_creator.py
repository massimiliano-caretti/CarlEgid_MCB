"""
The Skill Creator and the portability of skills (SKC-1, engine/memory/skill_editor/creator.py and portable.py). The
owner's only: every route has require_owner (a network user's answer is 403 before anything is read).

  GET  /api/skill-editor/locations?conversation_id=    where a new skill can go, and the template of its body
  POST /api/skill-editor/draft    {location, name, description, body, files}   the strict check and the model's view
  POST /api/skill-editor/create   {...the same}       writes the new folder (409 when the name is taken there)
  POST /api/skill-editor/import   {path, location, name, dry_run}   a local folder or .skill / .zip archive: checked
                                  (dry_run: what it holds), then written as a new folder; nothing of it is run
  GET  /api/skill-editor/export?path=&conversation_id=&format=zip|skill   a skill folder the discovery found, as the
                                  standard archive (400 when it does not follow the standard)

The editor's modules are imported at the first request, not at start.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.skill_editor import SkillCreated, SkillDraftCheck, SkillImport, SkillLocations
from engine.api.dependencies import get_access, get_services, require_owner
from engine.api.routes.knowledge.skill_editor import _entry, _fail, _project_root, _ref
from engine.core.i18n import msg
from engine.core.service_views import ChatContext
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/skill-editor", tags=["memory"], dependencies=[Depends(require_owner)])


class NewSkillBody(BaseModel):
    location: str = "home_agents"
    conversation_id: str | None = None
    name: str = ""
    description: str = ""
    body: str = ""
    files: dict[str, str] = Field(default_factory=dict)


class ImportBody(BaseModel):
    path: str
    location: str = "home_agents"
    conversation_id: str | None = None
    name: str = ""
    dry_run: bool = True
    accept_review: str = ""      # the digest of the safety review the user read and accepted ("" = none)


@router.get("/locations", **typed(SkillLocations))
async def skill_locations(conversation_id: str | None = None, access: Access = Depends(get_access),
                          services: ChatContext = Depends(get_services)):
    from engine.memory import skill_spec
    from engine.memory.skill_editor import creator

    return {"locations": creator.locations(_project_root(services, access, conversation_id)),
            "template": skill_spec.template_body()}


@router.post("/draft", **typed(SkillDraftCheck))
async def check_new_skill(body: NewSkillBody, access: Access = Depends(get_access),
                          services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import creator, editor

    try:
        return creator.check_draft(services, body.model_dump(), _project_root(services, access, body.conversation_id))
    except editor.EditorError as error:
        raise _fail(error) from error


@router.post("/create", **typed(SkillCreated))
async def create_skill(body: NewSkillBody, access: Access = Depends(get_access),
                       services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import creator, editor

    try:
        return creator.create(services, body.model_dump(), _project_root(services, access, body.conversation_id))
    except editor.EditorError as error:
        raise _fail(error) from error


@router.post("/import", **typed(SkillImport))
async def import_skill(body: ImportBody, access: Access = Depends(get_access),
                       services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import creator, editor, portable

    try:
        package = portable.read_path(body.path)
        return creator.bring_in(services, package, location=body.location, name=body.name, dry_run=body.dry_run,
                                project_root=_project_root(services, access, body.conversation_id),
                                accept_review=body.accept_review)
    except portable.PackageProblem as problem:
        raise HTTPException(status_code=problem.status, detail=problem.message) from problem
    except editor.EditorError as error:
        raise _fail(error) from error


@router.get("/export")
async def export_skill(path: str, conversation_id: str | None = None, format: str = "zip",
                       access: Access = Depends(get_access), services: ChatContext = Depends(get_services)):
    """A skill folder as the standard archive (<name>/SKILL.md...): .zip or .skill, the same bytes."""
    from engine.memory.skill_editor import creator, editor

    if format not in ("zip", "skill"):
        raise HTTPException(status_code=400, detail=msg("Unknown format: {format}", format=format[:20]))
    entry, _ = _entry(services, access, _ref(kind="file", path=path, conversation_id=conversation_id))
    try:
        folder, data = creator.export_archive(entry["path"])
    except editor.EditorError as error:
        raise _fail(error) from error
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{folder}.{format}"'})
