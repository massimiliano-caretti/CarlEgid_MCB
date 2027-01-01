"""
AR-4: the backup / restore contract (engine/maintenance/backup_manifest.py, backup_manager.py).

Every store the engine writes under data/ is classified; every SQLite file is snapshotted with the backup API;
credentials only in an encrypted archive; restore follows the archive's manifest; archives made before the manifest
still restore; a temporary install backed up, wiped and restored is equal row by row. Temporary folders only.
"""

from __future__ import annotations

import collections
import json
import re
import shutil
import sqlite3
import zipfile
from pathlib import Path

import pytest

from engine.core import accounts_folder
from engine.maintenance import backup_manifest as rules
from engine.maintenance.backup_manager import BackupArchiveError

ROOT = Path(__file__).resolve().parents[3]

# Names the scan finds that are not stores of the data folder (with the reason)
NOT_STORES = {
    "hosts.txt": "a file inside tls/",
    "layer": "a member name inside a layered image archive (data/layer<n>.png)",
    "fertilisation_marche.json": "package data next to engine/domains/everyday/agriculture/soil.py",
    "food_terms_it_en.json": "package data next to engine/domains/everyday/cooking/foodtable.py",
    "releases": "a URL path (github.com/.../releases)",
    "train-": "a Hugging Face file-name pattern (data/train-*.parquet)",
}

_NAME = r"[A-Za-z0-9_][A-Za-z0-9_.\-]*"
_DIR = r"data_dir\b(?:\([^()]*\))?\)*\s*"
_CODE = (re.compile(_DIR + r"/\s*[\"'](" + _NAME + r")[\"']"),
         re.compile(_DIR + r"\.joinpath\(\s*[\"'](" + _NAME + r")[\"']"),
         re.compile(r"[\"']data[\"']\s*\)?\s*/\s*[\"'](" + _NAME + r")[\"']"))
_CONST_USE = re.compile(_DIR + r"/\s*([A-Z][A-Z0-9_]*)\b")
_CONST_DEF = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*(?::\s*\w+\s*)?=\s*[\"'](" + _NAME + r")[\"']", re.M)
_DOC = re.compile(r"(?<![\w/.])(?:data|<data_dir>|<paths\.data_dir>)/(" + _NAME + r")")


def _engine_data_paths() -> dict[str, list[str]]:
    """Top-level names under the data folder the engine's sources write or document -> where."""
    found: dict[str, list[str]] = collections.defaultdict(list)
    for file in sorted((ROOT / "engine").rglob("*.py")):
        text = file.read_text(encoding="utf-8", errors="ignore")
        constants = dict(_CONST_DEF.findall(text))
        for number, line in enumerate(text.splitlines(), 1):
            names = [m.group(1) for pattern in _CODE for m in pattern.finditer(line)]
            names += [constants[m.group(1)] for m in _CONST_USE.finditer(line) if m.group(1) in constants]
            names += [m.group(1) for m in _DOC.finditer(line)]
            for name in names:
                found[name.rstrip(".")].append(f"{file.relative_to(ROOT)}:{number}")
    return found


def test_every_store_the_engine_writes_under_data_is_classified():
    found = _engine_data_paths()
    assert len(found) > 60                                             # the scan itself still works
    unclassified = {name: where[:3] for name, where in found.items()
                    if name not in rules.BY_NAME and name not in rules.RENAMED and name not in NOT_STORES}
    assert not unclassified, ("new stores under data/ not in engine/maintenance/backup_manifest.py "
                              f"(classify each: include / credentials / exclude, with its reason): {unclassified}")


def test_the_manifest_is_well_formed():
    names = [store.name for store in rules.STORES]
    assert len(names) == len(set(names))
    assert all(store.policy in (rules.INCLUDE, rules.CREDENTIALS, rules.EXCLUDE) and store.reason for store in rules.STORES)
    assert all(rules.BY_NAME[name].policy == rules.INCLUDE for name in rules.LEGACY_STORES)
    assert rules.BY_NAME["personality"].policy == rules.INCLUDE and rules.BY_NAME["backups"].policy == rules.EXCLUDE
    # a renamed store: its old name is no store of its own, its new one is archived (LEGACY_NAME -> accounts)
    assert rules.RENAMED == {accounts_folder.LEGACY_NAME: "accounts"}
    assert all(old not in rules.BY_NAME and rules.BY_NAME[new].policy == rules.INCLUDE
               for old, new in rules.RENAMED.items())
    for name in ("secrets", "mcp_servers.json", "mcp_oauth_tokens.json"):
        assert rules.BY_NAME[name].policy == rules.CREDENTIALS


# --------------------------------------------------------------------------- #
# A temporary install
# --------------------------------------------------------------------------- #

