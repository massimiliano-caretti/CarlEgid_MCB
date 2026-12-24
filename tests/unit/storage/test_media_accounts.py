"""
A user account's own media home (engine/storage/media_accounts.py): his account's folder under accounts/ (the
one its persons live in; LEGACY_NAME until 2026-12, engine/core/accounts_folder.py), found by the id's start or
named from his username, under the old name too until the start renames it; his saved voices, his watch's copies,
his cameras' files, his voice-tone readings, his recordings and his memory photos go there, a voice moved to a person
is still found, and the animated photograph keeps restoring her head from the place of before until it is moved.
"""

from __future__ import annotations

import contextvars
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import accounts_folder, persons
from engine.storage import media_accounts, media_home, media_places
from tests.support.legacy_cards import write_card

USER, OTHER = "b7" * 16, "c8" * 16
CHAT = "d" * 32
PERSON = "p_one"


class _Users:
    def __init__(self, rows):
        self.rows = rows

    def get(self, user_id):
        return next((row for row in self.rows if row["id"] == user_id), None)

    def list_users(self):
        return list(self.rows)


@pytest.fixture()
def data(tmp_path):
    before = media_home._data_dir, media_home._lookup, media_accounts._store
    folder = tmp_path / "data"
    write_card(folder, persons.Person(PERSON, "main", "Iris", "Stone", "2026-01-01", owner=USER),
               accounts_folder.user_folder_name("sam.user", USER))
    media_home.configure(folder)
    media_accounts.use_store(_Users([{"id": USER, "username": "sam.user", "role": "admin"},
                                     {"id": OTHER, "username": "guest.two", "role": "user"}]))
    yield folder
    media_home._data_dir, media_home._lookup, media_accounts._store = before
    media_home._chats.clear()


def _account(data: Path) -> Path:
    return accounts_folder.root(data) / accounts_folder.user_folder_name("sam.user", USER)


def _settings(data: Path):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=data), safety=None)


def _as(function, person: str | None = PERSON):
    context = contextvars.copy_context()
    context.run(persons.speak_as, person)
    return context.run(function)


def test_the_accounts_folder_is_the_one_of_its_persons(data):
    assert media_accounts.home(data, USER) == _account(data)
    assert media_accounts.homes(data) == [_account(data)]                      # never a person's folder
    other = accounts_folder.root(data) / accounts_folder.user_folder_name("guest.two", OTHER)
    assert media_accounts.home(data, OTHER) == other
    assert media_accounts.home(data, None) is None and media_accounts.owner_id() == USER
    assert _account(data) in media_home.homes(data)
    assert media_home.account_home(data, None) == data / "CARLEGID_SYSTEM"     # the guest: CarlEgid's
    assert _account(data).parent == data / "accounts"


def test_the_account_s_media_is_found_under_the_old_name_and_after_the_rename(data):
    from engine.core import accounts_folder

    saved = media_home.account_home(data, USER) / "media" / "voices" / USER / "sam_01.wav"
    saved.parent.mkdir(parents=True)
    saved.write_bytes(b"RIFF")
    (data / "accounts").rename(data / accounts_folder.LEGACY_NAME)                      # a data folder of the old layout
    old = media_home.account_home(data, USER)
    assert old == data / accounts_folder.LEGACY_NAME / saved.relative_to(data / "accounts").parts[0]
    assert (old / "media" / "voices" / USER / "sam_01.wav").read_bytes() == b"RIFF"
    assert accounts_folder.migrate(data) == accounts_folder.MOVED
    assert media_home.account_home(data, USER) == _account(data) == data / "accounts" / old.name
    assert (_account(data) / "media" / "voices" / USER / "sam_01.wav").read_bytes() == b"RIFF"
    assert media_accounts.homes(data) == [_account(data)]                      # the link is never a second home


