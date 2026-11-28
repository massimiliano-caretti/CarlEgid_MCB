"""
T22: an encrypted backup restored into ANOTHER installation (engine/maintenance/backup_manager.py, backup_crypto.py).

Install A (temporary data folder) gets chats, memory files with non-ASCII names, a binary file, a WAL-mode SQLite
store and credentials; its encrypted archive is copied into install B (a second temporary data folder) and restored
there: every store equal byte for byte / row by row. A wrong passphrase and a missing one are clear errors that
change nothing in B (no safety backup, no file touched). Temporary folders only; no program needed.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from engine.maintenance.backup_crypto import BackupCryptoError

PASS_VARIABLE = "CARLEGID_TEST_REALFILE_BACKUP_PASS"
STORES = ("memory", "personas.json", "proposals.json", "secrets", "cooking", "mcp_servers.json")


def _second_install(folder: Path):
    """A second, independent installation (its own settings, data folder and database)."""
    from engine.app.container import build_services
    from engine.core import settings as settings_module
    from tests.conftest import database_template, write_isolated_config

    folder.mkdir(parents=True)
    settings = settings_module._build_settings(settings_module.load_raw_config(write_isolated_config(folder)))
    settings.ensure_directories()
    template = database_template()
    if template is not None and not settings.paths.database_file.exists():
        shutil.copyfile(template, settings.paths.database_file)
    return build_services(settings)


def _encrypt(services) -> None:
    services.settings.backup.encrypt = True
    services.settings.backup.passphrase_env_var = PASS_VARIABLE


def _populate(services) -> None:
    data = Path(services.settings.paths.data_dir)
    for title in ("Prima chat", "Città e caffè ☕"):
        services.conversations.create_conversation(title=title)
    (data / "memory" / "sub").mkdir(parents=True, exist_ok=True)
    (data / "memory" / "perché.md").write_text("Il proprietario preferisce il tè.\n", encoding="utf-8")
    (data / "memory" / "sub" / "東京.md").write_text("note\r\nwith CRLF\r\n", encoding="utf-8", newline="")
    (data / "personas.json").write_text(json.dumps({"p": {"name": "Ada"}}, ensure_ascii=False), encoding="utf-8")
    (data / "proposals.json").write_text("[]", encoding="utf-8")
    (data / "cooking").mkdir(exist_ok=True)
    (data / "cooking" / "photo.bin").write_bytes(os.urandom(256 * 1024))
    (data / "secrets").mkdir(exist_ok=True)
    (data / "secrets" / "api.key").write_text("k3y-for-the-test", encoding="utf-8")
    (data / "mcp_servers.json").write_text(json.dumps({"git": {"env": {"TOKEN": "t0ken"}}}), encoding="utf-8")
    (data / "personality").mkdir(exist_ok=True)
    connection = sqlite3.connect(data / "personality" / "personality.sqlite3")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE beliefs (id INTEGER PRIMARY KEY, text TEXT, weight REAL, raw BLOB)")
    connection.executemany("INSERT INTO beliefs (text, weight, raw) VALUES (?, ?, ?)",
                           [(f"convinzione {i} ✓", i / 7, bytes([i % 256]) * 3) for i in range(300)])
    connection.commit()
    connection.close()


def _state(services) -> dict:
    data = Path(services.settings.paths.data_dir)
    files = {}
    for name in STORES:
        path = data / name
        for file in ([path] if path.is_file() else sorted(path.rglob("*")) if path.is_dir() else []):
            if file.is_file():
                files[file.relative_to(data).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    rows = []
    if (data / "personality" / "personality.sqlite3").exists():
        connection = sqlite3.connect(data / "personality" / "personality.sqlite3")
        try:
            rows = connection.execute("SELECT id, text, weight, raw FROM beliefs ORDER BY id").fetchall()
        finally:
            connection.close()
    chats = sorted(row["title"] for row in services.database.query("SELECT title FROM conversations"))
    return {"files": files, "beliefs": rows, "chats": chats}


def _data_digest(services) -> dict:
    """Every file of the data folder (backups included) -> its hash: what 'nothing changed' means."""
    data = Path(services.settings.paths.data_dir)
    return {p.relative_to(data).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(data.rglob("*")) if p.is_file() and not p.name.endswith(("-wal", "-shm"))}


@pytest.fixture()
def two_installs(services, tmp_path, monkeypatch):
    """(install A with an encrypted backup of its populated data, install B empty, the archive copied into B)."""
    monkeypatch.setenv(PASS_VARIABLE, "una frase lunga e segreta")
    _encrypt(services)
    _populate(services)
    created = services.backups.create_backup()
    assert created["encrypted"] and created["name"].endswith(".zip.enc") and not created["left_out"]
    other = _second_install(tmp_path / "install_b")
    _encrypt(other)
    shutil.copy2(services.backups.backup_dir / created["name"], other.backups.backup_dir / created["name"])
    try:
        yield services, other, created["name"]
    finally:
        other.database.close()


def test_encrypted_backup_restores_into_another_install_byte_for_byte(two_installs):
    source, target, name = two_installs
    expected = _state(source)
    assert len(expected["beliefs"]) == 300 and "secrets/api.key" in expected["files"]
    assert _state(target) != expected
    result = target.backups.restore_backup(name)
    assert _state(target) == expected
    assert {"memory", "secrets", "personality", "cooking"} <= set(result["stores"])
    assert result["safety_backup"] != name and (target.backups.backup_dir / result["safety_backup"]).exists()


def test_wrong_passphrase_is_a_clear_error_and_changes_nothing(two_installs, monkeypatch):
    _source, target, name = two_installs
    before = _data_digest(target)
    monkeypatch.setenv(PASS_VARIABLE, "not the phrase it was made with")
    with pytest.raises(BackupCryptoError, match="Wrong passphrase"):
        target.backups.restore_backup(name)
    assert _data_digest(target) == before                 # no safety backup, no store touched
    assert [b["name"] for b in target.backups.list_backups()] == [name]


def test_missing_passphrase_names_where_to_set_it(two_installs, monkeypatch):
    _source, target, name = two_installs
    before = _data_digest(target)
    monkeypatch.delenv(PASS_VARIABLE)
    with pytest.raises(BackupCryptoError, match=PASS_VARIABLE):
        target.backups.restore_backup(name)
    assert _data_digest(target) == before


def test_a_damaged_encrypted_archive_changes_nothing(two_installs):
    _source, target, name = two_installs
    archive = target.backups.backup_dir / name
    data = bytearray(archive.read_bytes())
    data[len(data) // 2] ^= 0xFF                          # one flipped byte in the middle of a chunk
    archive.write_bytes(bytes(data))
    before = _data_digest(target)
    with pytest.raises(BackupCryptoError, match="damaged"):
        target.backups.restore_backup(name)
    assert _data_digest(target) == before
