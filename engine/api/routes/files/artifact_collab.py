"""
Sharing and collaboration of artifacts (docs/ARTIFACTS.md §7; members.py, collab.py): registered BEFORE the artifacts
router (engine/app/features.py), so /api/artifacts/folders is not read as an artifact id.

  GET    /api/artifacts/folders                       the caller's folders with their counts
  GET    /api/artifacts/{id}/members?find=            the accounts it is shared with + the known ones it could be +
                                                      those named exactly by find (owner only)
  PUT    /api/artifacts/{id}/members/{user_id}        {role: viewer | commenter | editor}: share with an account
  DELETE /api/artifacts/{id}/members/{user_id}        revoke (his key stops opening the page at once)
  PUT    /api/artifacts/{id}/link                     {shared_version?, embed?, embed_origins?}: the link's version
                                                      (null = always the latest) and embedding (off by default)
  PUT    /api/artifacts/{id}/folder                   {folder}: move it ("" = no folder)
  POST   /api/artifacts/{id}/copy                     {title?, key?}: "Save a copy" of an artifact the caller can view
                                                      (his own, shared with his account, or by the key of its link)

Every route answers 404 for an artifact the caller may not see, 403 for a member whose role does not allow the action.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.artifact_collab import ArtifactFolders, ArtifactMembers
from engine.api.contracts.artifacts import Artifact
from engine.api.dependencies import get_access, get_services
from engine.api.routes.files.artifacts import _run, _service, _viewer
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(tags=["artifacts"])


class ArtifactMemberBody(BaseModel):
    role: str = Field(..., max_length=20)


class ArtifactLinkBody(BaseModel):
    shared_version: int | None = None
    embed: bool | None = None
    embed_origins: list[str] | None = None


class ArtifactFolderBody(BaseModel):
    folder: str = Field("", max_length=200)


class ArtifactCopyBody(BaseModel):
    title: str = Field("", max_length=400)
    key: str | None = Field(None, max_length=300)      # the share link's token (an artifact opened by its link)


@router.get("/api/artifacts/folders", **typed(ArtifactFolders))
async def artifact_folders(access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    return {"folders": await _run(_service(services).folders, _viewer(access))}


@router.get("/api/artifacts/{artifact_id}/members", **typed(ArtifactMembers))
async def artifact_members(artifact_id: str, find: str = "", access: Access = Depends(get_access),
                           services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).members, artifact_id, _viewer(access), find[:100])


@router.put("/api/artifacts/{artifact_id}/members/{user_id}", **typed(ArtifactMembers))
async def set_artifact_member(artifact_id: str, user_id: str, body: ArtifactMemberBody, access: Access = Depends(get_access),
                              services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).set_member, artifact_id, _viewer(access), user_id, body.role)


@router.delete("/api/artifacts/{artifact_id}/members/{user_id}", **typed(ArtifactMembers))
async def remove_artifact_member(artifact_id: str, user_id: str, access: Access = Depends(get_access),
                                 services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).remove_member, artifact_id, _viewer(access), user_id)


@router.put("/api/artifacts/{artifact_id}/link", **typed(Artifact))
async def set_artifact_link(artifact_id: str, body: ArtifactLinkBody, access: Access = Depends(get_access),
                            services: ConversationStorage = Depends(get_services)):
    given: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    return await _run(_service(services).set_link, artifact_id, _viewer(access), **given)


@router.put("/api/artifacts/{artifact_id}/folder", **typed(Artifact))
async def set_artifact_folder(artifact_id: str, body: ArtifactFolderBody, access: Access = Depends(get_access),
                              services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).set_folder, artifact_id, _viewer(access), body.folder)


@router.post("/api/artifacts/{artifact_id}/copy", **typed(Artifact))
async def copy_artifact(artifact_id: str, body: ArtifactCopyBody, access: Access = Depends(get_access),
                        services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).copy, artifact_id, _viewer(access, body.key), body.title)
