"""
The skills editor's routes (UNS-15, engine/memory/skill_editor/). A skill is named by kind + id (a learned skill) or
kind + path (a SKILL.md the discovery found; conversation_id: one of the caller's chats, whose open project is looked
in too).

  GET  /api/skill-editor/folders?conversation_id=      the SKILL.md files (owner only), each with its strict verdict
                                                       against the Agent Skills standard ("spec", SKC-1)
  GET  /api/skill-editor/skill?kind=&id=&path=&...     the draft as stored
  POST /api/skill-editor/check     {ref, fields}       errors, warnings and the model's view of the draft
  PUT  /api/skill-editor/skill     {ref, fields, base_hash, confirm}   save (the previous state kept first)
  GET  /api/skill-editor/versions?kind=&id=&path=&...  the kept versions, newest first
  POST /api/skill-editor/restore   {ref, version_id, base_hash, confirm}
  POST /api/skill-editor/test      {ref, query}        would this request select the skill today

Access: a learned skill is per user (a network user too): another user's answers 404. A SKILL.md of the home or a
project is the owner's only (403 for anyone else); its in-place save or restore answers 428 until the owner confirms,
409 when the file changed since it was opened. A plugin's skill is read-only (403 on save).

The Skill Creator, import and export: engine/api/routes/knowledge/skill_creator.py (SKC-1).
The editor itself (engine/memory/skill_editor/) is imported at the first request, not at start: the routes register
as always.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.skill_editor import SkillCheck, SkillDraft, SkillFolders, SkillTest, SkillVersionList
from engine.api.dependencies import get_access, get_services, owned_conversation, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ChatContext
from engine.memory import agent_skills
from engine.security.auth.access_policy import Access

if TYPE_CHECKING:
    from engine.memory.skill_editor.editor import EditorError

KIND_LEARNED, KIND_FILE = "learned", "file"        # skill_editor/versions.py's, without importing the editor at start

router = APIRouter(prefix="/api/skill-editor", tags=["memory"])


class SkillRef(BaseModel):
    kind: str = KIND_LEARNED
    id: str = ""
    path: str = ""
    conversation_id: str | None = None


class SkillFields(SkillRef):
    name: str = ""
    description: str = ""
    trigger: str = ""
    body: str = ""


class SkillSaveBody(SkillFields):
    base_hash: str = ""
    confirm: bool = False


class SkillRestoreBody(SkillRef):
    version_id: str
    base_hash: str = ""
    confirm: bool = False


class SkillTestBody(SkillRef):
    query: str


def _fail(error: EditorError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=error.message)


def _actor(access: Access) -> str:
    return access.user_id or "owner"


def _owner_only(access: Access) -> None:
    if access.restricted:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))


def _project_root(services: ChatContext, access: Access, conversation_id: str | None) -> Path | None:
    if access.restricted or not conversation_id:
        return None
    folder = owned_conversation(services, conversation_id, access.user_id).get("code_folder")
    return Path(folder) if folder else None


def _entry(services: ChatContext, access: Access, ref: SkillRef) -> tuple[dict, Path | None]:
    """The SKILL.md entry of a file ref (owner only) and the project root it was looked up with."""
    from engine.memory.skill_editor import editor

    _owner_only(access)
    root = _project_root(services, access, ref.conversation_id)
    try:
        return editor.locate_file(services, root, ref.path), root
    except editor.EditorError as error:
        raise _fail(error) from error


def _ref(kind: str = KIND_LEARNED, id: str = "", path: str = "", conversation_id: str | None = None) -> SkillRef:
    return SkillRef(kind=kind, id=id, path=path, conversation_id=conversation_id)


def _kind(ref: SkillRef) -> str:
    if ref.kind not in (KIND_LEARNED, KIND_FILE):
        raise HTTPException(status_code=400, detail=msg("Unknown kind of skill: {kind}", kind=ref.kind))
    return ref.kind


@router.get("/folders", dependencies=[Depends(require_owner)], **typed(SkillFolders))
async def skill_folders(conversation_id: str | None = None, access: Access = Depends(get_access),
                        services: ChatContext = Depends(get_services)):
    if not agent_skills.enabled(services.settings):
        return {"enabled": False, "skills": []}
    from engine.memory.skill_editor import creator, editor

    rows = editor.file_entries(services, _project_root(services, access, conversation_id))
    return {"enabled": True, "skills": [{**row, "spec": creator.spec_status(row["path"])} for row in rows]}


@router.get("/skill", **typed(SkillDraft))
async def open_skill(ref: SkillRef = Depends(_ref), access: Access = Depends(get_access),
                     services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import editor

    try:
        if _kind(ref) == KIND_LEARNED:
            return editor.learned_draft(editor.own_learned(services, ref.id, access.user_id))
        return editor.file_draft(services, _entry(services, access, ref)[0])
    except editor.EditorError as error:
        raise _fail(error) from error


@router.post("/check", **typed(SkillCheck))
async def check_skill(body: SkillFields, access: Access = Depends(get_access),
                     services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import checks, editor, skill_file

    fields = checks.normalised(body.model_dump())
    try:
        if _kind(body) == KIND_LEARNED:
            skill = editor.own_learned(services, body.id, access.user_id)
            errors, warnings = editor.check_learned_fields(services, skill, fields)
            view = checks.view(checks.learned_view_dict(fields, skill["language"], skill["file_path"]))
        else:
            entry, root = _entry(services, access, body)
            text = skill_file.read(Path(entry["path"]))
            errors, warnings, _, parsed = editor.check_file_fields(services, entry, fields, text, root)
            forked = agent_skills.forked_enabled(services.settings)
            view = checks.view(agent_skills.skill_dict(parsed, 1.0, forked)) if parsed else \
                {"line": "", "block": "", "section": "", "tokens": 0}
    except editor.EditorError as error:
        raise _fail(error) from error
    except OSError as error:
        raise HTTPException(status_code=404, detail=msg("Skill not found")) from error
    return {"errors": errors, "warnings": warnings, **view}


@router.put("/skill", **typed(SkillDraft))
async def save_skill(body: SkillSaveBody, access: Access = Depends(get_access),
                    services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import editor

    fields = body.model_dump(include={"name", "description", "trigger", "body"})
    try:
        if _kind(body) == KIND_LEARNED:
            return await editor.save_learned(services, body.id, access.user_id, fields, actor=_actor(access),
                                             base_hash=body.base_hash)
        entry, root = _entry(services, access, body)
        return editor.save_file(services, entry, fields, base_hash=body.base_hash, confirm=body.confirm,
                                user_id=access.user_id, actor=_actor(access), project_root=root)
    except editor.EditorError as error:
        raise _fail(error) from error


@router.get("/versions", **typed(SkillVersionList))
async def skill_versions(ref: SkillRef = Depends(_ref), access: Access = Depends(get_access),
                         services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import editor
    from engine.memory.skill_editor.versions import SkillVersions, file_key, learned_key

    try:
        if _kind(ref) == KIND_LEARNED:
            key = learned_key(editor.own_learned(services, ref.id, access.user_id)["id"])
        else:
            key = file_key(str(Path(_entry(services, access, ref)[0]["path"]).resolve()))
    except editor.EditorError as error:
        raise _fail(error) from error
    return {"versions": SkillVersions(services.database).list(key)}


@router.post("/restore", **typed(SkillDraft))
async def restore_skill(body: SkillRestoreBody, access: Access = Depends(get_access),
                        services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import editor

    try:
        if _kind(body) == KIND_LEARNED:
            return await editor.restore_learned(services, body.id, access.user_id, body.version_id,
                                                actor=_actor(access))
        entry, _ = _entry(services, access, body)
        return editor.restore_file(services, entry, body.version_id, base_hash=body.base_hash, confirm=body.confirm,
                                   user_id=access.user_id, actor=_actor(access))
    except editor.EditorError as error:
        raise _fail(error) from error


@router.post("/test", **typed(SkillTest))
async def test_skill(body: SkillTestBody, access: Access = Depends(get_access),
                    services: ChatContext = Depends(get_services)):
    from engine.memory.skill_editor import editor, matching

    if not body.query.strip():
        raise HTTPException(status_code=400, detail=msg("Write a sample request to test"))
    try:
        if _kind(body) == KIND_LEARNED:
            target, invocable = editor.own_learned(services, body.id, access.user_id)["id"], True
            root = _project_root(services, access, body.conversation_id)     # the turn looks in its project too
        else:
            entry, root = _entry(services, access, body)
            target, invocable = entry["path"], editor.file_draft(services, entry)["model_invocable"]
    except editor.EditorError as error:
        raise _fail(error) from error
    return await matching.test_request(services, body.query, kind=body.kind, target=target, user_id=access.user_id,
                                       project_root=root, restricted=access.restricted, model_invocable=invocable)
