"""
PC-4.3: shared knowledge bases with group permissions (engine/knowledge/index_collection_groups.py).

    GET  /api/knowledge/collections/{id}/groups    every group with its access for the collection, its members and
                                                   how many of them it reaches (the collection's owner or the
                                                   administrator)
    PUT  /api/knowledge/collections/{id}/groups    {owner_group, grants: [{group_id, access: read | write}]}: the
                                                   whole sharing replaced (the same two)
    GET  /api/knowledge/collections/{id}/folders   the owner's indexed folders a writer chooses from (its owner, or
                                                   an account whose group may write it)
    POST /api/knowledge/collections/{id}/reindex   its folders updated in the background (the same)
A collection the account may not manage answers 404, as one that does not exist (nothing is told about it).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.knowledge import CollectionFolder, CollectionGroups, CollectionReindex
from engine.api.dependencies import current_user_id, get_access, get_services
from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda, MemoryKnowledge
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/knowledge/collections", tags=["documents"])


class GroupGrant(BaseModel):
    group_id: str
    access: str                               # read | write ("" = none)


class CollectionGroupsBody(BaseModel):
    owner_group: str | None = None            # the owning group: its members may write ("" / None = none)
    grants: list[GroupGrant] = Field(default_factory=list)


def _managed(services: MemoryKnowledge, collection_id: str, access: Access) -> dict:
    """The collection when this account may change who it is shared with: its owner, or the administrator."""
    knowledge = services.knowledge
    row = knowledge.collection_row(collection_id) if knowledge is not None else None
    if row is None or not (row["user_id"] == access.user_id or access.owner):
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return row


@router.get("/{collection_id}/groups", **typed(CollectionGroups))
async def collection_groups(collection_id: str, services: MemoryKnowledge = Depends(get_services),
                            access: Access = Depends(get_access)):
    _managed(services, collection_id, access)
    return services.knowledge.collection_groups(collection_id)


@router.put("/{collection_id}/groups", **typed(CollectionGroups))
async def set_collection_groups(collection_id: str, body: CollectionGroupsBody,
                                services: MemoryKnowledge = Depends(get_services),
                                access: Access = Depends(get_access)):
    _managed(services, collection_id, access)
    grants = {grant.group_id: grant.access for grant in body.grants}
    try:
        return services.knowledge.set_collection_groups(collection_id, body.owner_group or None, grants)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.get("/{collection_id}/folders", **typed(list[CollectionFolder]))
async def collection_folders(collection_id: str, user_id: str | None = Depends(current_user_id),
                             services: MemoryKnowledge = Depends(get_services)):
    folders = services.knowledge.collection_folders(collection_id, user_id)
    if folders is None:
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return folders


@router.post("/{collection_id}/reindex", **typed(CollectionReindex))
async def reindex_collection(collection_id: str, user_id: str | None = Depends(current_user_id),
                             services: ChatAgenda = Depends(get_services)):
    from engine.api.routes.knowledge.knowledge import _start_indexing

    knowledge = services.knowledge
    if knowledge.writable_collection(collection_id, user_id) is None:
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    started = 0
    for source_id in sorted(knowledge.collection_source_ids(collection_id, user_id) or ()):
        source = knowledge.get_source(source_id)
        if source is not None:
            _start_indexing(services, source, user_id)
            started += 1
    return {"started": started}
