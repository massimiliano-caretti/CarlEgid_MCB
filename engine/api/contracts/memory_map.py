"""Response contracts of the memory map (P33, engine/api/routes/knowledge/memory_map.py): the nodes and edges of the
user's memories, and the original records of one memory."""

from __future__ import annotations

from engine.api.contracts import Contract


class MapNode(Contract):
    """A person, place, event or concept of the memories (engine/assistant/memory_map/index.py view)."""

    id: str                      # "<kind>:<key>"
    kind: str                    # person | place | event | concept
    label: str                   # as written most often; an event's ISO date; a role ("sister")
    role: str                    # the relation a person was named with ("" when none)
    word: str                    # an event's word ("trip", "birthday"; "" when none)
    count: int                   # the memories it has (of the filters chosen)
    memory_ids: list[str]        # the newest of them (at most limits.memories_per_node)
    match: bool                  # its name matches the search


class MapEdge(Contract):
    source: str
    target: str
    weight: int                  # memories the two nodes share


class MapMemory(Contract):
    id: str
    name: str
    type: str
    description: str             # cut to 120 characters
    updated_at: str
    source_conversation_id: str | None


class MapTotals(Contract):
    memories: int                # the memories of the filters chosen
    nodes: int                   # before the cap
    edges: int                   # before the cap
    unlinked: int                # memories in no node shown


class MapLimits(Contract):
    nodes: int
    edges: int
    memories_per_node: int
    memories: int


class MemoryMap(Contract):
    signature: str               # of the memory set the map was built from (same signature, same map)
    nodes: list[MapNode]
    edges: list[MapEdge]
    memories: list[MapMemory]
    totals: MapTotals
    truncated: bool              # some nodes or edges are not shown (the caps)
    memories_truncated: bool     # more memories than limits.memories: the oldest are left out
    build_ms: float
    limits: MapLimits


class RecordConversation(Contract):
    id: str
    title: str | None
    created_at: str | None
    exists: bool                 # false: deleted (or not the user's)


class RecordMessage(Contract):
    id: str
    role: str
    created_at: str
    excerpt: str
    cut: bool


class RecordVersion(Contract):
    version: int
    action: str
    actor: str
    detail: str | None
    created_at: str


class RecordCorrection(Contract):
    kind: str                    # correction | proposal | rating | learned | name | name_corrected
    at: str | None
    version: int | None
    detail: str | None


class RecordMemory(Contract):
    id: str
    name: str
    type: str
    description: str


class RecordNode(Contract):
    id: str
    kind: str
    label: str
    role: str
    word: str


class MemoryRecords(Contract):
    memory: dict
    conversation: RecordConversation | None
    message: RecordMessage | None
    versions: list[RecordVersion]
    corrections: list[RecordCorrection]
    same_conversation: list[RecordMemory]
    links: list[RecordMemory]
    nodes: list[RecordNode]
