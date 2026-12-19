"""
The switch of a restore, all or nothing (CRIT-1 and CRIT-2, owner's findings 2026-12-19).

A restore used to write the database first and then copy the stores' files one by one: an error half way left the
database at the backup's version and the files at the current one, and a file over a store's size limit (in neither
the archive nor the safety backup) could be deleted or overwritten with no copy left. BackupManager now extracts and
checks the archive in a work folder beside the backups (data/backups/.restore_work, same disk as the data), plans
every step, verifies the plan, and hands it to this module:

  - the plan is written first to a JOURNAL (data/backups/restore_journal.json, synced to disk): every step with the
    target, the staged new version and the place where the current version is saved;
  - the switch moves each current file aside (work/old/...), never deletes it, then moves the staged one in place;
    SQLite files are written through the backup API (open connections stay valid), their current content saved first
    by the same API; the database comes last, its current content saved first as well;
  - an error rolls every step back from the saved versions, in reverse order, then removes the journal; a crash leaves
    the journal in phase "switching" and the next start (recover) rolls it back the same way;
  - only when every step is done is the journal marked "committed": then the saved versions go, EXCEPT those no
    recoverable copy holds (a file the safety backup left out as too large): those are kept aside in
    data/backups/kept_by_restore/<archive>/ and reported. A file over the limit that the archive does not hold is
    never even planned for removal (BackupManager reports it as protected).

Every step is idempotent and decided from what is on disk, so a rollback or a finish interrupted in turn is simply
run again at the next start.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from engine.core.platform.os_support import protect_secret_file
from engine.maintenance import backup_manifest as manifest_rules

logger = logging.getLogger(__name__)

JOURNAL_NAME = manifest_rules.RESTORE_JOURNAL_NAME
WORK_NAME = manifest_rules.RESTORE_WORK_NAME
KEPT_NAME = "kept_by_restore"
SWITCHING, COMMITTED = "switching", "committed"
FILE, SQLITE, DELETE, DATABASE = "file", "sqlite", "delete", "database"


class RestoreJournalError(RuntimeError):
    """An unfinished restore whose journal cannot be read or undone: nothing more is changed until it is looked at."""


# --------------------------------------------------------------------------- #
# The journal file
# --------------------------------------------------------------------------- #

def _sync_folder(folder: Path) -> None:
    try:
        descriptor = os.open(folder, os.O_RDONLY)
    except OSError:
        return                                           # not possible here (Windows): the rename is still atomic
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def write(path: Path, journal: dict) -> None:
    """The journal written atomically and synced to disk before anything it describes changes."""
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(journal, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    _sync_folder(path.parent)


def read(path: Path) -> dict | None:
    """The journal of an unfinished restore, None when there is none; RestoreJournalError when it is unreadable."""
    try:
        journal = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise RestoreJournalError(f"The journal of an unfinished restore ({path}) cannot be read: {exc}. Nothing "
                                  "was changed; look at data/backups/.restore_work before restoring again") from exc
    if not isinstance(journal, dict) or journal.get("phase") not in (SWITCHING, COMMITTED) \
            or not isinstance(journal.get("steps"), list):
        raise RestoreJournalError(f"The journal of an unfinished restore ({path}) is not valid: nothing was changed")
    return journal


# --------------------------------------------------------------------------- #
# Moves that survive another disk
# --------------------------------------------------------------------------- #

def _move(source: Path, target: Path) -> None:
    """os.replace, or (another file system) a copy through a temporary sibling, then the source removed."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        temporary = target.with_name(f".{target.name}.moving")
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
        source.unlink()


def _snapshot(source: Path, saved: Path) -> None:
    """A SQLite file's current content saved through the backup API, complete or not at all."""
    saved.parent.mkdir(parents=True, exist_ok=True)
    partial = saved.with_name(saved.name + ".partial")
    partial.unlink(missing_ok=True)
    manifest_rules.snapshot_sqlite(source, partial)
    os.replace(partial, saved)


def _unlink_sqlite(target: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(target) + suffix).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Switch, rollback, finish
# --------------------------------------------------------------------------- #

def _apply(step: dict, database) -> None:
    kind, target, staged, saved = step["kind"], Path(step["target"]), Path(step["staged"]), Path(step["saved"])
    if kind == DATABASE:
        saved.parent.mkdir(parents=True, exist_ok=True)
        partial = saved.with_name(saved.name + ".partial")
        partial.unlink(missing_ok=True)
        database.backup_to(partial)
        os.replace(partial, saved)
        with closing(sqlite3.connect(staged)) as connection:
            database.restore_from(connection)
        return
    if kind == SQLITE:
        if step["existed"] and target.exists():
            _snapshot(target, saved)
        manifest_rules.restore_sqlite(staged, target)
    else:
        if step["existed"] and (target.exists() or target.is_symlink()):
            _move(target, saved)
        if kind == FILE:
            _move(staged, target)
    if step.get("secret") and target.exists():
        protect_secret_file(target)


