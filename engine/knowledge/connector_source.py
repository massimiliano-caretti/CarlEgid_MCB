"""
A document connector as a document source (PC-4.5): OneDrive, SharePoint, Google Drive or Confluence mirrored into a
folder of the data directory (data/knowledge_connectors/<source id>/) and indexed like any other folder.

This module is the mirror; the providers that talk to the services are in engine/integrations/connectors/
(doc_sync.py and doc_sync_providers.py: the knowledge layer never imports the integrations). Each refresh of the
source runs sync_mirror() first:

  - the provider lists the items under the chosen root: the whole listing (complete: an item not listed any more is
    gone) or the changes since the cursor kept from the last sync (a delta: the changed items and the removed ids);
  - an item whose version (cTag / eTag, Drive version, Confluence version number) is the one mirrored is skipped;
    a new or changed one is streamed into a temporary file of the mirror and moved into place when complete;
  - limits (knowledge.connector_*): a file over max_file_bytes is not copied (counted, named in the notice), the
    bytes of one sync stop at max_sync_bytes (the rest at the next sync), at most max_items items are mirrored;
  - the local copies of the items that disappeared are deleted, and so is any file of the mirror that the state
    does not name (the leftovers of a crash);
  - the state (the delta cursor, item id -> file name and version) is a small dot-file of the mirror, which the
    indexer skips; the cursor moves only when the whole change set was applied, so nothing is ever lost to a limit.

Nothing is written outside the mirror folder: the local names are flat (the data directory is excluded from folder
scans, so a sub-folder would never be indexed), made of the item's name cleaned of every separator plus a short
hash of its id, and every write and removal checks that the file sits directly in the mirror.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from engine.core.atomic_write import atomic_write

STATE_FILE = ".carlegid_sync.json"
TEMP_PREFIX = ".part-"
MB = 1024 * 1024
# The services a connector source can mirror: their names in the API and the interface (the label is the brand)
SERVICES = {"onedrive": "OneDrive", "sharepoint": "SharePoint", "gdrive": "Google Drive", "confluence": "Confluence"}
MAX_NOTED = 20                   # names of skipped items kept for the notice / logs


class ItemFailed(Exception):
    """One item could not be downloaded (gone since the listing, no access to it): the sync goes on."""


class TooLarge(Exception):
    """The download went over the limit given to its sink."""


@dataclass(frozen=True)
class RemoteItem:
    id: str                      # the service's stable id of the item
    name: str                    # its name with the extension of the local copy ("Plan.docx", "Kick-off.html")
    version: str                 # changes when the content changes
    size: int | None = None      # bytes when the listing says it (an export or a page: unknown before the download)
    hint: str = ""               # what the provider needs to download it (the export type of a Google Doc)


@dataclass
class Listing:
    items: list[RemoteItem]
    removed: set[str] = field(default_factory=set)    # ids gone since the cursor (a delta listing)
    complete: bool = True        # the whole root was listed: an id not in it is gone
    cursor: str = ""             # the delta cursor for the next sync ("" = none)


class Provider(Protocol):
    label: str

    async def listing(self, cursor: str) -> Listing: ...

    async def download(self, item: RemoteItem, write: Callable[[bytes], None]) -> None: ...


@dataclass(frozen=True)
class SyncLimits:
    max_file_bytes: int = 15 * MB
    max_sync_bytes: int = 500 * MB
    max_items: int = 5000

    @classmethod
    def from_options(cls, options: Any) -> "SyncLimits":
        """The knowledge settings' limits (connector_max_file_mb, connector_max_sync_mb, connector_max_items)."""
        def number(name: str, default: float) -> float:
            try:
                return max(0.0, float(getattr(options, name, default)))
            except (TypeError, ValueError):
                return default
        return cls(max_file_bytes=max(1, int(number("connector_max_file_mb", 15) * MB)),
                   max_sync_bytes=max(1, int(number("connector_max_sync_mb", 500) * MB)),
                   max_items=max(1, int(number("connector_max_items", 5000))))


def local_name(item: RemoteItem) -> str:
    """The flat, file-name-safe name of an item's copy: "<cleaned name>--<hash of its id><extension>"."""
    stem, suffix = os.path.splitext(item.name)
    clean = re.sub(r"[^\w .,()+-]+", "_", stem).strip(" ._-")[:80] or "document"
    suffix = re.sub(r"[^A-Za-z0-9.]", "", suffix)[:12].lower()
    return f"{clean}--{hashlib.sha1(item.id.encode('utf-8')).hexdigest()[:10]}{suffix}"


def _inside(root: Path, name: str) -> Path:
    """root / name, refused unless it sits directly in the mirror (never a separator, never a hidden name)."""
    if not name or name.startswith(".") or "/" in name or "\\" in name or name in ("..", "."):
        raise ValueError(f"not a mirror file name: {name!r}")
    path = root / name
    if path.parent != root:
        raise ValueError(f"outside the mirror: {name!r}")
    return path


