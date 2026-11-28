"""
engine/core/legacy_ids.py: the default persons come from local sources only (a fixture file, the local settings, the
cards under data/Synthetic_Person), else neutral placeholders; the friend's legacy settings section is her id.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.core import legacy_ids


def _card(data: Path, folder: str, **card) -> None:
    path = data / "Synthetic_Person" / folder / "person.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(card), encoding="utf-8")


def _config(tmp_path: Path, monkeypatch, local: str = "") -> Path:
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "settings.yaml").write_text(f"paths:\n  data_dir: {data}\n", encoding="utf-8")
    (tmp_path / "settings.local.yaml").write_text(local, encoding="utf-8")
    monkeypatch.delenv(legacy_ids.ENV, raising=False)
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    monkeypatch.setenv("CARLEGID_CONFIG", str(tmp_path / "settings.yaml"))
    return data


def test_the_oldest_cards_give_the_default_persons(tmp_path, monkeypatch):
    data = _config(tmp_path, monkeypatch)
    _card(data, "anna_1/Livia_Serra_2026-01-05", id="livia", role="main", first_name="Livia", last_name="Serra",
          born="2026-01-05", owner="a1", background=["a painter"], temperament=["warm"])
    _card(data, "bruno_2/Ugo_Bassi_2026-01-07", id="ugo", role="main", first_name="Ugo", born="2026-01-07", owner="b2")
    _card(data, "anna_1/Nora_Riva_2026-02-01", id="nora", role="friend", first_name="Someone", born="2026-02-01",
          owner="a1")
    main, friend, found = legacy_ids._resolve()
    assert found == "cards" and main["id"] == "livia" and friend["id"] == "nora"    # her own user's next person
    assert main["background"] == ["a painter"] and "temperament" not in main and "owner" not in main
    assert main["role"] == "main" and friend["role"] == "friend"


def test_a_role_changed_later_never_moves_the_defaults(tmp_path, monkeypatch):
    data = _config(tmp_path, monkeypatch)
    _card(data, "anna_1/Livia_Serra_2026-01-05", id="livia", role="friend", first_name="Livia", born="2026-01-05")
    _card(data, "anna_1/Nora_Riva_2026-02-01", id="nora", role="main", first_name="Someone", born="2026-02-01")
    main, friend, _ = legacy_ids._resolve()
    assert (main["id"], friend["id"]) == ("livia", "nora")


def test_a_new_installation_s_defaults_stay_put_at_its_second_start(tmp_path, monkeypatch):
    """Its two default persons and its owner's first one are born the same day: the main default stays the main
    stand-in (found by the fresh-installation check: the folder names put the friend first)."""
    data = _config(tmp_path, monkeypatch)
    _card(data, "CARLEGID__2026-11-21", id="main_person", role="main", first_name="CarlEgid", born="2026-11-21",
          created_at="", owner="")
    _card(data, "Friend__2026-11-21", id="friend_person", role="friend", first_name="Friend", born="2026-11-21",
          created_at="", owner="")
    _card(data, "user_1/Mario_Rossi_2026-11-21", id="mario", role="main", first_name="Mario", gender="masculine",
          born="2026-11-21", created_at="2026-11-21T22:55:11+01:00", owner="u1")
    main, friend, found = legacy_ids._resolve()
    assert found == "cards" and (main["id"], friend["id"]) == ("main_person", "friend_person")


def test_the_local_settings_and_the_fixture_win_and_a_fresh_installation_is_neutral(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch, "legacy_persons:\n  main: {id: mara, first_name: Mara}\n"
                                   "  friend: {id: tea, first_name: Tea}\n")
    main, friend, found = legacy_ids._resolve()
    assert found == "local" and (main["id"], friend["id"]) == ("mara", "tea")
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