def _self_db(data: Path) -> sqlite3.Connection:
    """A personality-like SQLite store in WAL mode, left open with rows still in the WAL (never checkpointed)."""
    (data / "personality").mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(data / "personality" / "personality.sqlite3")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA wal_autocheckpoint=0")
    connection.execute("CREATE TABLE IF NOT EXISTS beliefs (id INTEGER PRIMARY KEY, text TEXT)")
    connection.executemany("INSERT INTO beliefs (text) VALUES (?)", [(f"belief {i}",) for i in range(50)])
    connection.commit()
    return connection


def _populate(services) -> sqlite3.Connection:
    data = Path(services.settings.paths.data_dir)
    services.conversations.create_conversation(title="The chat to keep")
    (data / "memory").mkdir(exist_ok=True)
    (data / "memory" / "fact.md").write_text("The owner likes tea", encoding="utf-8")
    (data / "personas.json").write_text(json.dumps({"p": {"name": "Ada"}}), encoding="utf-8")
    (data / "proposals.json").write_text(json.dumps([{"id": 1}]), encoding="utf-8")
    (data / "mcp_servers.json").write_text(json.dumps({"git": {"env": {"TOKEN": "t0ken"}}}), encoding="utf-8")
    (data / "secrets").mkdir(exist_ok=True)
    (data / "secrets" / "api.key").write_text("k3y", encoding="utf-8")
    (data / "cooking").mkdir(exist_ok=True)
    (data / "cooking" / "pantry.csv").write_text("rice,1\n", encoding="utf-8")
    (data / "cameras" / "archive").mkdir(parents=True, exist_ok=True)
    (data / "cameras" / "cameras.json").write_text("{}", encoding="utf-8")
    (data / "cameras" / "archive" / "clip.mp4").write_bytes(b"\0" * 64)
    (data / "cache").mkdir(exist_ok=True)
    (data / "cache" / "x.bin").write_bytes(b"cache")
    return _self_db(data)


def _state(services) -> dict:
    """Every store compared row by row / byte by byte."""
    data = Path(services.settings.paths.data_dir)
    files = {}
    for name in ("memory", "personas.json", "proposals.json", "mcp_servers.json", "secrets", "cooking", "cameras"):
        path = data / name
        for file in ([path] if path.is_file() else sorted(path.rglob("*")) if path.is_dir() else []):
            if file.is_file():
                files[file.relative_to(data).as_posix()] = file.read_bytes()
    connection = sqlite3.connect(data / "personality" / "personality.sqlite3")
    try:
        beliefs = connection.execute("SELECT id, text FROM beliefs ORDER BY id").fetchall()
    finally:
        connection.close()
    chats = [tuple(row.values()) if isinstance(row, dict) else tuple(row)
             for row in services.database.query("SELECT id, title FROM conversations ORDER BY id")]
    return {"files": files, "beliefs": beliefs, "chats": chats}


def _wipe(services) -> None:
    data = Path(services.settings.paths.data_dir)
    for row in services.database.query("SELECT id FROM conversations"):
        services.conversations.delete_conversation(row["id"])
    for name in ("memory", "personas.json", "proposals.json", "mcp_servers.json", "secrets", "cooking", "personality"):
        path = data / name
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    (data / "cameras" / "cameras.json").unlink()


def _encrypted(services, monkeypatch) -> None:
    services.settings.backup.encrypt = True
    services.settings.backup.passphrase_env_var = "CARLEGID_TEST_BACKUP_PASS"
    monkeypatch.setenv("CARLEGID_TEST_BACKUP_PASS", "round trip phrase")


def _members(services, name: str) -> tuple[set[str], dict]:
    archive = services.backups.backup_dir / name
    if name.endswith(".enc"):
        from engine.maintenance.backup_crypto import decrypt_file, passphrase_from
        plain = archive.with_name("plain.zip")
        decrypt_file(archive, plain, passphrase_from(services.settings))
        archive = plain
    with zipfile.ZipFile(archive) as opened:
        result = set(opened.namelist()), json.loads(opened.read(rules.MANIFEST_NAME))
    if name.endswith(".enc"):
        archive.unlink()
    return result


