"""
Every file in the media folder of the person, or of CarlEgid, who makes it (engine/storage/media_home.py): the owner
of the work running now, a chat's own folders (the one resolver chat_folder, the routes' caches), an artifact, a
user's saved voices, the animated photograph's heads; the access checks and the injection guard know the new places;
records that keep a path of before still find a moved file; another data folder keeps its places of before.
"""

from __future__ import annotations

import contextvars
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import persons
from engine.storage import media_home, media_moves
from engine.storage.chat_spaces import CHAT_SPACE
from engine.storage.temporary_chat import cache_folder, chat_folder

CHAT, OTHER = "d" * 32, "e" * 32
PERSON = "p_one"


@pytest.fixture()
def data(tmp_path):
    before = media_home._data_dir, media_home._lookup
    folder = tmp_path / "data"
    persons.create(folder, persons.Person(PERSON, "main", "Person", "One", "2026-01-01", owner="u1"), "u_1")
    media_home.configure(folder)
    yield folder
    media_home._data_dir, media_home._lookup = before
    media_home._chats.clear()


def _home(data: Path) -> Path:
    return persons.folders(data)[PERSON]


def _as(function, person: str | None = None, space: str | None = None):
    context = contextvars.copy_context()
    context.run(persons.speak_as, person)
    context.run(CHAT_SPACE.set, space)
    return context.run(function)


def test_whose_the_work_running_now_is(data):
    system = data / "CARLEGID_SYSTEM"
    assert _as(lambda: media_home.owner_home(data)) == system                       # nobody speaks: CarlEgid
    assert _as(lambda: media_home.owner_home(data), PERSON) == _home(data)           # her turn or her task
    assert _as(lambda: media_home.owner_home(data), None, f"person:{PERSON}") == _home(data)
    assert _as(lambda: media_home.owner_home(data), PERSON, "carlegid:u1") == system  # CarlEgid's own chat space
    assert _as(lambda: media_home.owner_home(data), "no_such_person") == system       # no folder of her own


def test_a_chats_folders_are_in_its_homes_media_folder(data):
    media_home.use_lookup(lambda chat: PERSON if chat == CHAT else media_home.SYSTEM)
    workspace = chat_folder(data / "workspace", CHAT, "workspace")
    assert workspace == _home(data) / "media" / "workspace" / CHAT                  # workspace.name is still the id
    assert chat_folder(data / "files", OTHER, "files") == data / "CARLEGID_SYSTEM" / "media" / "files" / OTHER
    assert cache_folder(data, CHAT, "midi") == _home(data) / "media" / "cache" / "midi"
    assert chat_folder(data / "checkpoints", CHAT, "checkpoints") == (data / "checkpoints" / CHAT).resolve()


def test_a_chat_stays_where_its_folder_was_first_made(data):
    workspace = _as(lambda: chat_folder(data / "workspace", CHAT, "workspace"), PERSON)
    workspace.mkdir(parents=True)
    media_home._chats.clear()
    assert _as(lambda: chat_folder(data / "workspace", CHAT, "workspace")) == workspace   # CarlEgid working now


def test_another_data_folder_keeps_its_places_of_before(data, tmp_path):
    other = tmp_path / "elsewhere"
    assert chat_folder(other / "workspace", CHAT, "workspace") == (other / "workspace" / CHAT).resolve()
    assert cache_folder(other, CHAT, "midi") == other / "cache" / "midi"


def test_a_deleted_chat_leaves_no_folder_in_any_home_nor_at_the_old_place(data):
    for folder in (_home(data) / "media" / "workspace" / CHAT, data / "CARLEGID_SYSTEM" / "media" / "files" / CHAT,
                   data / "workspace" / CHAT):
        (folder / "outputs").mkdir(parents=True)
        (folder / "outputs" / "x.png").write_bytes(b"x")
    keep = data / "workspace" / OTHER
    keep.mkdir(parents=True)
    media_home.remove_chat(CHAT, data)
    assert not any(path.name == CHAT for path in data.rglob("*")) and keep.is_dir()


