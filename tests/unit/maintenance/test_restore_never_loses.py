"""
The owner's findings of 2026-12-19 on the restore of a backup (engine/maintenance/backup_manager.py):

  CRIT-1 (P0)  a file above the store's backup size limit is in neither the archive nor the safety backup made before
               the restore, so the restore could delete it or overwrite it with no copy left anywhere. Every such file
               is protected: never deleted, and never overwritten without its current version kept aside.
  CRIT-2 (P0)  a copy error half way left the database at one version and the files at another. The restore is staged
               and verified first, then switched with a persistent journal: an error rolls every step back, and a crash
               is rolled back at the next start.
"""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path

import pytest

BIG = b"current results, never backed up " * 300          # 9900 bytes: over the 4 KB limit of the tests


def _limit(services) -> Path:
    services.settings.interface.notebook_backup_max_mb = 0.004        # about 4 KB per file (codicebook store)
    folder = Path(services.settings.paths.data_dir) / "codicebook"
    (folder / "a1").mkdir(parents=True, exist_ok=True)
    return folder


def _copies_of(data: Path, content: bytes) -> list[Path]:
    return [path for path in data.rglob("*") if path.is_file() and path.read_bytes() == content]


# --------------------------------------------------------------------------- #
# CRIT-1
# --------------------------------------------------------------------------- #

def test_a_file_grown_over_the_limit_is_never_overwritten_without_a_copy(services):
    """Small when backed up (archived), over the limit now (left out of the safety backup): the archive's old
    version comes back and the current one is kept aside, never lost."""
    data = Path(services.settings.paths.data_dir)
    folder = _limit(services)
    (folder / "a1" / "model.bin").write_bytes(b"small old version")
    created = services.backups.create_backup()
    (folder / "a1" / "model.bin").write_bytes(BIG)
    result = services.backups.restore_backup(created["name"])
    assert (folder / "a1" / "model.bin").read_bytes() == b"small old version"
    copies = _copies_of(data, BIG)
    assert copies, "the current version of a file over the limit was overwritten with no copy left"
    assert [item["path"] for item in result["kept_aside"]] == ["a1/model.bin"]
    assert Path(result["kept_aside"][0]["kept_at"]).read_bytes() == BIG


def test_a_file_over_the_limit_created_after_the_backup_is_never_deleted(services):
    folder = _limit(services)
    (folder / "a1" / "results.csv").write_text("day,count\n0,100\n", encoding="utf-8")
    created = services.backups.create_backup()
    (folder / "a1" / "new_model.bin").write_bytes(BIG)                # not in the archive, not in the safety backup
    (folder / "a1" / "notes.txt").write_text("small and new", encoding="utf-8")     # in the safety backup
    result = services.backups.restore_backup(created["name"])
    assert (folder / "a1" / "new_model.bin").read_bytes() == BIG    # protected: no recoverable copy elsewhere
    assert not (folder / "a1" / "notes.txt").exists()               # replaced as before: the safety backup has it
    assert "a1/new_model.bin" in [item["path"] for item in result["protected"]]


# --------------------------------------------------------------------------- #
# CRIT-2
# --------------------------------------------------------------------------- #

def _state(services) -> dict:
    data = Path(services.settings.paths.data_dir)
    memory = data / "memory"
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted(memory.glob("*.md"))
             if p.name in ("a.md", "b.md", "c.md", "d.md")} if memory.is_dir() else {}
    chats = sorted(row["title"] for row in services.database.query("SELECT title FROM conversations"))
    return {"files": files, "chats": chats}


def _backup_then_change(services) -> tuple[str, dict]:
    data = Path(services.settings.paths.data_dir)
    (data / "memory").mkdir(exist_ok=True)
    services.conversations.create_conversation(title="Chat in the backup")
    for name in ("a.md", "b.md", "c.md"):
        (data / "memory" / name).write_text(f"{name} as backed up", encoding="utf-8")
    created = services.backups.create_backup()
    services.conversations.create_conversation(title="Chat written after the backup")
    for name in ("a.md", "b.md", "c.md"):
        (data / "memory" / name).write_text(f"{name} written after the backup", encoding="utf-8")
    (data / "memory" / "d.md").write_text("only now", encoding="utf-8")
    return created["name"], _state(services)


def _failing_placement(monkeypatch, services, exception: BaseException) -> None:
    """The disk fills up while b.md is put in place (the second file of the store), once."""
    target = Path(services.settings.paths.data_dir) / "memory" / "b.md"
    real, failed = os.replace, []

    def replace(source, destination, *args, **kwargs):
        if Path(destination) == target and not failed:
            failed.append(source)
            raise exception
        return real(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)


def test_a_copy_error_half_way_leaves_everything_as_it_was(services, monkeypatch):
    name, before = _backup_then_change(services)
    _failing_placement(monkeypatch, services, OSError(errno.ENOSPC, "No space left on device"))
    with pytest.raises(OSError):
        services.backups.restore_backup(name)
    monkeypatch.undo()
    assert _state(services) == before                               # the database AND the files: the current state
    backups = Path(services.settings.paths.data_dir) / "backups"
    assert not (backups / "restore_journal.json").exists()
    assert not (backups / ".restore_work").exists()                 # the work folder goes too


def test_a_crash_half_way_is_rolled_back_at_the_next_start(services, monkeypatch):
    from engine.maintenance import restore_journal
    from engine.maintenance.backup_manager import BackupManager

    name, before = _backup_then_change(services)

    class Crash(BaseException):
        """The process dies here: nothing after this line of the restore runs."""

    _failing_placement(monkeypatch, services, Crash())
    monkeypatch.setattr(restore_journal, "rollback", lambda *args, **kwargs: None)    # a dead process undoes nothing
    with pytest.raises(Crash):
        services.backups.restore_backup(name)
    monkeypatch.undo()
    journal = Path(services.settings.paths.data_dir) / "backups" / "restore_journal.json"
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "switching"
    assert _state(services) != before                               # half restored, as the crash left it
    BackupManager(services.settings, services.database)             # the next start
    assert _state(services) == before
    assert not journal.exists()


def test_a_complete_restore_still_replaces_everything(services):
    name, _ = _backup_then_change(services)
    result = services.backups.restore_backup(name)
    assert _state(services) == {"files": {n: f"{n} as backed up" for n in ("a.md", "b.md", "c.md")},
                                "chats": ["Chat in the backup"]}
    backups = Path(services.settings.paths.data_dir) / "backups"
    assert not (backups / "restore_journal.json").exists() and result["safety_backup"]
    assert not (backups / ".restore_work").exists()                 # the work folder goes too


def test_a_restore_refuses_to_start_over_an_unfinished_one_it_cannot_undo(services):
    name, before = _backup_then_change(services)
    journal = Path(services.settings.paths.data_dir) / "backups" / "restore_journal.json"
    journal.write_text("{not json", encoding="utf-8")               # damaged: nobody can tell what to undo
    with pytest.raises(RuntimeError):
        services.backups.restore_backup(name)
    assert _state(services) == before and journal.exists()


def test_a_restore_without_room_for_its_safety_copies_changes_nothing(services, monkeypatch):
    import shutil
    from collections import namedtuple

    from engine.maintenance.backup_manager import BackupArchiveError

    name, before = _backup_then_change(services)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(10 ** 9, 10 ** 9 - 1024, 1024))
    with pytest.raises(BackupArchiveError, match="free disk space"):
        services.backups.restore_backup(name)
    assert _state(services) == before
    assert not (Path(services.settings.paths.data_dir) / "backups" / ".restore_work").exists()
