"""
What CarlEgid's own writes and the deletion snapshots (deletion_net.py) of the runs in progress must know of each other.

A snapshot keeps every file of the project under a second name (a hard link) for as long as the run lasts: tests in the
background, a server, a long build. An edit made meanwhile (engine/core/atomic_write.py) must
  - not take that name for a hard link of the user and refuse: replacing the file leaves the old content in the
    snapshot, which is what the snapshot is for (own_names);
  - not be undone at the end of the run as "a file the command emptied" or "deleted" when the edit, an undo or a move
    to the trash did it (emptied_by_edit, removed_by_edit).
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

from engine.core.atomic_write import OWN_NAMES, REMOVED, WROTE


@dataclass(slots=True)
class _Held:
    roots: list[str]
    store: str
    emptied: set[str] = field(default_factory=set)
    removed: set[str] = field(default_factory=set)

    def copy_of(self, path: str) -> str | None:
        """Where this snapshot keeps the file, whether it is there or not (<store>/<root number>/<relative path>)."""
        for index, root in enumerate(self.roots):
            if path == root:
                return os.path.join(self.store, str(index), os.path.basename(path))
            if path.startswith(root + os.sep):
                return os.path.join(self.store, str(index), path[len(root) + 1:])
        return None


_lock = threading.Lock()
_held: dict[str, _Held] = {}                                # snapshot id -> its trees and folder


def hold(snapshot_id: str, roots: list[Path], store: Path) -> None:
    """Before the first name is made."""
    with _lock:
        _held[snapshot_id] = _Held([str(root) for root in roots], str(store))


def release(snapshot_id: str) -> None:
    """After the last name is gone."""
    with _lock:
        _held.pop(snapshot_id, None)


def own_names(path: str, info: os.stat_result) -> int:
    """How many names of the file at `path` (a real path) are the snapshots'."""
    with _lock:
        held = list(_held.values())
    count = 0
    for snapshot in held:
        copy = snapshot.copy_of(path)
        if copy is None:
            continue
        try:
            kept = os.lstat(copy)
        except OSError:
            continue
        count += (kept.st_dev, kept.st_ino) == (info.st_dev, info.st_ino)
    return count


def note_written(path: str, empty: bool) -> None:
    with _lock:
        for snapshot in _held.values():
            snapshot.removed.discard(path)
            if empty and snapshot.copy_of(path) is not None:
                snapshot.emptied.add(path)
            else:
                snapshot.emptied.discard(path)


def note_removed(path: str) -> None:
    with _lock:
        for snapshot in _held.values():
            if snapshot.copy_of(path) is not None:
                snapshot.removed.add(path)


def emptied_by_edit(snapshot_id: str, path: str) -> bool:
    """True when an edit of CarlEgid, not the run, left the file empty."""
    with _lock:
        snapshot = _held.get(snapshot_id)
        return snapshot is not None and path in snapshot.emptied


def removed_by_edit(snapshot_id: str, path: str) -> bool:
    """True when CarlEgid removed the file on purpose, alone or with a folder above it."""
    with _lock:
        snapshot = _held.get(snapshot_id)
        if snapshot is None or not snapshot.removed:
            return False
        return path in snapshot.removed or any(str(up) in snapshot.removed for up in Path(path).parents)


OWN_NAMES.append(own_names)
WROTE.append(note_written)
REMOVED.append(note_removed)


__all__ = ["emptied_by_edit", "hold", "own_names", "release", "removed_by_edit"]
