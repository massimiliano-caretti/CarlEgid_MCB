"""
The data folder entries CarlEgid may delete without asking: exactly the confirmed list of regenerable folders (caches,
logs, traces...) and the *.log files at the top. Everything else in the data folder is the user's and always asks.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.security.guards import user_files

CONFIRMED = ("cache", "logs", "traces", "verification", "repo_index", "llamacpp_slots", "deletion_snapshots",
             "worktrees", "arenas", "bench", "eval")
USERS = ("chat_history.sqlite3", "chat_history.sqlite3-wal", "memory", "secrets", "backups", "checkpoints", "files",
         "workspace", "trash", "voices", "skills", "tls", "run", "summaries", "photos", "push", "config",
         "project_trust.json", "behavior_profiles.json", "proposals.json", "user_actions.json", "unknown_new_folder")


def _services(data: Path) -> SimpleNamespace:
    return SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=str(data))))


def test_the_list_is_exactly_the_confirmed_one():
    # a new entry is a deliberate decision: this test changes with it
    assert user_files.OWN_DATA_FOLDERS == CONFIRMED
    assert not set(USERS) & set(user_files.OWN_DATA_FOLDERS)


@pytest.mark.parametrize("folder", CONFIRMED)
def test_regenerable_folders_are_carlegids_own(tmp_path, folder):
    data = tmp_path / "data"
    target = data / folder / "sub" / "x.bin"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"1")
    services = _services(data)
    assert user_files.carlegid_owned(target, services=services)
    assert user_files.carlegid_owned(data / folder, services=services)


@pytest.mark.parametrize("entry", USERS)
def test_everything_else_in_the_data_folder_is_the_users(tmp_path, entry):
    data = tmp_path / "data"
    data.mkdir()
    target = data / entry
    if "." in entry:
        target.write_text("x")
    else:
        (target / "inner").mkdir(parents=True)
        (target / "inner" / "a.txt").write_text("x")
    services = _services(data)
    assert not user_files.carlegid_owned(target, services=services)
    if target.is_dir():
        assert not user_files.carlegid_owned(target / "inner" / "a.txt", services=services)


def test_top_level_log_files_only(tmp_path):
    data = tmp_path / "data"
    (data / "folder.log").mkdir(parents=True)
    (data / "engine.log").write_text("x")
    (data / "memory").mkdir()
    (data / "memory" / "notes.log").write_text("x")
    services = _services(data)
    assert user_files.carlegid_owned(data / "engine.log", services=services)
    assert not user_files.carlegid_owned(data / "folder.log", services=services)       # a folder, not a log file
    assert not user_files.carlegid_owned(data / "memory" / "notes.log", services=services)
    assert not user_files.carlegid_owned(data, services=services)                     # the data folder itself


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symbolic links")
def test_a_link_from_a_cache_folder_into_user_data_is_the_users(tmp_path):
    data = tmp_path / "data"
    (data / "memory").mkdir(parents=True)
    (data / "memory" / "MEMORY.md").write_text("x")
    (data / "cache").mkdir()
    os.symlink(data / "memory", data / "cache" / "link")
    assert not user_files.carlegid_owned(data / "cache" / "link" / "MEMORY.md", services=_services(data))