def test_round_trip_of_a_temporary_install_is_equal_row_by_row(services, monkeypatch):
    _encrypted(services, monkeypatch)
    self_db = _populate(services)
    try:
        before = _state(services)
        assert len(before["beliefs"]) == 50
        created = services.backups.create_backup()
        assert created["encrypted"] and created["left_out"] == []
        assert {"personality", "mcp_servers.json", "secrets", "cooking", "proposals.json"} <= set(created["stores"])
        members, manifest = _members(services, created["name"])
        assert manifest["version"] == rules.MANIFEST_VERSION
        assert "personality/personality.sqlite3" in members and "personality/personality.sqlite3-wal" not in members
        assert "personality/personality.sqlite3" in next(e for e in manifest["stores"] if e["name"] == "personality")["sqlite"]
        assert "cameras/cameras.json" in members and "cameras/archive/clip.mp4" not in members      # large media out
        assert not any(m.startswith("cache/") or m.startswith("backups/") for m in members)
    finally:
        self_db.close()

    _wipe(services)
    assert not services.database.query("SELECT id FROM conversations")
    result = services.backups.restore_backup(created["name"])
    assert _state(services) == before
    assert (Path(services.settings.paths.data_dir) / "cameras" / "archive" / "clip.mp4").exists()   # kept in place
    assert (Path(services.settings.paths.data_dir) / "cache" / "x.bin").read_bytes() == b"cache"   # never touched
    assert result["safety_backup"] != created["name"]
    assert {b["name"] for b in services.backups.list_backups()} >= {created["name"], result["safety_backup"]}


def test_a_plain_archive_leaves_credentials_out_and_says_so(services, caplog):
    _populate(services).close()
    data = Path(services.settings.paths.data_dir)
    created = services.backups.create_backup()
    assert not created["encrypted"] and {"secrets", "mcp_servers.json"} <= set(created["left_out"])
    members, manifest = _members(services, created["name"])
    assert not any(m.startswith("secrets/") or m == "mcp_servers.json" for m in members)
    assert {"secrets", "mcp_servers.json"} <= {e["name"] for e in manifest["left_out"]}
    assert all(e["reason"] for e in manifest["left_out"])
    assert b"t0ken" not in (services.backups.backup_dir / created["name"]).read_bytes()
    # The restore of a plain archive never touches the credentials in place
    (data / "secrets" / "api.key").write_text("newer key", encoding="utf-8")
    services.backups.restore_backup(created["name"])
    assert (data / "secrets" / "api.key").read_text(encoding="utf-8") == "newer key"


def test_credentials_are_only_added_when_the_safety_backup_cannot_hold_them(services, monkeypatch):
    """An encrypted archive restored while encryption is off: missing credentials come back, existing ones stay."""
    data = Path(services.settings.paths.data_dir)
    _encrypted(services, monkeypatch)
    _populate(services).close()
    created = services.backups.create_backup()
    services.settings.backup.encrypt = False
    (data / "secrets" / "api.key").write_text("newer key", encoding="utf-8")
    (data / "mcp_servers.json").unlink()
    result = services.backups.restore_backup(created["name"])
    assert "secrets" not in services.backups.create_backup()["stores"] and result["stores"]
    assert (data / "secrets" / "api.key").read_text(encoding="utf-8") == "newer key"
    assert json.loads((data / "mcp_servers.json").read_text(encoding="utf-8"))["git"]["env"]["TOKEN"] == "t0ken"


def test_an_archive_made_before_the_manifest_still_restores(services, tmp_path):
    data = Path(services.settings.paths.data_dir)
    services.conversations.create_conversation(title="Old chat")
    snapshot = tmp_path / "old.sqlite3"
    services.database.backup_to(snapshot)
    name = "carlegid_20200101_000000.zip"
    with zipfile.ZipFile(services.backups.backup_dir / name, "w") as archive:      # the version-1 layout
        archive.write(snapshot, "chat_history.sqlite3")
        archive.writestr("memory/old.md", "an old memory")
        archive.writestr("personas.json", '{"old": {}}')
        archive.writestr("settings.yaml", "paths: {}\n")
    for row in services.database.query("SELECT id FROM conversations"):
        services.conversations.delete_conversation(row["id"])
    (data / "memory").mkdir(exist_ok=True)
    (data / "memory" / "newer.md").write_text("newer", encoding="utf-8")
    result = services.backups.restore_backup(name)
    assert [r["title"] for r in services.database.query("SELECT title FROM conversations")] == ["Old chat"]
    assert (data / "memory" / "old.md").read_text(encoding="utf-8") == "an old memory"
    assert not (data / "memory" / "newer.md").exists()                  # replaced as before: it is in the safety backup
    assert json.loads((data / "personas.json").read_text(encoding="utf-8")) == {"old": {}}
    members, _ = _members(services, result["safety_backup"])
    assert "memory/newer.md" in members


def test_all_stores_off_archives_the_fixed_list_as_before(services):
    _populate(services).close()
    services.settings.backup.all_stores = False
    created = services.backups.create_backup()
    assert set(created["stores"]) <= set(rules.LEGACY_STORES) and created["left_out"] == []
    members, _ = _members(services, created["name"])
    assert not any(m.startswith(("personality/", "cooking/", "secrets/")) for m in members)


