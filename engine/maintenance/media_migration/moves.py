"""
--write (only with the owner's OK on the dry-run list): each planned entry, MOVED and never over another file.

    move        same device: os.rename once the destination is checked free (an existing one: refused, the next
                dry run plans a free name); another device: copy to a hidden partial file beside the destination,
                its sha256 checked against the plan, renamed in place, then the source moved to CarlEgid's Trash
    duplicate   the destination's content checked once more; then the source to the Trash
    listed      never touched
    a Trash     a source in a Trash (sources.in_trash) is never touched, whatever the plan says

A source whose content changed since the plan (its sha256) is skipped. Each done move is recorded in the moves file
(engine/storage/media_moves.py) so records that keep the old path still find the file.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from engine.maintenance.media_migration.evidence import sha256
from engine.maintenance.media_migration.plan import DUPLICATE, MOVE, Entry
from engine.maintenance.media_migration.sources import in_trash
from engine.storage import media_moves
from engine.storage.trash import TRASH_FOLDER, Trash

REASON = "media migration: the file now lives in its home's media folder"


def _same_device(source: Path, target_dir: Path) -> bool:
    try:
        return os.stat(source).st_dev == os.stat(target_dir).st_dev
    except OSError:
        return False


def _to_trash(trash: Trash, source: Path) -> bool:
    kept = trash.keep(source, reason=REASON, source="media_migration")
    return kept is not None and not os.path.lexists(source)


def move_one(item: Entry, trash: Trash, data_dir: Path | None = None) -> str:
    """'moved', 'duplicate', or why it was skipped."""
    source, target = Path(item.old), Path(item.new)
    if item.action not in (MOVE, DUPLICATE):
        return "listed"
    if in_trash(source, Path(data_dir) if data_dir is not None else source.parent):
        return "skipped: in a Trash (never moved or restored)"
    if not source.is_file() or source.is_symlink():
        return "skipped: the source is gone"
    if sha256(source) != item.sha256:
        return "skipped: the source changed since the plan"
    if item.action == DUPLICATE:
        if not target.is_file() or sha256(target) != item.sha256:
            return "skipped: the duplicate is no longer the same content"
        return "duplicate" if _to_trash(trash, source) else "skipped: the source did not go to the Trash"
    if os.path.lexists(target):
        return "skipped: the destination exists (never overwritten; plan again)"
    target.parent.mkdir(parents=True, exist_ok=True)
    if _same_device(source, target.parent):
        os.rename(source, target)
        return "moved"
    partial = target.with_name(f".{target.name}.partial")
    shutil.copy2(source, partial)
    if sha256(partial) != item.sha256:
        partial.unlink(missing_ok=True)
        return "skipped: the copy did not verify"
    if os.path.lexists(target):
        partial.unlink(missing_ok=True)
        return "skipped: the destination appeared meanwhile"
    os.rename(partial, target)
    if not _to_trash(trash, source):
        return "moved (the source could not go to the Trash: it is still there)"
    return "moved"


def write(entries: list[Entry], data_dir: Path) -> dict[str, list[str]]:
    trash = Trash(Path(data_dir) / TRASH_FOLDER)
    results: dict[str, list[str]] = {}
    done: list[tuple[str, str]] = []
    for item in entries:
        outcome = move_one(item, trash, data_dir)
        results.setdefault(outcome, []).append(item.old)
        if outcome.startswith("moved") or outcome == "duplicate":
            done.append((item.old, item.new))
    if done:
        media_moves.record(data_dir, done)
    return results


__all__ = ["move_one", "write"]
