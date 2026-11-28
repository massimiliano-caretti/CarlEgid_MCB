"""
The history of the long-term memories (P32, engine/memory/long_term_memory/history.py): every version of a memory with
who / what changed it, two versions compared, an older version restored (the user's explicit action, itself recorded).

  GET  /api/memory/deleted                                  the user's deleted memories (their last version)
  GET  /api/memory/{memory_id}/history                      every kept version, newest first
  GET  /api/memory/{memory_id}/compare?older=N&newer=M      the fields that differ, the texts word by word
  POST /api/memory/{memory_id}/restore  {version}           that version back (a deleted memory comes back)

Per user, like the memories: a user (a network user too) sees and restores only the history of their own memories;
another user's memory answers 404.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.memory_history import MemoryComparison, MemoryVersion, MemoryVersions
from engine.api.contracts.records import Memory
from engine.api.dependencies import current_user_id, get_services
from engine.core.i18n import msg
from engine.core.service_views import MemoryKnowledge
from engine.memory.long_term_memory import review_overdue
from engine.memory.long_term_memory.history import ACTOR_USER

router = APIRouter(prefix="/api/memory", tags=["memory"])


class RestoreBody(BaseModel):
    version: int


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=msg("Memory not found"))


def _versions(services: MemoryKnowledge, memory_id: str, user_id: str | None) -> tuple[bool, list[dict]]:
    """(the memory exists, its versions) of the user's own memory; 404 for another user's or an unknown one."""
    memory = services.long_term_memory.get(memory_id)
    if memory is not None and memory["user_id"] != user_id:
        raise _not_found()
    versions = services.long_term_memory.history.versions(memory_id, user_id)
    if memory is None and not versions:
        raise _not_found()
    return memory is not None, versions


@router.get("/deleted", **typed(list[MemoryVersion]))
async def deleted_memories(user_id: str | None = Depends(current_user_id),
                           services: MemoryKnowledge = Depends(get_services)):
    return services.long_term_memory.history.deleted(user_id)


@router.get("/{memory_id}/history", **typed(MemoryVersions))
async def memory_history(memory_id: str, user_id: str | None = Depends(current_user_id),
                         services: MemoryKnowledge = Depends(get_services)):
    exists, versions = _versions(services, memory_id, user_id)
    return {"memory_id": memory_id, "exists": exists, "versions": versions}


@router.get("/{memory_id}/compare", **typed(MemoryComparison))
async def compare_versions(memory_id: str, older: int = Query(...), newer: int = Query(...),
                           user_id: str | None = Depends(current_user_id),
                           services: MemoryKnowledge = Depends(get_services)):
    _versions(services, memory_id, user_id)
    comparison = services.long_term_memory.history.compare(memory_id, older, newer, user_id)
    if comparison is None:
        raise HTTPException(status_code=404, detail=msg("Version not found"))
    return comparison


@router.post("/{memory_id}/restore", **typed(Memory))
async def restore_version(memory_id: str, body: RestoreBody, user_id: str | None = Depends(current_user_id),
                          services: MemoryKnowledge = Depends(get_services)):
    _versions(services, memory_id, user_id)
    memory = await services.long_term_memory.restore(memory_id, body.version, user_id, actor=ACTOR_USER)
    if memory is None:
        raise HTTPException(status_code=404, detail=msg("Version not found"))
    memory["review_overdue"] = review_overdue(memory)
    return memory
