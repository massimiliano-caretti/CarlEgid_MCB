"""
engine/core/stand_in_chats.py (used only with storage.legacy_persons on, the rollback; the engine's start and the
backup restore skip it otherwise): a new installation's first chats (written to the unowned default person's file)
follow its owner's own person when she becomes the main one at the next start (found by the fresh-installation
check: they were out of sight after the first restart). Only from the stand-in, only to an owned person with no file
yet.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from engine.core import persons, stand_in_chats


def _person(data_dir, person_id: str, owner: str = "", user_folder: str = "", gender: str = "feminine"):
    card = persons.Person.from_dict({"id": person_id, "role": "main", "first_name": person_id.title(), "last_name": "",
                                     "born": "2026-11-21", "gender": gender, "owner": owner})
    return persons.create(data_dir, card, user_folder)


def _chats_file(folder, person_id: str, rows: int = 1):
    path = persons.layout(folder, person_id).conversations_file
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY)")
        connection.executemany("INSERT INTO conversations VALUES (?)", [(f"c{i}",) for i in range(rows)])
        connection.commit()
    return path


@pytest.fixture()
def household(tmp_path):
    stand_in = _person(tmp_path, stand_in_chats.STAND_IN)
    owner = _person(tmp_path, "owned", owner="u1", user_folder="user_u1", gender="masculine")   # a male person
    return tmp_path, stand_in, owner


def test_the_first_session_s_chats_follow_the_owner_s_person(household):
    data_dir, stand_in, owner = household
    source = _chats_file(stand_in, stand_in_chats.STAND_IN, rows=3)
    moved = stand_in_chats.adopt(data_dir, "owned")
    assert moved == persons.layout(owner, "owned").conversations_file and not source.exists()
    with closing(sqlite3.connect(moved)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 3


def test_a_person_with_her_own_chats_is_never_overwritten(household):
    data_dir, stand_in, owner = household
    source = _chats_file(stand_in, stand_in_chats.STAND_IN)
    target = _chats_file(owner, "owned", rows=2)
    assert stand_in_chats.adopt(data_dir, "owned") is None
    assert source.exists() and target.exists()


def test_an_owned_default_person_or_an_unowned_main_keeps_its_file(tmp_path):
    owned = _person(tmp_path, stand_in_chats.STAND_IN, owner="u1")
    _person(tmp_path, "nobody")
    source = _chats_file(owned, stand_in_chats.STAND_IN)
    assert stand_in_chats.adopt(tmp_path, "nobody") is None and source.exists()


def test_an_empty_stand_in_file_or_the_stand_in_itself_moves_nothing(household):
    data_dir, stand_in, _ = household
    source = _chats_file(stand_in, stand_in_chats.STAND_IN, rows=0)
    assert stand_in_chats.adopt(data_dir, "owned") is None and source.exists()
    assert stand_in_chats.adopt(data_dir, stand_in_chats.STAND_IN) is None


def test_a_backup_of_the_first_session_restores_into_the_owner_s_person(household, tmp_path_factory):
    data_dir, stand_in, owner = household
    archive = tmp_path_factory.mktemp("archive")
    archived = archive / persons.layout(stand_in, stand_in_chats.STAND_IN).conversations_file.relative_to(data_dir)
    archived.parent.mkdir(parents=True)
    _chats_file(stand_in, stand_in_chats.STAND_IN, rows=2).replace(archived)     # the archive's stand-in file
    target = _chats_file(owner, "owned", rows=5)                                  # her file now: later chats
    assert stand_in_chats.restore_into_main(data_dir, "owned", archive) == target
    with closing(sqlite3.connect(target)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 2
    own = archive / target.relative_to(data_dir)                                  # an archive with her own file
    own.parent.mkdir(parents=True)
    own.write_bytes(target.read_bytes())
    assert stand_in_chats.restore_into_main(data_dir, "owned", archive) is None
