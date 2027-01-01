"""
The media migration's user accounts and Trash: a saved voice named after the account holder,
or saved by him, goes to his account's media with every file of it (its sample, record, engine clips and the copies
in its own .trash); a voice named after a person goes to that profile; a folder of voices that is no account's, to CarlEgid;
nothing in a Trash (CarlEgid's data/trash, the desktop's Trash folders) is ever planned, moved or restored.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from engine.core import accounts_folder, persons
from engine.maintenance.media_migration import moves, plan, sources
from engine.maintenance.media_migration.__main__ import build_plan
from engine.storage import media_accounts, media_home
from tests.support.legacy_cards import write_card

USER = "b7" * 16
PERSON = "iris"


def _write(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


@pytest.fixture()
def tree(tmp_path):
    data, comfy = tmp_path / "data", tmp_path / "ComfyUI"
    account = accounts_folder.user_folder_name("sam.user", USER)
    folder = write_card(data, persons.Person(PERSON, "main", "Iris", "Stone", "2026-01-01", owner=USER), account)
    data.mkdir(exist_ok=True)
    with sqlite3.connect(data / "chat_history.sqlite3") as connection:
        connection.executescript("CREATE TABLE users (id TEXT, username TEXT, display_name TEXT, role TEXT); "
                                 f"INSERT INTO users VALUES ('{USER}', 'sam.user', 'Sam User', 'admin');")
    voices = data / "voices" / USER
    _write(voices / "sam_01.json", json.dumps({"name": "sam_01", "user_id": USER, "consent_declared_at": "x"}))
    for suffix in (".wav", ".qwen3tts.wav", ".qwen3tts.txt"):
        _write(voices / f"sam_01{suffix}", b"own voice")
    _write(voices / ".trash" / "20261116-1" / "sam.json", json.dumps({"name": "sam", "user_id": USER}))
    _write(voices / ".trash" / "20261116-1" / "sam.wav", b"old voice")
    _write(voices / "iris.json", json.dumps({"name": "iris", "user_id": USER, "consent_note": "chosen as Iris's"}))
    _write(voices / "iris.wav", b"profile voice")
    _write(voices / "aria.json", json.dumps({"name": "aria", "user_id": USER, "consent_note": "Iris's new voice"}))
    _write(voices / "aria.wav", b"other voice")
    _write(data / "voices" / "samples" / "1_engine.wav", b"a sample")
    _write(data / "trash" / "2026-11-25" / "x" / "payload" / "image.png", b"trashed in CarlEgid")
    _write(comfy / "output" / ".Trash-1000" / "files" / "image_00001_.png", b"trashed on the desktop")
    _write(comfy / "output" / "Trash" / "image_00002_.png", b"trashed")
    before = media_home._data_dir, media_home._lookup, media_accounts._store
    yield data, comfy, folder
    media_home._data_dir, media_home._lookup, media_accounts._store = before


def test_an_accounts_voice_goes_to_it_a_profiles_to_the_profile_and_nothing_from_a_trash(tree, tmp_path):
    data, comfy, folder = tree
    entries, problems = build_plan(data, comfy, scratch=tmp_path / "scratch")
    assert problems == []
    planned = {Path(item.old).relative_to(data).as_posix(): item for item in entries if item.old.startswith(str(data))}
    his = folder.parent / "media" / "voices" / USER
    theirs = folder / "media" / "voices" / USER
    for name in ("sam_01.json", "sam_01.wav", "sam_01.qwen3tts.wav", "sam_01.qwen3tts.txt"):
        assert (planned[f"voices/{USER}/{name}"].owner, Path(planned[f"voices/{USER}/{name}"].new)) == \
            (f"account:{USER}", his / name), name
    for name in ("sam.json", "sam.wav"):                                       # the voice's own .trash goes with it
        item = planned[f"voices/{USER}/.trash/20261116-1/{name}"]
        assert (item.owner, Path(item.new)) == (f"account:{USER}", his / ".trash" / "20261116-1" / name)
    for name in ("iris.json", "iris.wav", "aria.json", "aria.wav"):           # named after the profile, or the record says
        assert (planned[f"voices/{USER}/{name}"].owner, Path(planned[f"voices/{USER}/{name}"].new)) == \
            (f"person:{PERSON}", theirs / name), name
    assert planned["voices/samples/1_engine.wav"].owner == "system"
    assert not any(sources.in_trash(Path(item.old), data) for item in entries)
    assert not any("trash" in item.old.lower() and "/voices/" not in item.old for item in entries)
    assert plan.person_label(data, f"account:{USER}") == f"account {folder.parent.name}"


def test_a_source_in_a_trash_is_never_moved(tree, tmp_path):
    data, _comfy, _folder = tree
    trashed = data / "trash" / "2026-11-25" / "x" / "payload" / "image.png"
    item = plan.Entry(str(trashed), str(tmp_path / "out.png"), "stray", "system", "CARLEGID_SYSTEM", "test",
                      trashed.stat().st_size, "0" * 64, plan.MOVE)
    assert moves.move_one(item, trash=None, data_dir=data).startswith("skipped: in a Trash")
    assert trashed.is_file() and not (tmp_path / "out.png").exists()
    assert sources.in_trash(Path.home() / ".local" / "share" / "Trash" / "files" / "a.png", data)
    assert not sources.in_trash(data / "voices" / USER / ".trash" / "1" / "a.wav", data)   # a voice's own .trash
