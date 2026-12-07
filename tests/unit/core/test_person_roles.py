"""Roles, not ids, of the legacy person profiles (engine/core/person_roles.py, persons.configure): read only with
storage.legacy_persons on (the rollback); off, the Entity is bound whatever the cards say."""

from __future__ import annotations

import json

import pytest

from engine.core import person_roles, persons

OWNER, OTHER = "u-owner", "u-other"


def _person(root, user_folder, person_id, role, owner, created):
    folder = root / persons.ROOT / user_folder / f"{person_id}_X_2026-11-06"
    folder.mkdir(parents=True)
    (folder / persons.IDENTITY_FILE).write_text(json.dumps({
        "id": person_id, "role": role, "first_name": person_id.title(), "last_name": "X", "born": "2026-11-06",
        "owner": owner, "created_at": created}))
    return folder


@pytest.fixture()
def home(tmp_path):
    _person(tmp_path, "owner_u-owner", "ref_a", "main", OWNER, "2026-10-11T00:00")
    _person(tmp_path, "owner_u-owner", "sec_a", "friend", OWNER, "2026-10-28T00:00")
    _person(tmp_path, "owner_u-owner", "sec_b", "friend", OWNER, "2026-11-06T12:00")
    _person(tmp_path, "other_u-other", "ref_b", "main", OTHER, "2026-11-06T10:00")
    _person(tmp_path, "other_u-other", "sec_c", "friend", OTHER, "2026-11-06T11:00")
    yield tmp_path
    persons.configure(tmp_path / "empty", legacy=False)    # the Entity back for the other tests


def test_a_bare_folder_keeps_the_default_ids(tmp_path):
    assert person_roles.resolve(tmp_path) == (persons.DEFAULT_MAIN, persons.DEFAULT_FRIEND)
    persons.configure(tmp_path, legacy=True)
    assert (persons.MAIN, persons.FRIEND) == (persons.DEFAULT_MAIN, persons.DEFAULT_FRIEND)
    assert persons.name() == "CarlEgid"


def test_the_owner_s_reference_and_friend_are_bound_by_their_roles(home):
    assert person_roles.resolve(home, OWNER) == ("ref_a", "sec_a")
    # two users' reference cards and no admin account given: no owner known, the default ids
    assert person_roles.resolve(home) == (persons.DEFAULT_MAIN, persons.DEFAULT_FRIEND)
    persons.configure(home, OWNER, legacy=True)
    assert (persons.MAIN, persons.FRIEND) == ("ref_a", "sec_a") and persons.name() == "Ref_A"
    assert persons.main_of(home, OTHER).id == "ref_b"


def test_the_switch_off_binds_the_entity_whatever_the_cards_say(home):
    persons.configure(home, OWNER, legacy=False)
    assert (persons.MAIN, persons.FRIEND) == (persons.DEFAULT_MAIN, persons.DEFAULT_FRIEND)
    assert persons.name() == "CarlEgid" and persons.main_of(home, OWNER) is None


def test_the_friend_is_kept_or_the_oldest_secondary(home):
    assert person_roles.resolve(home, OWNER, "sec_b") == ("ref_a", "sec_b")
    assert person_roles.resolve(home, OWNER, "unknown") == ("ref_a", "sec_a")


def test_the_admin_account_is_read_from_the_database(tmp_path):
    import sqlite3

    database = tmp_path / "chat_history.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE users (id TEXT, role TEXT, created_at TEXT)")
        db.executemany("INSERT INTO users VALUES (?, ?, ?)", [("u1", "user", "1"), ("u2", "admin", "2")])
    assert person_roles.admin_account(database) == "u2"
    assert person_roles.admin_account(tmp_path / "missing.sqlite3") == ""
