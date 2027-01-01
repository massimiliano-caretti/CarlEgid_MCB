"""Response contracts of the long-term memories' history (P32, engine/api/routes/knowledge/memory_history.py): the
versions of a memory with who / what changed it, the comparison of two versions, the deleted memories."""

from __future__ import annotations

from engine.api.contracts import Contract


class MemoryVersion(Contract):
    """One version of a memory (engine/memory/long_term_memory/history.py _version_dict)."""

    memory_id: str
    version: int
    action: str                  # created | updated | merged | edited | confirmed | kept | reverted | deleted | ...
    actor: str                   # user | remember_tool | photo_tool | extractor | correction | proposal | rating | ...
    detail: str | None
    name: str
    type: str
    description: str
    content: str
    why: str | None
    scope: str
    review_at: str | None
    confirmed: int
    created_at: str              # when this version was written


class MemoryVersions(Contract):
    memory_id: str
    exists: bool                 # false: the memory was deleted (its history still restores it)
    versions: list[MemoryVersion]          # newest first


class DiffRun(Contract):
    op: str                      # equal | delete | insert
    text: str


class MemoryComparison(Contract):
    memory_id: str
    older: MemoryVersion
    newer: MemoryVersion
    changed: list[str]           # the fields that differ
    description: list[DiffRun]
    content: list[DiffRun]