def switch(path: Path, journal: dict, database) -> None:
    """Writes the journal, then runs every step; any interruption rolls the steps back (and re-raises)."""
    write(path, journal)
    try:
        for step in journal["steps"]:
            _apply(step, database)
    except BaseException:
        logger.error("Restore of %s interrupted: every step is rolled back", journal.get("archive"))
        rollback(path, journal, database)
        raise
    journal["phase"] = COMMITTED
    write(path, journal)


def _undo(step: dict, database) -> None:
    kind, target, staged, saved = step["kind"], Path(step["target"]), Path(step["staged"]), Path(step["saved"])
    if kind == DATABASE:
        if saved.exists():
            with closing(sqlite3.connect(saved)) as connection:
                database.restore_from(connection)
        return
    if kind == SQLITE:
        if saved.exists():
            manifest_rules.restore_sqlite(saved, target)
        elif not step["existed"] and target.exists():
            _unlink_sqlite(target)                      # created by this restore from the archive
        return
    if saved.exists() or saved.is_symlink():
        _move(saved, target)                            # the current version back in place
    elif kind == FILE and not step["existed"] and not staged.exists() and target.exists():
        target.unlink()                                 # a file the archive added (moved out of the staging area)


def rollback(path: Path, journal: dict, database) -> None:
    """Every step undone, last first, from what is on disk; then the work folder and the journal go. A step that
    cannot be undone leaves both in place (RestoreJournalError): the next start tries again."""
    failed = []
    for step in reversed(journal["steps"]):
        try:
            _undo(step, database)
        except Exception as exc:                        # the others are still undone
            failed.append(f"{step.get('store')}/{step.get('relative')}: {exc}")
    if failed:
        raise RestoreJournalError("The interrupted restore could not be fully undone (" + "; ".join(failed[:5]) +
                                  "): its journal is kept and the next start tries again")
    shutil.rmtree(journal["work"], ignore_errors=True)
    path.unlink(missing_ok=True)
    _sync_folder(path.parent)


def finish(path: Path, journal: dict) -> list[dict[str, Any]]:
    """After the commit: the saved versions a recoverable copy holds (the safety backup) are removed, the others kept
    aside in data/backups/kept_by_restore/<archive>/<store>/<path> and returned; then the work folder and the journal."""
    kept: list[dict[str, Any]] = []
    stem = str(journal.get("archive") or "restore").split(".", 1)[0]
    for step in journal["steps"]:
        saved = Path(step["saved"])
        if step["kind"] == DATABASE or not (saved.exists() or saved.is_symlink()):
            continue
        if step.get("recoverable"):
            saved.unlink()
            continue
        place = path.parent / KEPT_NAME / stem / step["store"] / (step["relative"] or step["store"])
        if place.exists():
            place = place.with_name(f"{place.name}.{journal.get('safety', 'kept')}")
        _move(saved, place)
        kept.append({"store": step["store"], "path": step["relative"] or step["store"], "kept_at": str(place)})
        logger.warning("Restore of %s: the current version of %s/%s had no copy in the safety backup (over its size "
                       "limit): kept aside in %s", journal.get("archive"), step["store"], step["relative"], place)
    shutil.rmtree(journal["work"], ignore_errors=True)
    path.unlink(missing_ok=True)
    _sync_folder(path.parent)
    return kept


def recover(path: Path, database) -> str | None:
    """At start (and before a new restore): an unfinished restore is rolled back (phase switching) or finished
    (committed). Returns what was done, None when nothing was pending. A work folder without a journal is only an
    extraction (nothing in use was touched yet) and is removed."""
    journal = read(path)
    if journal is None:
        shutil.rmtree(path.parent / WORK_NAME, ignore_errors=True)
        return None
    if journal["phase"] == SWITCHING:
        rollback(path, journal, database)
        logger.warning("An interrupted restore of %s was rolled back: the data are as before it",
                       journal.get("archive"))
        return "rolled back"
    kept = finish(path, journal)
    logger.info("A restore of %s committed before a stop was finished (%d files kept aside)", journal.get("archive"),
                len(kept))
    return "finished"
