"""Answers of the cache cleanup's routes (engine/api/routes/system/cache_cleanup.py, UNS-25): the fields the page reads."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class CacheItem(Contract):
    """One thing the page can free (or only show): engine/maintenance/cache_cleanup/catalog.py."""

    id: str
    group: str                         # caches | logs | results | rebuild | outside | protected
    title: str
    what: str
    note: str
    mode: str                          # whole | children | training | info
    chosen: bool                       # ticked when the page opens
    path: str
    exists: bool
    protected: str                     # why it is never freed ("" = it can be)
    last: dict[str, Any] | None        # its last measurement in this engine's life (bytes, files, ms, measured_at)


class CacheCatalog(Contract):
    items: list[CacheItem]
    busy: str                          # why nothing can be freed now ("" = it can)
    trash_days: int


class CachePlanItem(Contract):
    id: str
    paths: list[str]
    bytes: int | None = None
    kept: int | None = None            # entries written in the last minutes (in use): left


class CachePlan(Contract):
    token: str
    expires_in_s: int
    items: list[CachePlanItem]
    moves: int
    refused: list[dict[str, str]]


class CacheFreed(Contract):
    moved: list[dict[str, Any]]
    failed: list[dict[str, str]]
    bytes: int
    stopped: str
    left: int
