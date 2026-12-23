"""
Automatic backup and restore of CarlEgid's data.

A backup is a zip archive in data/backups/ that follows the manifest of engine/maintenance/backup_manifest.py:
  - manifest.json          what the archive holds (format version, stores, what was left out and why)
  - chat_history.sqlite3   consistent copy of the database made "hot"
                           (SQLite backup API: safe even while the engine is writing)
  - one entry per store classified "include" (memory/, personality/, the JSON stores, the domain records...);
    every SQLite file inside them is snapshotted with the SQLite backup API as well, never copied as a file
  - the stores classified "credentials" only when the archive is encrypted (otherwise left out, and said so)
  - settings.yaml          configuration (archived, never restored)

The last MAX_BACKUPS archives are kept. A restore follows the archive's manifest: before anything changes a backup
of the current state is created (it is always possible to go back), then every archived store and the database are
put back ALL OR NOTHING (engine/maintenance/restore_journal.py: staged, verified, switched under a journal; an error
or a crash rolls back), and a current file no backup holds (over its store's size limit) is never lost. Archives
made before the manifest (no manifest.json) restore as they always did: the database, memory/ and the four JSON
files.

With settings.backup.encrypt the archive is written encrypted (carlegid_<date>.zip.enc, engine/maintenance/
backup_crypto.py) with a passphrase that lives outside data/ (environment variable or file); a restore of an
encrypted archive needs the same passphrase. Plain and encrypted archives can coexist (older backups).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from engine.core import accounts_folder
from engine.core.i18n import msg
from engine.core.settings import PROJECT_ROOT, Settings
from engine.maintenance import backup_manifest as manifest_rules
from engine.maintenance.backup_crypto import (ENCRYPTED_SUFFIX, BackupCryptoError, decrypt_file, encrypt_file,
                                              passphrase_from, passphrase_source)
from engine.maintenance.backup_manifest import (BY_NAME, CREDENTIALS, DATABASE_NAME, EXCLUDE, LEGACY_STORES,
                                                MANIFEST_NAME, MANIFEST_VERSION, RENAMED, RESTORE_JOURNAL_NAME,
                                                RESTORE_WORK_NAME, STORES, Store)
from engine.storage.database import Database

logger = logging.getLogger(__name__)

MAX_BACKUPS = 14
BACKUP_INTERVAL = timedelta(hours=24)
PARTIAL_SUFFIX = ".partial"                 # an archive being written (never listed, never restored)
BACKUP_NAME_PATTERN = re.compile(r"^carlegid_\d{8}_\d{6}\.zip(?:\.enc)?$")
CONFIG_FILES = ("settings.yaml", "settings.local.yaml")   # archived for reference, never restored
_RESTORING = threading.Lock()                 # one restore at a time (its journal and work folder are shared)


class BackupArchiveError(BackupCryptoError):
    """The archive cannot be restored (damaged, or without a usable database): nothing was changed."""


def _check_database(path: Path) -> None:
    """BackupArchiveError unless `path` is a SQLite database that passes the quick integrity check."""
    if not path.is_file():
        raise BackupArchiveError("The backup archive has no database (chat_history.sqlite3)")
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        try:
            (result,) = connection.execute("PRAGMA quick_check").fetchone()
            # the engine's own file: its chats (the single file of before) or its accounts (the persons' chats in
            # their own files since 2026-11-05, restored with their accounts/ folder)
            has_chats = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name IN ('conversations', 'users')").fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BackupArchiveError(f"The database of the backup is not readable: {exc}") from exc
    if result != "ok" or not has_chats:
        raise BackupArchiveError(f"The database of the backup is damaged: {result if result != 'ok' else 'no chats or accounts table'}")


def _archive_manifest(extracted: Path) -> dict:
    """The archive's manifest.json, or the implied one of an archive made before the manifest (version 1)."""
    file = extracted / MANIFEST_NAME
    if not file.is_file():
        return {"version": 1, "stores": [{"name": name} for name in LEGACY_STORES if (extracted / name).exists()]}
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupArchiveError(f"The manifest of the backup is not readable: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("stores"), list):
        raise BackupArchiveError("The manifest of the backup is not valid")
    return data


def _files(folder: Path, store: Store) -> dict[str, Path]:
    """Relative POSIX path -> file of a folder store (skipped sub-folders, symbolic links and SQLite sidecars out)."""
    found = {}
    for file in sorted(folder.rglob("*")):
        relative = file.relative_to(folder)
        if file.is_symlink() or not file.is_file() or relative.parts[0] in store.skip or manifest_rules.is_sidecar(file):
            continue
        if any(part in store.skip_any for part in relative.parts[:-1]) or file.suffix in store.skip_suffixes:
            continue
        found[relative.as_posix()] = file
    return found


def _too_large(manifest: dict, name: str) -> frozenset[str]:
    """The paths of a store the archive only listed (over its size limit): a restore leaves them as they are."""
    for entry in manifest.get("stores") or []:
        if isinstance(entry, dict) and entry.get("name") == name:
            return frozenset(str(item.get("path")) for item in entry.get("too_large") or [] if isinstance(item, dict))
    return frozenset()


class BackupManager:
    def __init__(self, settings: Settings, database: Database):
        self._settings = settings
        self._db = database
        self.backup_dir = settings.paths.data_dir / "backups"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._recover_at_start()

    def _recover_at_start(self) -> None:
        """A restore a crash left unfinished is rolled back (or finished, when it was committed) before the engine
        uses the data (CRIT-2). A journal that cannot be read or undone is left for the owner, logged, never guessed."""
        if not (self._journal.exists() or (self.backup_dir / RESTORE_WORK_NAME).exists()):
            return                                       # the usual start: two stats, nothing imported
        from engine.maintenance import restore_journal
        if not _RESTORING.acquire(blocking=False):
            return                                       # a restore of this process is running: its own work folder
        try:
            restore_journal.recover(self._journal, self._db)
        except Exception as exc:
            logger.error("Unfinished restore not settled at start: %s", exc)
        finally:
            _RESTORING.release()

    # ------------------------------------------------------------------ #
    # Listing
    # ------------------------------------------------------------------ #

    def _archives(self) -> list[Path]:
        """Every backup archive, plain or encrypted, newest first (by name: the date is in it)."""
        found = [p for p in self.backup_dir.iterdir() if BACKUP_NAME_PATTERN.match(p.name)]
        return sorted(found, key=lambda p: p.name, reverse=True)

    def list_backups(self) -> list[dict]:
        return [{"name": p.name, "size_bytes": p.stat().st_size, "encrypted": p.name.endswith(ENCRYPTED_SUFFIX),
                 "created_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")} for p in self._archives()]

    def encryption(self) -> dict:
        """What the Settings panel says about encryption: on/off, where the passphrase comes from, and a problem if any."""
        backup = getattr(self._settings, "backup", None)
        enabled = bool(getattr(backup, "encrypt", False))
        source = passphrase_source(self._settings)
        problem = ""
        if enabled:
            try:
                if not passphrase_from(self._settings):
                    problem = msg("Encryption is on but no passphrase is configured: set the environment variable "
                                  "{variable} or the passphrase file", variable=getattr(backup, "passphrase_env_var", ""))
            except BackupCryptoError as exc:
                problem = str(exc)
        return {"enabled": enabled, "passphrase_source": source, "passphrase_env_var": getattr(backup, "passphrase_env_var", ""),
                "passphrase_file": getattr(backup, "passphrase_file", ""), "problem": problem}

    def is_due(self) -> bool:
        backups = self.list_backups()
        if not backups:
            return True
        return datetime.now() - datetime.fromisoformat(backups[0]["created_at"]) > BACKUP_INTERVAL

    # ------------------------------------------------------------------ #
    # Stores
    # ------------------------------------------------------------------ #

    def _store_path(self, name: str) -> Path:
        paths = self._settings.paths
        if name == "memory":       # the legacy place (a moved legacy profile keeps its memories in its own folder)
            memory_dir = Path(getattr(paths, "memory_dir", None) or paths.data_dir / "memory")
            return memory_dir if memory_dir.parent == Path(paths.data_dir) else Path(paths.data_dir) / "memory"
        if name == accounts_folder.NAME:     # its old name while only that one is there (a filesystem with no links)
            return accounts_folder.root(paths.data_dir)
        return Path(paths.data_dir) / name

    def _archived_stores(self) -> list[Store]:
        """The stores this backup takes: the manifest's, or only the archives' fixed list before it (all_stores off)."""
        every = bool(getattr(getattr(self._settings, "backup", None), "all_stores", True))
        return [s for s in STORES if s.policy != EXCLUDE and (every or s.name in LEGACY_STORES)]

    # ------------------------------------------------------------------ #
    # Creation
    # ------------------------------------------------------------------ #

    def create_backup(self, keep: str | None = None, members: set[str] | None = None) -> dict:
        """
        Creates a new backup archive (blocking operation: call it in a thread).
        ``keep`` names an archive that the pruning must never delete (the one being restored); ``members``, when
        given, is filled with the names the archive holds (a restore checks its safety backup against them).
        """
        encrypt = bool(getattr(getattr(self._settings, "backup", None), "encrypt", False))
        passphrase = passphrase_from(self._settings) if encrypt else ""
        if encrypt and not passphrase:
            raise BackupCryptoError(msg("Encrypted backups need a passphrase: set the environment variable {variable} "
                                        "or the passphrase file (settings.backup)",
                                        variable=self._settings.backup.passphrase_env_var))
        stamp, target, partial = self._reserve_name(encrypt)
        try:
            manifest = self._write_archive(partial, stamp, encrypt, passphrase, members)
            os.replace(partial, target)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        self._prune(keep=keep)
        left_out = [entry["name"] for entry in manifest["left_out"]]
        if left_out:
            logger.info("Backup %s: credentials left out (only in encrypted archives, settings.backup.encrypt): %s",
                        target.name, ", ".join(left_out))
        if manifest["unclassified"]:
            logger.warning("Backup %s: entries of the data folder not in the backup manifest, left out: %s",
                           target.name, ", ".join(manifest["unclassified"]))
        logger.info("Backup created: %s", target.name)
        return {"name": target.name, "size_bytes": target.stat().st_size, "encrypted": encrypt,
                "stores": [entry["name"] for entry in manifest["stores"]], "left_out": left_out,
                "unclassified": manifest["unclassified"],
                "too_large": [{"store": entry["name"], **item} for entry in manifest["stores"]
                              for item in entry.get("too_large") or []]}

    def _reserve_name(self, encrypt: bool) -> tuple[str, Path, Path]:
        """(stamp, target, partial) of a free name, its partial file created EXCLUSIVELY: a second backup in the same
        second (the start-up one and one asked by hand, the safety backup of a restore) takes the next second, never
        the same partial file (two writers renamed it twice: FileNotFoundError, a 500). The archive is written under
        the partial name the listing ignores, then renamed: one cut by a crash or a full disk never counts as the
        newest backup (it would postpone the next one and push a good archive out of the rotation)."""
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        moment = datetime.now()
        while True:
            stamp = f"carlegid_{moment:%Y%m%d_%H%M%S}.zip"
            target = self.backup_dir / (stamp + ENCRYPTED_SUFFIX if encrypt else stamp)
            partial = target.with_name(target.name + PARTIAL_SUFFIX)
            taken = any((self.backup_dir / name).exists() for name in (stamp, stamp + ENCRYPTED_SUFFIX))
            if not taken:
                try:
                    os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
                    return stamp, target, partial
                except FileExistsError:
                    pass                       # another backup of this second holds it
            moment += timedelta(seconds=1)

    def _write_archive(self, target: Path, stamp: str, encrypt: bool, passphrase: str,
                       members: set[str] | None = None) -> dict:
        data_dir = Path(self._settings.paths.data_dir)
        manifest: dict = {"format": "carlegid-backup", "version": MANIFEST_VERSION,
                          "created_at": datetime.now().isoformat(timespec="seconds"), "encrypted": encrypt,
                          "stores": [], "left_out": [], "unclassified": [], "config": []}
        self._temporary = self._temporary_chats()      # their rows are removed from every SQLite copy (backup_scrub)
        self._left_out_chats = 0
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / stamp if encrypt else target
            with zipfile.ZipFile(plain, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for store in self._archived_stores():
                    path = self._store_path(store.name)
                    if store.name != DATABASE_NAME and not path.exists():
                        continue
                    if store.policy == CREDENTIALS and not encrypt:
                        manifest["left_out"].append({"name": store.name, "reason": store.reason})
                        continue
                    manifest["stores"].append(self._archive_store(archive, store, path, Path(tmp)))
                if data_dir.is_dir():
                    manifest["unclassified"] = sorted(
                        p.name for p in data_dir.iterdir()
                        if p.name not in BY_NAME and p.name not in RENAMED and not manifest_rules.is_sidecar(p)
                        and not p.name.startswith("."))
                for name in CONFIG_FILES:
                    if (PROJECT_ROOT / "config" / name).exists():
                        archive.write(PROJECT_ROOT / "config" / name, name)
                        manifest["config"].append(name)
                if self._left_out_chats:
                    manifest["temporary_chats_left_out"] = self._left_out_chats
                archive.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
                if members is not None:
                    members.update(archive.namelist())
            if encrypt:
                encrypt_file(plain, target, passphrase)          # the plain archive stays in the temporary folder
        return manifest

    def _temporary_chats(self) -> set[str]:
        try:
            return {str(row["id"]) for row in self._db.query("SELECT id FROM conversations WHERE temporary = 1")}
        except sqlite3.Error:
            return set()

    def _size_limit(self, store: Store) -> int | None:
        """The bytes above which a file of the store is only listed (its size_setting, in MB), None = no limit."""
        if not store.size_setting:
            return None
        section, name = store.size_setting.split(".", 1)
        value = getattr(getattr(self._settings, section, None), name, None)
        try:
            return max(0, int(float(value) * 1024 * 1024)) if value is not None else None
        except (TypeError, ValueError):
            return None

    def _archive_store(self, archive: zipfile.ZipFile, store: Store, path: Path, scratch: Path) -> dict:
        """Writes one store into the archive; SQLite files through the backup API. Returns its manifest entry (a file
        over the store's size limit listed in "too_large" with its size, not archived)."""
        from engine.maintenance import backup_scrub             # loaded by the first backup, not at start

        entry: dict = {"name": store.name, "policy": store.policy, "kind": "file", "sqlite": []}
        limit = self._size_limit(store)
        if limit is not None:
            entry.update(too_large=[], limit_bytes=limit)

        def add(file: Path, member: str) -> None:
            if manifest_rules.is_sqlite(file):
                snapshot = scratch / "snapshot.sqlite3"
                manifest_rules.snapshot_sqlite(file, snapshot)
                self._left_out_chats += backup_scrub.scrub(snapshot, self._temporary)
                archive.write(snapshot, member)
                snapshot.unlink()
                entry["sqlite"].append(member)
            else:
                archive.write(file, member)

        if store.name == DATABASE_NAME:
            snapshot = scratch / DATABASE_NAME
            self._db.backup_to(snapshot)
            self._left_out_chats += backup_scrub.scrub(snapshot, self._temporary)
            archive.write(snapshot, DATABASE_NAME)
            snapshot.unlink()
            entry.update(kind="sqlite", sqlite=[DATABASE_NAME])
        elif path.is_dir():
            entry["kind"] = "dir"
            for relative, file in _files(path, store).items():
                size = file.stat().st_size if limit is not None else 0
                if limit is not None and size > limit:
                    entry["too_large"].append({"path": relative, "bytes": size})
                    continue
                add(file, f"{store.name}/{relative}")
            if entry.get("too_large"):
                logger.info("Backup: %d file(s) of %s over %d MB listed in the manifest, not archived",
                            len(entry["too_large"]), store.name, limit // 1048576)
        else:
            add(path, store.name)
        return entry

    def _prune(self, keep: str | None = None) -> None:
        archives = [p for p in self._archives() if p.name != keep]
        limit = MAX_BACKUPS - 1 if keep and (self.backup_dir / keep).exists() else MAX_BACKUPS
        for old in archives[limit:]:
            old.unlink(missing_ok=True)

    # ------------------------------------------------------------------ #
    # Restore
    # ------------------------------------------------------------------ #

    def restore_backup(self, name: str) -> dict:
        """
        Restores the stores of a backup by its manifest, all or nothing (CRIT-1, CRIT-2). The archive is extracted and
        checked in a work folder beside the backups, a backup of the current state is created (it is always possible
        to go back), every step is planned and verified, then switched under a journal (engine/maintenance/
        restore_journal.py): an error rolls everything back, a crash is rolled back at the next start. A current file
        no recoverable copy holds (over its store's size limit) is never removed, and kept aside when the archive
        replaces it.
        """
        from engine.maintenance import restore_journal          # loaded only to restore (start-up budget)
        if not BACKUP_NAME_PATTERN.match(name):
            raise ValueError(msg("Invalid backup name"))
        source = self.backup_dir / name
        if not source.exists():
            raise FileNotFoundError(name)
        if not _RESTORING.acquire(blocking=False):
            raise restore_journal.RestoreJournalError("Another restore is running: try again when it has finished")
        try:
            restore_journal.recover(self._journal, self._db)        # an earlier one left unfinished: settled first
            return self._restore(name, source)
        finally:
            _RESTORING.release()

    def _restore(self, name: str, source: Path) -> dict:
        from engine.maintenance import restore_journal          # loaded only to restore (start-up budget)
        work = self.backup_dir / restore_journal.WORK_NAME
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(mode=0o700)
        try:
            # Extract BEFORE the safety backup: its pruning could otherwise delete the source (oldest archive).
            archive_path = source
            if name.endswith(ENCRYPTED_SUFFIX):
                archive_path = work / "backup.zip"
                passphrase = passphrase_from(self._settings)
                if not passphrase:
                    backup = getattr(self._settings, "backup", None)
                    raise BackupCryptoError(
                        f"{name} is encrypted: set the passphrase it was made with in the environment variable "
                        f"{getattr(backup, 'passphrase_env_var', '') or '(none named)'} or in the passphrase file "
                        "(settings.backup), then restore again")
                decrypt_file(source, archive_path, passphrase)
            extracted = work / "archive"
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    sizes = {info.filename: info.file_size for info in archive.infolist()}
                    archive.extractall(extracted)                  # every member's CRC checked while it is written
            except zipfile.BadZipFile as exc:
                raise BackupArchiveError(f"The backup archive is damaged: {exc}") from exc
            if archive_path != source:
                archive_path.unlink(missing_ok=True)
            # Checked before anything is replaced: a missing or damaged database would otherwise empty the chats
            _check_database(extracted / DATABASE_NAME)
            manifest = manifest_rules.renamed_stores(extracted, _archive_manifest(extracted))   # the old folder name
            stores, skipped = self._restorable(manifest, extracted)
            members: set[str] = set()
            safety = self.create_backup(keep=name, members=members)
            steps, protected = [], []
            for store in stores:
                if store.name != DATABASE_NAME:
                    # Replaced only when the safety backup holds the current state of the store (credentials: only
                    # an encrypted one; all_stores off: only the fixed list), otherwise only missing files are added
                    planned, kept = self._plan_store(store, extracted / store.name, store.name in safety["stores"],
                                                     _too_large(manifest, store.name), members, work / "old")
                    steps += planned
                    protected += kept
            steps.append({"kind": restore_journal.DATABASE, "target": "", "staged": str(extracted / DATABASE_NAME),
                          "saved": str(work / "old" / DATABASE_NAME), "existed": True, "recoverable": True,
                          "store": DATABASE_NAME, "relative": ""})
            self._verify(steps, extracted, sizes)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)                 # nothing in use was touched yet
            raise
        journal = {"version": 1, "archive": name, "safety": safety["name"], "phase": restore_journal.SWITCHING,
                   "work": str(work), "steps": steps}
        restore_journal.switch(self._journal, journal, self._db)
        try:
            from engine.core import persons, stand_in_chats   # storage.legacy_persons: a first session's archive
            if persons.legacy():
                stand_in_chats.restore_into_main(self._settings.paths.data_dir, self._settings.paths.person_id, extracted)
        finally:
            kept_aside = restore_journal.finish(self._journal, journal)
        if skipped:
            logger.warning("Backup %s: entries not restored (unknown or never restored by this version): %s",
                           name, ", ".join(skipped))
        if protected:
            logger.warning("Backup %s: %d current file(s) over their store's size limit, in no backup, left in place: "
                           "%s", name, len(protected), ", ".join(f"{p['store']}/{p['path']}" for p in protected[:10]))
        logger.info("Backup %s restored (previous state saved in %s)", name, safety["name"])
        return {"restored": name, "safety_backup": safety["name"], "stores": [s.name for s in stores], "skipped": skipped,
                "protected": protected, "kept_aside": kept_aside}

    @property
    def _journal(self) -> Path:
        return self.backup_dir / RESTORE_JOURNAL_NAME

    def _verify(self, steps: list[dict], extracted: Path, sizes: dict[str, int]) -> None:
        """Every staged file there with its archived size, and room on the disk for the SQLite snapshots the switch
        takes of the current files (moves need none): BackupArchiveError otherwise, nothing changed."""
        from engine.maintenance import restore_journal          # loaded only to restore (start-up budget)
        needed = 0
        for step in steps:
            if step["kind"] in (restore_journal.FILE, restore_journal.SQLITE, restore_journal.DATABASE):
                staged = Path(step["staged"])
                member = staged.relative_to(extracted).as_posix()
                if not staged.is_file() or (member in sizes and staged.stat().st_size != sizes[member]):
                    raise BackupArchiveError(f"The extracted copy of {member} is incomplete: nothing was changed")
            if step["kind"] == restore_journal.SQLITE and step["existed"] and Path(step["target"]).exists():
                needed += Path(step["target"]).stat().st_size
        database_file = Path(getattr(self._db, "_file", "") or "")
        needed += database_file.stat().st_size if database_file.is_file() else 0
        free = shutil.disk_usage(self.backup_dir).free
        if needed and free < needed * 1.1 + 16 * 1024 * 1024:
            raise BackupArchiveError(f"Not enough free disk space for a safe restore ({free // 1048576} MB free, about "
                                     f"{needed // 1048576} MB needed): nothing was changed")

    def _restorable(self, manifest: dict, extracted: Path) -> tuple[list[Store], list[str]]:
        """The archive's stores this version restores, each SQLite file in them checked first; the others by name."""
        stores, skipped = [], []
        for entry in manifest["stores"]:
            name = str((entry or {}).get("name") or "") if isinstance(entry, dict) else ""
            store = BY_NAME.get(name)
            if store is None or store.policy == EXCLUDE or not (extracted / name).exists():
                skipped += [name] if name else []
                continue
            stores.append(store)
            files = [extracted / name] if (extracted / name).is_file() else (extracted / name).rglob("*")
            for file in files:
                if store.name != DATABASE_NAME and file.is_file() and manifest_rules.is_sqlite(file):
                    problem = manifest_rules.check_sqlite(file)
                    if problem:
                        raise BackupArchiveError(f"The backup copy of {file.relative_to(extracted)} is damaged: {problem}")
        return stores, skipped

    def _plan_store(self, store: Store, source: Path, replace: bool, kept: frozenset[str], members: set[str],
                    saved_root: Path) -> tuple[list[dict], list[dict]]:
        """
        The steps that put one store back, and the current files left in place as protected. replace = what the
        archive holds wins and the files it does not hold are removed (they are in the safety backup just made);
        otherwise only missing files are added (nothing existing is touched). Skipped sub-folders, SQLite files and
        the files the archive only listed as too large (`kept`) are never removed; neither is a file the safety
        backup does not hold (`members`: over the store's size limit): it is reported as protected (CRIT-1), and when
        the archive replaces it its current version is kept aside by the switch (not "recoverable").
        """
        from engine.maintenance import restore_journal

        target = self._store_path(store.name)
        if target.exists() and source.is_file() != target.is_file():
            logger.warning("Backup restore: %s is a %s in the archive but not here: left as it is", store.name,
                           "file" if source.is_file() else "folder")
            return [], []
        if source.is_file():
            archived, target_files = {"": source}, {"": target} if target.is_file() else {}
        else:
            archived = _files(source, store)
            target_files = _files(target, store) if target.is_dir() else {}
        steps, protected = [], []

        def step(kind: str, relative: str, staged: Path | None) -> dict:
            destination = target / relative if relative else target
            member = f"{store.name}/{relative}" if relative else store.name
            return {"kind": kind, "target": str(destination), "staged": str(staged or ""),
                    "saved": str(saved_root / store.name / relative if relative else saved_root / store.name),
                    "existed": destination.exists() or destination.is_symlink(), "recoverable": member in members,
                    "store": store.name, "relative": relative, "secret": store.policy == CREDENTIALS}

        for relative, file in archived.items():
            destination = target / relative if relative else target
            if not replace and destination.exists():
                continue
            kind = restore_journal.SQLITE if manifest_rules.is_sqlite(file) else restore_journal.FILE
            steps.append(step(kind, relative, file))
        if replace:
            for relative, file in target_files.items():
                if relative in archived or relative in kept or manifest_rules.is_sqlite(file):
                    continue
                planned = step(restore_journal.DELETE, relative, None)
                if planned["recoverable"]:
                    steps.append(planned)
                else:
                    protected.append({"store": store.name, "path": relative})
        return steps, protected