class FileSink:
    """A temporary file of the mirror receiving a download, with its size limit; moved into place by commit()."""

    def __init__(self, root: Path, limit: int):
        self.limit = limit
        self.size = 0
        descriptor, temporary = tempfile.mkstemp(prefix=TEMP_PREFIX, dir=root)
        self.temporary = Path(temporary)
        self._handle = os.fdopen(descriptor, "wb")

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.limit:
            raise TooLarge(f"over {self.limit} bytes")
        self._handle.write(chunk)

    def commit(self, path: Path) -> None:
        self._handle.close()
        os.replace(self.temporary, path)

    def discard(self) -> None:
        self._handle.close()
        self.temporary.unlink(missing_ok=True)


def read_state(root: Path) -> dict[str, Any]:
    try:
        state = json.loads((root / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    items = state.get("items") if isinstance(state, dict) else None
    return {"cursor": str(state.get("cursor") or "") if isinstance(state, dict) else "",
            "items": {str(k): v for k, v in items.items() if isinstance(v, dict)} if isinstance(items, dict) else {}}


def _remove(root: Path, name: str) -> None:
    try:
        _inside(root, str(name)).unlink(missing_ok=True)
    except ValueError:
        pass                                    # a state entry that was never a mirror name: nothing to remove


async def sync_mirror(provider: Provider, target: Path, limits: SyncLimits,
                      progress: Callable[[int, int], Awaitable[None]] | None = None,
                      skip: Callable[[str], str] | None = None) -> dict[str, Any]:
    """
    Brings the mirror folder up to date with the provider's root (module docstring). Returns the counts: listed,
    added, updated, removed, unchanged, too_large, deferred, failed, sensitive, over_limit, bytes, and `skipped` (up
    to MAX_NOTED (name, reason) pairs). skip(name): why an item is never copied ("" = copy it), e.g. the name of a
    file that may hold secrets (the local names carry a hash, so the indexer's own check by name would miss it).
    The provider's own errors (the service refused the credential, unreachable) propagate: the caller keeps the
    index as it is and says why.
    """
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    state = read_state(root)
    known: dict[str, dict] = state["items"]
    listing = await provider.listing(state["cursor"])
    items = listing.items[:limits.max_items]
    stats: dict[str, Any] = {"listed": len(listing.items), "added": 0, "updated": 0, "removed": 0, "unchanged": 0,
                             "too_large": 0, "deferred": 0, "failed": 0, "sensitive": 0, "bytes": 0, "skipped": [],
                             "over_limit": len(listing.items) - len(items)}
    gone = (set(known) - {item.id for item in listing.items}) if listing.complete else (listing.removed & set(known))
    for item_id in gone:
        _remove(root, known.pop(item_id).get("file", ""))
        stats["removed"] += 1

    def note(item: RemoteItem, reason: str) -> None:
        if len(stats["skipped"]) < MAX_NOTED:
            stats["skipped"].append((item.name, reason))

    try:
        for number, item in enumerate(items, 1):
            if progress is not None and (number == 1 or number % 25 == 0):
                await progress(number, len(items))
            entry = known.get(item.id)
            reason = skip(item.name) if skip is not None else ""
            if reason:
                stats["sensitive"] += 1
                note(item, reason)
                if entry:
                    _remove(root, known.pop(item.id).get("file", ""))
                continue
            if entry and entry.get("version") == item.version and (root / str(entry.get("file", ""))).is_file():
                stats["unchanged"] += 1
                continue
            if item.size is not None and item.size > limits.max_file_bytes:
                stats["too_large"] += 1
                note(item, f"{item.size // MB} MB")
                if entry:                       # an old copy of a file now too large: no stale text in the index
                    _remove(root, known.pop(item.id).get("file", ""))
                continue
            left = limits.max_sync_bytes - stats["bytes"]
            if left <= 0 or (item.size is not None and item.size > left):
                stats["deferred"] += 1
                continue
            name = local_name(item)
            path = _inside(root, name)
            sink = FileSink(root, min(limits.max_file_bytes, left))
            try:
                await provider.download(item, sink.write)
                sink.commit(path)
            except TooLarge:
                sink.discard()
                if sink.limit >= limits.max_file_bytes:
                    stats["too_large"] += 1
                    note(item, f"over {limits.max_file_bytes // MB} MB")
                    if entry:
                        _remove(root, known.pop(item.id).get("file", ""))
                else:
                    stats["deferred"] += 1
                continue
            except ItemFailed as exc:
                sink.discard()
                stats["failed"] += 1
                note(item, str(exc)[:120])
                continue
            except BaseException:
                sink.discard()
                raise
            if entry and entry.get("file") != name:
                _remove(root, entry.get("file", ""))           # renamed on the service
            known[item.id] = {"file": name, "version": item.version, "size": sink.size}
            stats["bytes"] += sink.size
            stats["updated" if entry else "added"] += 1
    finally:
        finished = not (stats["deferred"] or stats["failed"] or stats["over_limit"])
        cursor = listing.cursor if finished else state["cursor"]
        atomic_write(root / STATE_FILE, json.dumps({"cursor": cursor, "items": known}, ensure_ascii=False))
        wanted = {str(entry.get("file")) for entry in known.values()} | {STATE_FILE}
        for path in root.iterdir():
            if path.name not in wanted and (path.is_file() or path.is_symlink()):
                path.unlink(missing_ok=True)                  # a leftover of a crash, a file the state lost
    return stats
