"""
The stale references a user chose to ignore (SG-8, the memory panel's Ignore): per user, memory id -> the hash of the
text that was ignored. A memory whose text changes is checked again; nothing here ever deletes a memory.

File: data/memory/reference_checks_ignored.json (inside the memory store, so it is backed up with the memories),
{"version": 1, "users": {"<user id or ''>": {"<memory id>": "<text hash>"}}}; read again only when it changed.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from engine.core.atomic_write import atomic_write

logger = logging.getLogger(__name__)

FILE_NAME = "reference_checks_ignored.json"
MAX_PER_USER = 2000                   # the oldest ignores go first past this


class IgnoredChecks:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._stamp: tuple[int, int] | None = None
        self._users: dict[str, dict[str, str]] = {}

    def _load(self) -> None:
        try:
            info = self.path.stat()
        except OSError:
            self._stamp, self._users = None, {}
            return
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp == self._stamp:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            users = data.get("users") if isinstance(data, dict) else None
            self._users = {str(user): {str(k): str(v) for k, v in entries.items()}
                           for user, entries in (users or {}).items() if isinstance(entries, dict)}
        except (OSError, ValueError, AttributeError) as exc:
            logger.warning("Ignored memory checks unreadable (%s): none ignored", exc)
            self._users = {}
        self._stamp = stamp

    def has(self, user_id: str | None, memory_id: str, digest: str) -> bool:
        with self._lock:
            self._load()
            return self._users.get(user_id or "", {}).get(memory_id) == digest

    def ignore(self, user_id: str | None, memory_id: str, digest: str) -> None:
        with self._lock:
            self._load()
            entries = self._users.setdefault(user_id or "", {})
            entries.pop(memory_id, None)
            entries[memory_id] = digest                   # newest last
            while len(entries) > MAX_PER_USER:
                entries.pop(next(iter(entries)))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, json.dumps({"version": 1, "users": self._users}, ensure_ascii=False, indent=1))
            self._stamp = None


_stores: dict[Path, IgnoredChecks] = {}


def ignored_checks(memory_dir: Path) -> IgnoredChecks:
    """The store of a memory folder (one per process)."""
    path = Path(memory_dir) / FILE_NAME
    store = _stores.get(path)
    if store is None:
        store = _stores[path] = IgnoredChecks(path)
    return store


__all__ = ["FILE_NAME", "IgnoredChecks", "ignored_checks"]
