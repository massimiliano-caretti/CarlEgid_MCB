"""
SR26-10: private files, on temporary folders only (never the real data/ or config/).

  fresh install   ensure_directories makes a NEW data folder 0700 and keeps an existing one's mode; a new database is
                  0600 and SQLite gives its -wal and -shm files the same mode
  upgrade         the modes of before (data/ 0775, the database 0644, settings.local.yaml 0664) are listed with the
                  fix's preview; the fix applies exactly the preview (a token from another state is refused), never
                  recursively (the entries inside data/ keep their modes), never through a symbolic link, never a
                  local settings file outside the configuration folder; the rollback command puts the mode back
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.maintenance import private_files

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX modes")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_a_fresh_install_makes_the_data_folder_and_the_database_private(tmp_path):
    from engine.core.settings.root import Settings
    from engine.storage.database import Database

    data = tmp_path / "new" / "data"
    Settings.ensure_directories(SimpleNamespace(paths=SimpleNamespace(data_dir=data)))
    assert _mode(data) == 0o700
    database = Database(data / "chat_history.sqlite3")
    with database.transaction() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS probe (x INTEGER)")
        connection.execute("INSERT INTO probe VALUES (1)")
    for name in ("chat_history.sqlite3", "chat_history.sqlite3-wal", "chat_history.sqlite3-shm"):
        assert _mode(data / name) == 0o600, name
    database.close()
    scan = private_files.scan(data, None, None, [data / "chat_history.sqlite3"])
    assert scan["open"] == [] and scan["changes"] == [] and scan["token"] == ""


def test_an_existing_install_keeps_its_modes_until_the_owner_fixes_them(tmp_path):
    from engine.core.settings.root import Settings
    from engine.storage.database import Database

    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o775)
    old = data / "chat_history.sqlite3"
    Database(old).close()
    old.chmod(0o644)
    Settings.ensure_directories(SimpleNamespace(paths=SimpleNamespace(data_dir=data)))
    Database(old).close()
    assert _mode(data) == 0o775 and _mode(old) == 0o644            # an upgrade changes nothing by itself


def _upgraded(tmp_path: Path) -> dict:
    data, config = tmp_path / "data", tmp_path / "config"
    (data / "logs").mkdir(parents=True)
    config.mkdir()
    data.chmod(0o775)
    (data / "logs").chmod(0o775)
    database = data / "chat_history.sqlite3"
    for path in (database, data / "chat_history.sqlite3-wal", data / "notes.json", data / "logs" / "engine.log"):
        path.write_text("x")
        path.chmod(0o644)
    local = config / "settings.local.yaml"
    local.write_text("a: 1\n")
    local.chmod(0o664)
    return {"data_dir": data, "local_settings": local, "config_dir": config, "database_paths": [database]}


def test_the_upgrade_lists_what_others_read_and_previews_the_fix(tmp_path):
    paths = _upgraded(tmp_path)
    scan = private_files.scan(**paths)
    kinds = {Path(item["path"]).name: (item["kind"], item["mode"], item["target"]) for item in scan["open"]}
    assert kinds["data"] == ("data_dir", "0775", "0700")
    assert kinds["chat_history.sqlite3"] == ("database", "0644", "0600")
    assert kinds["chat_history.sqlite3-wal"] == ("database", "0644", "0600")
    assert kinds["settings.local.yaml"] == ("settings", "0664", "0600")
    assert kinds["notes.json"] == ("entry", "0644", "") and kinds["logs"] == ("entry", "0775", "")
    assert scan["entries_open"] == 2 and len(scan["changes"]) == 4 and scan["token"]
    assert all(change["rollback"].startswith(f"chmod {change['mode']} ") for change in scan["changes"])


def test_the_fix_applies_exactly_the_preview_never_recursively(tmp_path):
    paths = _upgraded(tmp_path)
    scan = private_files.scan(**paths)
    with pytest.raises(private_files.PreviewChanged):
        private_files.fix(**paths, token="another")
    done = private_files.fix(**paths, token=scan["token"])
    assert len(done["changed"]) == 4 and done["failed"] == []
    data = paths["data_dir"]
    assert _mode(data) == 0o700 and _mode(paths["local_settings"]) == 0o600
    assert _mode(data / "chat_history.sqlite3") == 0o600 and _mode(data / "chat_history.sqlite3-wal") == 0o600
    assert _mode(data / "notes.json") == 0o644 and _mode(data / "logs") == 0o775           # not recursive
    assert _mode(data / "logs" / "engine.log") == 0o644
    again = private_files.scan(**paths)
    assert again["changes"] == [] and again["entries_open"] == 2
    with pytest.raises(private_files.PreviewChanged):                       # nothing left: an old token refused
        private_files.fix(**paths, token=scan["token"])
    rollback = next(change["rollback"] for change in done["changed"] if change["path"] == str(data))
    subprocess.run(["sh", "-c", rollback], check=True)
    assert _mode(data) == 0o775


def test_links_and_files_outside_the_configuration_folder_are_never_changed(tmp_path):
    paths = _upgraded(tmp_path)
    outside = tmp_path / "elsewhere.yaml"
    outside.write_text("b: 2\n")
    outside.chmod(0o664)
    elsewhere = {**paths, "local_settings": outside}
    scan = private_files.scan(**elsewhere)
    item = next(entry for entry in scan["open"] if entry["kind"] == "settings")
    assert item["fixable"] is False and all(change["path"] != str(outside) for change in scan["changes"])
    private_files.fix(**elsewhere, token=scan["token"])
    assert _mode(outside) == 0o664
    target = tmp_path / "target.db"
    target.write_text("x")
    target.chmod(0o644)
    link = paths["data_dir"] / "linked.sqlite3"
    link.symlink_to(target)
    scan = private_files.scan(**paths)
    assert all("linked" not in change["path"] for change in scan["changes"])
    private_files.fix(**paths, token=scan["token"])
    assert _mode(target) == 0o644