def test_an_unclassified_entry_is_left_out_and_reported(services):
    data = Path(services.settings.paths.data_dir)
    (data / "something_new.json").write_text("{}", encoding="utf-8")
    created = services.backups.create_backup()
    assert "something_new.json" in created["unclassified"]
    members, manifest = _members(services, created["name"])
    assert "something_new.json" not in members and "something_new.json" in manifest["unclassified"]


def test_a_damaged_sqlite_copy_changes_nothing(services, tmp_path):
    data = Path(services.settings.paths.data_dir)
    services.conversations.create_conversation(title="keep me")
    snapshot = tmp_path / "db.sqlite3"
    services.database.backup_to(snapshot)
    name = "carlegid_20200101_000000.zip"
    with zipfile.ZipFile(services.backups.backup_dir / name, "w") as archive:
        archive.write(snapshot, "chat_history.sqlite3")
        archive.writestr("personality/personality.sqlite3", rules.SQLITE_HEADER + b"\xff" * 4000)
        archive.writestr(rules.MANIFEST_NAME, json.dumps({"version": 2, "stores": [
            {"name": "chat_history.sqlite3"}, {"name": "personality"}]}))
    with pytest.raises(BackupArchiveError):
        services.backups.restore_backup(name)
    assert [r["title"] for r in services.database.query("SELECT title FROM conversations")] == ["keep me"]
    assert not (data / "personality" / "personality.sqlite3").exists()
    assert [b["name"] for b in services.backups.list_backups()] == [name]          # no safety backup was needed


def test_two_backups_in_the_same_second_never_share_a_name(services):
    first, second = services.backups.create_backup(), services.backups.create_backup()
    assert first["name"] != second["name"]


def test_the_proposals_are_saved_and_the_old_copies_are_left_out_on_purpose():
    from engine.maintenance.backup_manifest import BY_NAME, EXCLUDE, INCLUDE

    assert BY_NAME["proposals"].policy == INCLUDE
    assert BY_NAME["chat_history.before_rename.sqlite3"].policy == EXCLUDE


def test_two_backups_in_the_same_second_take_two_names(services, monkeypatch):
    """The start-up backup and one asked by hand in the same second (AR-13 wave 2 found it: a 500, FileNotFoundError
    on the partial file's rename): each reserves its own name, both archives are whole."""
    import threading
    from datetime import datetime as real_datetime

    from engine.maintenance import backup_manager

    class Frozen(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime(2026, 11, 12, 10, 0, 0)

    monkeypatch.setattr(backup_manager, "datetime", Frozen)
    results, errors = [], []

    def run():
        try:
            results.append(services.backups.create_backup())
        except Exception as exc:                      # noqa: BLE001 - the failure is the finding
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and len({item["name"] for item in results}) == 2
    folder = services.backups.backup_dir
    assert all((folder / item["name"]).is_file() for item in results)
    assert not list(folder.glob("*.partial"))


def test_codicebook_files_over_the_limit_are_listed_not_copied_and_never_removed_by_a_restore(services):
    """NB-13: data/codicebook/ (the notebooks' working folders and kernel settings) is backed up up to
    interface.notebook_backup_max_mb per file; a larger file is listed by name and size in the manifest."""
    assert services.settings.interface.notebook_backup_max_mb == 100              # the default
    services.settings.interface.notebook_backup_max_mb = 0.004                    # about 4 KB, for the test
    folder = Path(services.settings.paths.data_dir) / "codicebook"
    (folder / "a1" / "codicebook_outputs").mkdir(parents=True)
    (folder / "a1" / "results.csv").write_text("day,count\n0,100\n", encoding="utf-8")
    (folder / "a1" / "codicebook_outputs" / "r1.txt").write_text("y" * 1000, encoding="utf-8")
    (folder / "a1" / "model.bin").write_bytes(b"\0" * 9000)
    (folder / "a1.kernel.json").write_text('{"read_only_folder": ""}', encoding="utf-8")
    created = services.backups.create_backup()
    members, manifest = _members(services, created["name"])
    assert {"codicebook/a1/results.csv", "codicebook/a1/codicebook_outputs/r1.txt",
            "codicebook/a1.kernel.json"} <= members
    assert "codicebook/a1/model.bin" not in members
    entry = next(store for store in manifest["stores"] if store["name"] == "codicebook")
    assert entry["too_large"] == [{"path": "a1/model.bin", "bytes": 9000}] and entry["limit_bytes"] == 4194
    assert created["too_large"] == [{"store": "codicebook", "path": "a1/model.bin", "bytes": 9000}]

    (folder / "a1" / "results.csv").write_text("changed", encoding="utf-8")
    services.backups.restore_backup(created["name"])
    assert (folder / "a1" / "results.csv").read_text(encoding="utf-8").startswith("day,count")
    assert (folder / "a1" / "model.bin").stat().st_size == 9000                  # listed only: never removed
