"""Roles, not ids (phase 4 of persons per user): one reference person per user, the framework's self follows its
owner's (engine/core/person_roles.py, persons.configure)."""

from __future__ import annotations

import json

import pytest

from engine.core import person_roles, persons

OWNER, OTHER = "u-owner", "u-other"


def _person(root, user_folder, person_id, first, role, owner, created):
    folder = root / persons.ROOT / user_folder / f"{first}_X_2026-11-06"
    folder.mkdir(parents=True)
    (folder / persons.IDENTITY_FILE).write_text(json.dumps({
        "id": person_id, "role": role, "first_name": first, "last_name": "X", "born": "2026-11-06",
        "gender": "feminine", "owner": owner, "created_at": created}))
    return folder


@pytest.fixture()
def home(tmp_path):
    _person(tmp_path, "owner_u-owner", "main_profile", "MainProfile", "main", OWNER, "2026-10-11T00:00")
    _person(tmp_path, "owner_u-owner", "second_profile", "SecondProfile", "friend", OWNER, "2026-10-28T00:00")
    _person(tmp_path, "owner_u-owner", "sofia", "Sofia", "friend", OWNER, "2026-11-06T12:00")
    _person(tmp_path, "other_u-other", "alfred", "Alfred", "main", OTHER, "2026-11-06T10:00")
    _person(tmp_path, "other_u-other", "bruce", "Bruce", "friend", OTHER, "2026-11-06T11:00")
    yield tmp_path
    persons.configure(tmp_path / "empty")                  # the defaults back for the other tests


def _roles(root):
    return {pid: persons.identity(folder, pid).role for pid, folder in persons.folders(root).items()}


def test_a_bare_or_legacy_folder_keeps_the_default_ids(tmp_path):
    assert person_roles.resolve(tmp_path) == (persons.DEFAULT_MAIN, persons.DEFAULT_FRIEND)
    persons.configure(tmp_path)
    assert (persons.MAIN, persons.FRIEND) == ("main_profile", "second_profile") and persons.name() == "MainProfile"


def test_the_live_layout_resolves_to_pmain_and_psecond(home):
    assert person_roles.resolve(home, OWNER) == ("main_profile", "second_profile")
    assert person_roles.resolve(home) == ("main_profile", "second_profile")              # the owner read from MainProfile's card


def test_the_owner_chooses_another_reference_and_his_self_follows_at_the_next_start(home):
    persons.configure(home, OWNER)
    found = person_roles.set_reference(home, OWNER, "sofia", OWNER)
    assert found == {"reference": "sofia", "previous": ["main_profile"], "changed": ["main_profile", "sofia"], "restart": True}
    assert _roles(home)["main_profile"] == "friend" and _roles(home)["sofia"] == "main"         # MainProfile keeps living, secondary
    assert persons.MAIN == "main_profile"                                             # never switched under a running self
    persons.configure(home, OWNER)                                           # the next start
    assert (persons.MAIN, persons.FRIEND) == ("sofia", "second_profile") and persons.name() == "Sofia"
    assert persons.main_of(home, OWNER).id == "sofia"


def test_another_users_choice_never_touches_the_owners_self(home):
    persons.configure(home, OWNER)
    found = person_roles.set_reference(home, OTHER, "bruce", OWNER)
    assert found["restart"] is False and found["previous"] == ["alfred"]
    persons.configure(home, OWNER)
    assert (persons.MAIN, persons.FRIEND) == ("main_profile", "second_profile")
    assert persons.main_of(home, OTHER).id == "bruce"


def test_only_ones_own_persons_and_exactly_one_reference_per_user(home):
    with pytest.raises(PermissionError):
        person_roles.set_reference(home, OTHER, "main_profile")
    with pytest.raises(KeyError):
        person_roles.set_reference(home, OWNER, "nobody")
    for chosen in ("second_profile", "sofia", "main_profile", "main_profile"):
        person_roles.set_reference(home, OWNER, chosen, OWNER)
        roles = _roles(home)
        assert [pid for pid in ("main_profile", "second_profile", "sofia") if roles[pid] == "main"] == [chosen]
        assert [pid for pid in ("alfred", "bruce") if roles[pid] == "main"] == ["alfred"]
    assert person_roles.set_reference(home, OWNER, "main_profile", OWNER)["changed"] == []        # already: nothing written


def test_the_friend_is_kept_or_the_oldest_secondary(home):
    person_roles.set_reference(home, OWNER, "second_profile", OWNER)
    assert person_roles.resolve(home, OWNER, "second_profile") == ("second_profile", "main_profile")         # MainProfile is the oldest secondary


def test_the_admin_account_is_read_from_the_database(tmp_path):
    import sqlite3

    database = tmp_path / "chat_history.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE users (id TEXT, role TEXT, created_at TEXT)")
        db.executemany("INSERT INTO users VALUES (?, ?, ?)", [("u1", "user", "1"), ("u2", "admin", "2")])
    assert person_roles.admin_account(database) == "u2"
    assert person_roles.admin_account(tmp_path / "missing.sqlite3") == ""