def test_an_artifact_goes_to_its_chats_home_and_one_of_before_stays_whole(data):
    from engine.assistant.artifacts.store import ArtifactStore, file_changes
    from engine.storage.database import Database

    media_home.use_lookup(lambda chat: PERSON)
    database = Database(data / "main.db")
    try:
        store = ArtifactStore(database, data / "artifacts")
        made = store.create(None, "Card", file_changes([{"path": "index.html", "content": "<p>hi</p>"}]),
                            conversation_id=CHAT)
        assert store._folder(made["id"]).parent == _home(data) / "media" / "artifacts"
        entry = store.manifest(made["id"], 1)["index.html"]
        assert store.read_blob(made["id"], entry["sha256"], entry["size"]) == b"<p>hi</p>"   # shown as before
        old = data / "artifacts" / ("f" * 32)
        old.mkdir(parents=True)
        assert store._folder("f" * 32) == old                                    # until the migration moves it
    finally:
        database.close()


def test_a_users_voices_in_his_accounts_media_folder_and_old_ones_still_found(data):
    from engine.assistant.speech import voice_store
    from engine.storage import media_accounts

    user = "a1" * 16
    account = media_accounts.home(data, user)
    assert voice_store.folder(data, user) == account / "media" / "voices" / user        # his account's
    assert voice_store.folder(data, None) == data / "CARLEGID_SYSTEM" / "media" / "voices"   # the guest's
    old = data / "voices" / user
    old.mkdir(parents=True)
    (old / "mine.wav").write_bytes(b"RIFF")
    assert voice_store.folder_of(data, user, "mine") == old.resolve()          # one of before: where it is, whole
    assert voice_store.folder(data, user) == account / "media" / "voices" / user        # a new one: his account


def test_the_avatars_heads_are_hers_and_his_and_the_old_place_is_still_read(data, monkeypatch):
    from engine.integrations import avatar_faces, avatar_instance

    monkeypatch.setattr(persons, "MAIN", PERSON)
    hers = avatar_instance.folders({}, data)
    his = avatar_instance.folders({}, data, avatar_faces.CarlEgid)
    assert hers["storage"] == (_home(data) / "media" / "avatar" / "heads").resolve()
    assert his["storage"] == (data / "CARLEGID_SYSTEM" / "media" / "avatar" / "heads").resolve()
    old = data / "avatar_photo" / "heads"
    old.mkdir(parents=True)
    (old / avatar_faces.RESTORED_HEAD).write_bytes(b"head")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=data), integrations={"avatar_photo": {"enabled": True}})
    assert avatar_faces.head_file(settings, avatar_faces.PERSON) == (old / avatar_faces.RESTORED_HEAD).resolve()


def test_the_access_checks_know_the_new_places(data):
    from engine.security.guards.injection_guard import is_external_file
    from engine.tools.framework.access_guard import path_allowed

    media_home.use_lookup(lambda chat: PERSON)
    upload = chat_folder(data / "files", CHAT, "files") / "mail.txt"
    upload.parent.mkdir(parents=True)
    upload.write_text("hello")
    bases = tuple(media_home.chat_bases(data, "files"))
    assert is_external_file(upload, data / "workspace" / CHAT, data / "files", bases)   # an attachment: external
    conversations = SimpleNamespace(get_conversation=lambda chat: {"id": chat} if chat == CHAT else None,
                                    belongs_to=lambda conversation, user: user == "u1")
    paths = SimpleNamespace(files_dir=data / "files", workspace_dir=data / "workspace", data_dir=data)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(paths=paths),
                                                       conversations=conversations), user_id="u1")
    assert path_allowed(upload.resolve(), context)
    context.user_id = "someone else"
    assert not path_allowed(upload.resolve(), context)


def test_a_record_of_before_finds_the_moved_file(data):
    old, new = data / "files" / CHAT / "a.png", _home(data) / "media" / "files" / CHAT / "a.png"
    new.parent.mkdir(parents=True)
    new.write_bytes(b"png")
    assert media_moves.current(str(old)) == str(old)                           # nothing recorded: unchanged
    media_moves.record(data, [(str(old), str(new))])
    assert media_moves.current(str(old)) == str(new)
