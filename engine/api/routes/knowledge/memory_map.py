"""
The map of the long-term memories (P33, engine/assistant/memory_map): people, places, events and concepts linked down
to their memories, and each memory down to its original records. Read only.

  GET /api/memory/map?types=user,project&kinds=person,place&q=giulia   the nodes, edges and memories (bounded)
  GET /api/memory/{memory_id}/records                                    its conversation, message, versions,
                                                                         corrections, links and nodes

Per user, like the memories: a user (a network user too) maps only their own memories; another user's memory answers
404. The map is built in a thread and cached by the signature of the memory set (index.py).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query

from engine.api.contracts import typed
from engine.api.contracts.memory_map import MemoryMap, MemoryRecords
from engine.api.dependencies import current_user_id, get_services
from engine.assistant.memory_map.index import index_for, memory_map
from engine.assistant.memory_map.records import memory_records
from engine.core.i18n import msg
from engine.core.service_views import MemoryKnowledge

router = APIRouter(prefix="/api/memory", tags=["memory"])


@router.get("/map", **typed(MemoryMap))
async def map_of_memories(types: str | None = Query(None), kinds: str | None = Query(None),
                          q: str | None = Query(None, max_length=200),
                          user_id: str | None = Depends(current_user_id),
                          services: MemoryKnowledge = Depends(get_services)):
    return await memory_map(services.long_term_memory.database, user_id, types, kinds, q)


@router.get("/{memory_id}/records", **typed(MemoryRecords))
async def records_of_memory(memory_id: str, user_id: str | None = Depends(current_user_id),
                            services: MemoryKnowledge = Depends(get_services)):
    long_term = services.long_term_memory

    def read():
        memory = long_term.get(memory_id)
        if memory is None or memory["user_id"] != user_id:
            return None
        return memory_records(long_term, memory_id, user_id, index_for(long_term.database, user_id))

    records = await asyncio.to_thread(read)
    if records is None:
        raise HTTPException(status_code=404, detail=msg("Memory not found"))
    return records