def test_his_new_voices_go_to_his_account_and_a_voice_moved_to_her_is_found(data):
    from engine.assistant.speech import cloned_voice, voice_store

    mine = voice_store.folder(data, USER)
    assert mine == _account(data) / "media" / "voices" / USER
    hers = persons.folders(data)[PERSON] / "media" / "voices" / USER
    legacy = data / "voices" / USER
    for folder, name in ((mine, "sam_01"), (hers, "iris"), (legacy, "old")):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.wav").write_bytes(b"RIFF")
        (folder / f"{name}.json").write_text(json.dumps({"consent_declared_at": "2026-11-16"}))
    (mine / "sam_01.qwen3tts.wav").write_bytes(b"RIFF clip")                    # an engine's clip: not a voice
    assert set(voice_store.names(data, USER)) == {"sam_01", "iris", "old"}
    assert voice_store.folder_of(data, USER, "iris") == hers
    assert cloned_voice.consented_voices(data, USER) == ["iris", "old", "sam_01"]
    assert cloned_voice.consented_reference(data, USER, "iris") == hers / "iris.wav"
    assert cloned_voice.consented_reference(data, USER, "old") == legacy / "old.wav"


def test_his_watch_cameras_readings_recordings_and_photos_go_to_his_account(data):
    from engine.assistant.speech.recording import RecordingStore
    from engine.domains.everyday.cameras.archive import CameraArchive
    from engine.domains.everyday.garmin.tools.import_tool import copies_dir
    from engine.memory.photo_memories import PhotoMemories

    media = _account(data) / "media"
    assert copies_dir(_settings(data), USER) == media / media_places.GARMIN
    assert copies_dir(_settings(data)) == media / media_places.GARMIN           # the automatic import: the owner's
    snapshot = _as(lambda: CameraArchive(data, USER).media_path("door", "snapshot", "jpg"))
    assert snapshot.is_relative_to(media / media_places.CAMERAS / "door")
    made = RecordingStore(data / "recordings").create(CHAT, USER, 30.0)
    assert (media / media_places.RECORDINGS / CHAT / made["id"]).is_dir()
    saved = _as(lambda: PhotoMemories(data / "memory_photos").save("a" * 32, USER, b"jpeg", {}))
    assert Path(saved["path"]).parent == media / media_places.MEMORY_PHOTOS / USER
    legacy = data / "presence" / "voice"
    assert media_places.user_file(media_places.PRESENCE_VOICE, legacy, "u.json", USER) == \
        media / media_places.PRESENCE_VOICE / "u.json"
    legacy.mkdir(parents=True)
    (legacy / "u.json").write_text("{}")
    assert media_places.user_file(media_places.PRESENCE_VOICE, legacy, "u.json", USER) == legacy / "u.json"


def test_the_restored_head_is_used_from_the_old_place_until_it_is_in_carlegids_media(data, monkeypatch):
    from engine.integrations import avatar_faces, avatar_instance

    monkeypatch.setattr(persons, "MAIN", PERSON)                  # a person's folder exists: the avatar stays CarlEgid's
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=data), integrations={"avatar_photo": {"enabled": True}})
    heads = (data / "CARLEGID_SYSTEM" / "media" / "avatar" / "heads").resolve()
    old = (data / "avatar_photo" / "heads").resolve()
    old.mkdir(parents=True)
    (old / avatar_faces.RESTORED_HEAD).write_bytes(b"head")
    (old / avatar_faces.HEAD_FILE).write_bytes(b"his head")
    assert avatar_instance.folders({}, data)["storage"] == old                   # the avatar app restores it at its start
    assert avatar_faces.head_file(settings) == old / avatar_faces.HEAD_FILE
    heads.mkdir(parents=True)
    for name in (avatar_faces.RESTORED_HEAD, avatar_faces.HEAD_FILE):           # as the migration moves them
        (heads / name).write_bytes((old / name).read_bytes())
        (old / name).unlink()
    assert avatar_instance.folders({}, data)["storage"] == heads
    assert avatar_faces.head_file(settings) == heads / avatar_faces.HEAD_FILE
