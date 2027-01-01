"""
Recoverable trash for the deletes the user approved (settings: safety.trash_days).

Where CarlEgid performs an approved delete itself (an approved delete completed on the host, a file tool, an approved
delete of a sandboxed command recovered from the deletion snapshot, deletion_net.py) the file or folder is MOVED here
instead of being removed for good:

    data/trash/<YYYY-MM-DD>/<entry id>/entry.json                   what, where from, when, why
    data/trash/<YYYY-MM-DD>/<entry id>/payload/<original absolute path without the leading "/">

A move inside one file system is a rename (no data copied). An entry on another file system is copied first, within
safety.deletion_snapshot_max_bytes; a larger one cannot be kept and the caller is told (keep() returns None).

restore(entry_id) puts the entry back at its original path (when something else now has that name, next to it with a
"(restored ...)" suffix: nothing is ever overwritten). purge_expired() removes the day folders older than trash_days
(called at start-up and once a day by the maintenance loop); empty() removes everything: both are the user's own
actions or the retention the user configured, never a side effect of a chat.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from engine.core.atomic_write import note_removed, note_written
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

ENTRY_FILE = "entry.json"
PAYLOAD = "payload"
TRASH_FOLDER = "trash"                      # under the data folder; the user-files guard protects it
DEFAULT_DAYS = 30
DEFAULT_COPY_BYTES = 256 * 1024 * 1024


@dataclass
class TrashEntry:
    id: str
    original: str
    kind: str                       # file | folder | link
    size: int
    count: int
    trashed_at: str
    day: str
    reason: str = ""
    conversation_id: str = ""
    source: str = ""                # tool / command that deleted it
    restored_to: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _measure(path: Path) -> tuple[int, int]:
    if path.is_symlink() or not path.is_dir():
        try:
            return 1, path.lstat().st_size
        except OSError:
            return 1, 0
    count, size = 1, 0
    for folder, dirs, files in os.walk(path):
        for name in dirs + files:
            count += 1
            try:
                size += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return count, size


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()

# Called as hook(services, path) before a Trash made by for_services keeps a path (e.g. the ComfyUI CarlEgid started is
# stopped first when a model folder goes: engine/integrations/comfyui/self_heal.py, registered by the container)
_KEEP_HOOKS: list[Callable[[SettingsView, Path], None]] = []


def add_keep_hook(hook: Callable[[SettingsView, Path], None]) -> None:
    if hook not in _KEEP_HOOKS:
        _KEEP_HOOKS.append(hook)


def _before_keep(services: SettingsView | None, path: Path) -> None:
    for hook in list(_KEEP_HOOKS) if services is not None else ():
        try:
            hook(services, path)
        except Exception as exc:                              # a hook never stops a delete the user approved
            logger.warning("Trash hook %s failed for %s: %s", getattr(hook, "__name__", hook), path, exc)


def _lock_of(root: Path) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(Path(root).resolve()), threading.Lock())


class Trash:
    def __init__(self, root: Path, days: int = DEFAULT_DAYS, copy_bytes: int = DEFAULT_COPY_BYTES):
        self.root = Path(root)
        self.days = int(days)
        self.copy_bytes = int(copy_bytes)
        self._lock = _lock_of(self.root)          # one per trash folder: for_services builds a new Trash per call
        self._services: SettingsView | None = None    # set by for_services: the keep hooks get it

    @classmethod
    def for_services(cls, services: SettingsView) -> "Trash":
        from engine.core.settings import SafetySettings

        safety = getattr(getattr(services, "settings", None), "safety", None) or SafetySettings()
        trash = cls(Path(services.settings.paths.data_dir) / TRASH_FOLDER,
                    int(getattr(safety, "trash_days", DEFAULT_DAYS)),
                    int(getattr(safety, "deletion_snapshot_max_bytes", DEFAULT_COPY_BYTES)))
        trash._services = services
        return trash

    # ------------------------------------------------------------------ #

    def _new_slot(self, original: Path) -> tuple[Path, Path, str, str]:
        day = date.today().isoformat()
        entry_id = new_id()
        folder = self.root / day / entry_id
        relative = Path(*Path(os.path.abspath(original)).parts[1:]) if Path(original).is_absolute() else Path(original)
        payload = folder / PAYLOAD / relative
        payload.parent.mkdir(parents=True, exist_ok=True)
        return folder, payload, entry_id, day

    def _write_entry(self, folder: Path, entry: TrashEntry) -> None:
        """Atomic: an entry.json cut by a crash would hide its payload from the list (and from restore) for good."""
        target = folder / ENTRY_FILE
        temporary = target.with_name(f".{ENTRY_FILE}.{entry.id}.tmp")
        temporary.write_text(json.dumps(entry.as_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, target)

    def keep(self, path: Path | str, *, reason: str = "", conversation_id: str = "", source: str = "",
             from_copy: Path | None = None) -> TrashEntry | None:
        """
        Moves `path` into the trash (or, with from_copy, moves that recovery copy there as the entry of `path`, which
        is already gone). None when the entry cannot be kept (too large to copy across file systems, or an error): the
        caller decides (the path is then left where it is).
        """
        original = Path(os.path.abspath(os.path.expanduser(str(path))))
        source_path = Path(from_copy) if from_copy is not None else original
        if not os.path.lexists(source_path):
            return None
        kind = "link" if source_path.is_symlink() else "folder" if source_path.is_dir() else "file"
        _before_keep(self._services, original)
        count, size = _measure(source_path)
        if from_copy is None:                                         # a run in progress must not bring it back
            note_removed(original)
            entry = None
            try:
                entry = self._move(original, source_path, kind, count, size, reason, conversation_id, source)
            finally:
                if entry is None:
                    note_written(original.parent.resolve() / original.name)
            return entry
        return self._move(original, source_path, kind, count, size, reason, conversation_id, source)

    def _move(self, original: Path, source_path: Path, kind: str, count: int, size: int, reason: str,
              conversation_id: str, source: str) -> TrashEntry | None:
        """The move of keep(); None when it could not be done."""
        with self._lock:
            folder, payload, entry_id, day = self._new_slot(original)
            entry = TrashEntry(entry_id, str(original), kind, size, count, utc_now_iso(), day, reason[:300],
                               conversation_id, source[:300])
            try:
                os.rename(source_path, payload)                       # same file system: no data copied
            except OSError:
                if size > self.copy_bytes:
                    shutil.rmtree(folder, ignore_errors=True)
                    logger.warning("Trash: %s is too large to copy across file systems (%d bytes)", original, size)
                    return None
                try:
                    if kind == "folder":
                        shutil.copytree(source_path, payload, symlinks=True)
                    else:
                        shutil.copy2(source_path, payload, follow_symlinks=False)
                except OSError as exc:                                # nothing removed yet: the source is intact
                    shutil.rmtree(folder, ignore_errors=True)
                    logger.warning("Trash: %s not kept: %s", original, exc)
                    return None
                try:
                    if kind == "folder":
                        shutil.rmtree(source_path)
                    else:
                        os.unlink(source_path)
                except OSError as exc:
                    # The removal stopped halfway (e.g. a read-only subfolder): part of the original is gone, so the
                    # complete copy is the only full one and is KEPT as a restorable entry; the caller is told the
                    # path was not removed (None)
                    entry.extra = {"partial_removal": str(exc)[:300]}
                    self._write_entry(folder, entry)
                    logger.warning("Trash: %s only partly removed (%s): its full copy stays in the trash as %s",
                                   original, exc, entry_id)
                    return None
            self._write_entry(folder, entry)
        logger.info("Trash: kept %s (%s, %d entries, %d bytes)", original, kind, count, size)
        return entry

    # ------------------------------------------------------------------ #

    def _folders(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        return [entry for day in sorted(self.root.iterdir()) if day.is_dir() for entry in sorted(day.iterdir())
                if (entry / ENTRY_FILE).is_file()]

    def _read(self, folder: Path) -> TrashEntry | None:
        try:
            data = json.loads((folder / ENTRY_FILE).read_text(encoding="utf-8"))
            known = {key: data[key] for key in TrashEntry.__dataclass_fields__ if key in data}
            return TrashEntry(**known)
        except (OSError, ValueError, TypeError) as exc:
            logger.debug("Trash entry %s unreadable: %s", folder, exc)
            return None

    def list(self, conversation_id: str | None = None) -> list[dict[str, Any]]:
        """Entries still in the trash, most recent first."""
        entries = []
        for folder in self._folders():
            entry = self._read(folder)
            if entry is None or entry.restored_to:
                continue
            if conversation_id and entry.conversation_id != conversation_id:
                continue
            entries.append(entry.as_dict())
        return sorted(entries, key=lambda item: item["trashed_at"], reverse=True)

    def _find(self, entry_id: str) -> Path | None:
        if not entry_id or "/" in entry_id or entry_id.startswith("."):
            return None
        for day in (self.root.iterdir() if self.root.is_dir() else []):
            candidate = day / entry_id
            if (candidate / ENTRY_FILE).is_file():
                return candidate
        return None

    def restore(self, entry_id: str) -> str:
        """Puts the entry back; returns the path it now has. Raises KeyError / OSError."""
        with self._lock:
            folder = self._find(entry_id)
            entry = self._read(folder) if folder is not None else None
            if folder is None or entry is None or entry.restored_to:
                raise KeyError(entry_id)
            original = Path(entry.original)
            relative = Path(*original.parts[1:]) if original.is_absolute() else original
            payload = folder / PAYLOAD / relative
            if not os.path.lexists(payload):
                raise KeyError(entry_id)
            target = original
            if os.path.lexists(target):
                stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
                target = original.with_name(f"{original.stem} (restored {stamp}){original.suffix}")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.rename(payload, target)
            except OSError:
                if payload.is_dir() and not payload.is_symlink():
                    shutil.copytree(payload, target, symlinks=True)
                else:
                    shutil.copy2(payload, target, follow_symlinks=False)
            entry.restored_to = str(target)
            self._write_entry(folder, entry)
            shutil.rmtree(folder / PAYLOAD, ignore_errors=True)
        logger.info("Trash: restored %s to %s", entry.original, target)
        return str(target)

    def purge_expired(self, days: int | None = None, now: float | None = None) -> int:
        """Removes the day folders older than the retention; returns how many entries were removed."""
        keep_days = self.days if days is None else int(days)
        if keep_days <= 0 or not self.root.is_dir():
            return 0
        today = date.fromtimestamp(now if now is not None else time.time())
        removed = 0
        with self._lock:                                  # never while a restore or a keep is halfway
            for day in sorted(self.root.iterdir()):
                try:
                    when = date.fromisoformat(day.name)
                except ValueError:
                    continue
                if today - when > timedelta(days=keep_days):
                    removed += sum(1 for item in day.iterdir() if item.is_dir())
                    shutil.rmtree(day, ignore_errors=True)
        if removed:
            logger.info("Trash: %d entries older than %d days removed", removed, keep_days)
        return removed

    def empty(self) -> int:
        """Removes every entry (the user's explicit "Empty the trash")."""
        count = len(self._folders())
        with self._lock:
            if self.root.is_dir():
                shutil.rmtree(self.root, ignore_errors=True)
        logger.info("Trash emptied by the user: %d entries", count)
        return count
