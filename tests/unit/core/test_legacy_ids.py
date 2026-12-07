"""
engine/core/legacy_ids.py: with storage.legacy_persons off (the default) the default cards are the Entity's whatever
the environment, the local settings or the data folder hold; on (the rollback) they come from local sources only (a
fixture file, the local settings, the cards under data/accounts, or under its old name Synthetic_Person before the
rename), else neutral placeholders; the friend's legacy settings section is her id.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.core import accounts_folder, legacy_ids

SWITCH_ON = "storage:\n  legacy_persons: true\n"


def _card(data: Path, folder: str, under: str = accounts_folder.NAME, **card) -> None:
    path = data / under / folder / "person.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(card), encoding="utf-8")


def _config(tmp_path: Path, monkeypatch, local: str = "", versioned: str = SWITCH_ON) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "settings.yaml").write_text(f"paths:\n  data_dir: {data}\n{versioned}", encoding="utf-8")
    (tmp_path / "settings.local.yaml").write_text(local, encoding="utf-8")
    monkeypatch.delenv(legacy_ids.ENV, raising=False)
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    monkeypatch.setenv("CARLEGID_CONFIG", str(tmp_path / "settings.yaml"))
    return data


def test_with_the_switch_off_nothing_of_a_person_is_read(tmp_path, monkeypatch):
    data = _config(tmp_path, monkeypatch, "legacy_persons:\n  main: {id: one, first_name: One}\n"
                                          "  friend: {id: two, first_name: Two}\n", versioned="")
    _card(data, "u_1/One_X_2026-01-05", id="one", role="main", first_name="One", born="2026-01-05")
    _card(data, "u_1/Two_X_2026-02-01", id="two", role="friend", first_name="Two", born="2026-02-01")
    fixture = tmp_path / "persons.json"
    fixture.write_text(json.dumps({"main": {"id": "x1"}, "friend": {"id": "x2"}}), encoding="utf-8")
    monkeypatch.setenv(legacy_ids.ENV, str(fixture))
    main, friend, found = legacy_ids._resolve()
    assert found == "entity" and main == legacy_ids.ENTITY and friend["id"] == "friend_person"
    assert main["first_name"] == "CarlEgid" and not {"height_cm", "human_age", "build", "background"} & set(main)
    # the local overlay decides over the versioned file
    (tmp_path / "settings.local.yaml").write_text("storage:\n  legacy_persons: false\n", encoding="utf-8")
    (tmp_path / "settings.yaml").write_text(f"paths:\n  data_dir: {data}\n{SWITCH_ON}", encoding="utf-8")
    assert legacy_ids._resolve()[2] == "entity"


def test_the_switch_is_true_only_when_set_to_true():
    assert not legacy_ids.enabled_in({}) and not legacy_ids.enabled_in(None, None)
    assert legacy_ids.enabled_in({"storage": {"legacy_persons": True}})
    assert not legacy_ids.enabled_in({"storage": {"legacy_persons": "yes"}})
    assert not legacy_ids.enabled_in({"storage": {"legacy_persons": True}}, {"storage": {"legacy_persons": False}})
    assert legacy_ids.enabled_in({"storage": {}}, {"storage": {"legacy_persons": True}})
    assert legacy_ids.ENABLED is False and legacy_ids.FOUND == "entity"      # the tests run as the Entity


def test_the_oldest_cards_give_the_default_persons(tmp_path, monkeypatch):
    data = _config(tmp_path, monkeypatch)
    _card(data, "a_1/One_X_2026-01-05", id="one", role="main", first_name="One", last_name="X",
          born="2026-01-05", owner="a1", background=["a painter"], temperament=["warm"])
    _card(data, "b_2/Two_X_2026-01-07", id="two", role="main", first_name="Two", born="2026-01-07", owner="b2")
    _card(data, "a_1/Three_X_2026-02-01", id="three", role="friend", first_name="Three", born="2026-02-01",
          owner="a1")
    main, friend, found = legacy_ids._resolve()
    assert found == "cards" and main["id"] == "one" and friend["id"] == "three"    # her own user's next person
    assert main["background"] == ["a painter"] and "temperament" not in main and "owner" not in main
    assert main["role"] == "main" and friend["role"] == "friend"
    (data / accounts_folder.NAME).rename(data / accounts_folder.LEGACY_NAME)    # the old name, before the rename
    assert legacy_ids._resolve() == (main, friend, "cards")


def test_a_role_changed_later_never_moves_the_defaults(tmp_path, monkeypatch):
    data = _config(tmp_path, monkeypatch)
    _card(data, "a_1/One_X_2026-01-05", id="one", role="friend", first_name="One", born="2026-01-05")
    _card(data, "a_1/Three_X_2026-02-01", id="three", role="main", first_name="Three", born="2026-02-01")
    main, friend, _ = legacy_ids._resolve()
    assert (main["id"], friend["id"]) == ("one", "three")


def test_a_new_installation_s_defaults_stay_put_at_its_second_start(tmp_path, monkeypatch):
    """Its two default persons and its owner's first one are born the same day: the main default stays the main
    stand-in (found by the fresh-installation check: the folder names put the friend first)."""
    data = _config(tmp_path, monkeypatch)
    _card(data, "CARLEGID__2026-11-21", id="main_person", role="main", first_name="CarlEgid", born="2026-11-21",
          created_at="", owner="")
    _card(data, "Friend__2026-11-21", id="friend_person", role="friend", first_name="Friend", born="2026-11-21",
          created_at="", owner="")
    _card(data, "user_1/Four_X_2026-11-21", id="four", role="main", first_name="Four", gender="masculine",
          born="2026-11-21", created_at="2026-11-21T22:55:11+01:00", owner="u1")
    main, friend, found = legacy_ids._resolve()
    assert found == "cards" and (main["id"], friend["id"]) == ("main_person", "friend_person")


def test_the_local_settings_and_the_fixture_win_and_a_fresh_installation_is_neutral(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch, "legacy_persons:\n  main: {id: one, first_name: One}\n"
                                   "  friend: {id: two, first_name: Two}\n")
    main, friend, found = legacy_ids._resolve()
    assert found == "local" and (main["id"], friend["id"]) == ("one", "two")
    fixture = tmp_path / "persons.json"
    fixture.write_text(json.dumps({"main": {"id": "x1"}, "friend": {"id": "x2"}}), encoding="utf-8")
    monkeypatch.setenv(legacy_ids.ENV, str(fixture))
    assert legacy_ids._resolve()[2] == "env"
    monkeypatch.delenv(legacy_ids.ENV)
    (tmp_path / "settings.local.yaml").write_text("", encoding="utf-8")
    main, friend, found = legacy_ids._resolve()
    assert found == "placeholder" and main["id"] == "main_person" and friend["id"] == "friend_person"


def test_the_friend_s_legacy_section_is_folded_into_friend():
    old = legacy_ids.FRIEND_SECTION
    raw = {old: {"enabled": True, f"{old}_calls": [4, 10]}, "friend": {"bond": True}, "legacy_persons": {"main": {}}}
    out = legacy_ids.migrate_settings(raw)
    assert out == {"friend": {"enabled": True, "friend_calls": [4, 10], "bond": True}}
    assert legacy_ids.migrate_settings({"friend": {"enabled": False}}) == {"friend": {"enabled": False}}
    assert legacy_ids.migrate_settings(None) == {}
