"""
The engine starts as the Entity, CarlEgid (storage.legacy_persons off, the default): on a data folder that still holds
an earlier layout's legacy person data (cards, a first session's chats, a self, chat spaces) nothing of it is read,
created, moved or changed, /api/config names CarlEgid with no person, and Settings > Health reports the data
(engine/maintenance/doctor_legacy_data.py). With the switch on, the start does what it did before (the rollback): the
first session's chats follow the owner's person.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from engine.core import persons
from engine.maintenance import doctor_legacy_data

LOCAL = ("127.0.0.1", 50000)
LEGACY_PARTS = ("Synthetic_Person", "CARLEGID_SYSTEM", "personality")


def _card(folder: Path, **card) -> Path:
    folder.mkdir(parents=True)
    (folder / "person.json").write_text(json.dumps(card), encoding="utf-8")
    return folder


def _chats(path: Path, rows: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY)")
        connection.executemany("INSERT INTO conversations VALUES (?)", [(f"c{i}",) for i in range(rows)])
        connection.commit()
    return path


def _legacy_data(data: Path) -> tuple[Path, Path]:
    """A stand-in with a first session's chats, the owner's own reference card, a self, a chat space's file."""
    root = data / persons.ROOT
    stand_in = _card(root / "CARLEGID__2026-11-21", id=persons.DEFAULT_MAIN, role="main", first_name="CarlEgid",
                     last_name="", born="2026-11-21", owner="")
    owned = _card(root / "user_u1" / "Someone_Else_2026-11-21", id="someone", role="main", first_name="Someone",
                  last_name="Else", born="2026-11-21", created_at="2026-11-21T22:00:00+01:00", owner="u1", height_cm=180,
                  background=["a degree"])
    _chats(persons.layout(stand_in, persons.DEFAULT_MAIN).conversations_file, 3)
    (data / "personality").mkdir()
    (data / "personality" / "notes.txt").write_text("kept", encoding="utf-8")
    _chats(data / "CARLEGID_SYSTEM" / "user_u1" / "conversations" / "conversations.sqlite3", 1)
    return stand_in, owned


def _admin(database: Path) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("INSERT INTO users (id, username, display_name, password_hash, role, created_at) "
                           "VALUES ('u1', 'owner', 'Owner', 'x', 'admin', '2026-11-21T22:00:00+00:00')")
        connection.commit()


def _snapshot(data: Path) -> dict[str, str]:
    return {str(path.relative_to(data)): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "dir"
            for part in LEGACY_PARTS for path in sorted((data / part).rglob("*"))}


def test_the_start_creates_or_moves_nothing_of_a_person(isolated_settings):
    from engine.main import create_app

    data = isolated_settings.paths.data_dir
    assert isolated_settings.storage.legacy_persons is False
    _legacy_data(data)
    _admin(isolated_settings.paths.database_file)
    before = _snapshot(data)
    with TestClient(create_app(), client=LOCAL) as client:
        config = client.get("/api/config").json()
        health = [row for row in doctor_legacy_data.found_items(data, client.app.state.services.database)]
        row = doctor_legacy_data.legacy_data_check(client.app.state.services)
    assert _snapshot(data) == before                                   # nothing created, moved or changed
    assert config["assistant_name"] == "CarlEgid" and config["person"] is None
    assert config["default_voice"] == isolated_settings.speech.tts_default_voice
    assert (persons.MAIN, persons.name(), persons.person().body) == (persons.DEFAULT_MAIN, "CarlEgid", "")
    assert isolated_settings.paths.conversations_file == data / "chat_history.sqlite3"
    assert isolated_settings.paths.memory_dir == data / "memory"
    assert health == ["Synthetic_Person/**/person.json: 2", "Synthetic_Person/**/conversations/*.sqlite3: 1",
                      "personality/", "CARLEGID_SYSTEM/*/conversations/*.sqlite3: 1"]
    assert row["status"] == "warn" and row["id"] == "legacy_person_data"


class _Stop(Exception):
    pass


def test_with_the_switch_on_the_first_session_follows_the_owner_s_person(isolated_settings, monkeypatch):
    """The persons part of the start only (the services are not built: the fake chats file is not a real store)."""
    import pytest

    from engine.app import main
    from engine.main import create_app

    def stop(settings):
        raise _Stop

    monkeypatch.setattr(main, "build_services", stop)
    data = isolated_settings.paths.data_dir
    isolated_settings.storage.legacy_persons = True
    stand_in, owned = _legacy_data(data)
    _admin(isolated_settings.paths.database_file)
    with pytest.raises(_Stop), TestClient(create_app(), client=LOCAL):
        pass
    assert persons.legacy() and persons.MAIN == "someone" and persons.name() == "Someone"
    assert isolated_settings.paths.person_id == "someone"
    assert not persons.layout(stand_in, persons.DEFAULT_MAIN).conversations_file.exists()
    assert persons.layout(owned, "someone").conversations_file.is_file()      # moved, as before
    assert doctor_legacy_data.legacy_data_check(SimpleServices(isolated_settings))["status"] == "info"


def test_an_empty_data_folder_is_reported_ok(tmp_path):
    from engine.maintenance.doctor import OK

    assert doctor_legacy_data.found_items(tmp_path) == []
    settings = type("S", (), {"paths": type("P", (), {"data_dir": tmp_path})(), "storage": None})()
    assert doctor_legacy_data.legacy_data_check(SimpleServices(settings))["status"] == OK


class SimpleServices:
    def __init__(self, settings):
        self.settings = settings
