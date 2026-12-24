"""
The features that kept their files in a folder of their own under data/ now write them into the media folder of the
person who makes them, of the user account whose own they are (the camera clips, the watches' FIT copies, the meeting
recordings, the photo memories, the wallpapers, the bench copies, the trained voices), or of CarlEgid (its patched
Piper voices; engine/storage/media_places.py), the slice viewer's cache in its chat's home. A file of before is still read at its place; another data folder keeps
the places of before; data/workspace and data/files are no longer made at start.
"""

from __future__ import annotations

import contextvars
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import accounts_folder, persons
from engine.storage import media_home, media_moves, media_places
from tests.support.legacy_cards import write_card

CHAT = "d" * 32
PERSON = "p_one"


@pytest.fixture()
def data(tmp_path):
    before = media_home._data_dir, media_home._lookup
    folder = tmp_path / "data"
    write_card(folder, persons.Person(PERSON, "main", "Person", "One", "2026-01-01", owner="u1"),
               accounts_folder.user_folder_name("sam", "u1"))
    media_home.configure(folder)
    yield folder
    media_home._data_dir, media_home._lookup = before
    media_home._chats.clear()


def _settings(data: Path):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=data), safety=None)


def _her(data: Path) -> Path:
    return persons.folders(data)[PERSON] / "media"


def _his(data: Path) -> Path:
    """The account's own media (engine/storage/media_accounts.py): the folder of his persons."""
    return accounts_folder.root(data) / accounts_folder.user_folder_name("sam", "u1") / "media"


def _system(data: Path) -> Path:
    return data / "CARLEGID_SYSTEM" / "media"


def _as(function, person: str | None = PERSON):
    context = contextvars.copy_context()
    context.run(persons.speak_as, person)
    return context.run(function)


def test_the_places_resolver(data, tmp_path):
    legacy = data / "feature"
    assert _as(lambda: media_places.new("feature", legacy)) == _her(data) / "feature"
    assert _as(lambda: media_places.new("feature", legacy), None) == _system(data) / "feature"
    assert media_places.new("feature", legacy, home=data / "CARLEGID_SYSTEM") == _system(data) / "feature"
    assert media_places.every("feature", legacy)[-1] == legacy and len(media_places.every("feature", legacy)) == 4
    (legacy / "old.bin").parent.mkdir(parents=True)
    (legacy / "old.bin").write_bytes(b"x")
    assert media_places.find("feature", legacy, "old.bin") == legacy
    assert media_places.user_home("u1") == _his(data).parent                    # his account's folder
    assert media_places.user_home(None) == data / "CARLEGID_SYSTEM"
    elsewhere = tmp_path / "other" / "feature"                                 # another data folder: as before
    assert media_places.new("feature", elsewhere) == elsewhere and media_places.every("feature", elsewhere) == [elsewhere]


def test_camera_files_go_to_her_media_and_old_ones_are_found(data):
    from engine.domains.everyday.cameras.archive import CameraArchive

    archive = CameraArchive(data, "u1")                                          # his cameras: his account
    path = _as(lambda: archive.media_path("door", "snapshot", "jpg"))
    assert path.is_relative_to(_his(data) / media_places.CAMERAS / "door")
    old = data / "cameras" / "archive" / "media" / "door" / "2026-01-01" / "000000_snapshot.jpg"
    moved = _his(data) / media_places.CAMERAS / "door" / "2026-01-01" / "000000_snapshot.jpg"
    moved.parent.mkdir(parents=True)
    moved.write_bytes(b"jpeg")
    media_moves.record(data, [(str(old), str(moved))])
    archive.add("door", "snapshot", [old])
    assert archive.items()[0].files == [str(moved)]                          # a moved file: where it is now
    assert not (data / "cameras" / "archive" / "media").exists()


def test_the_watch_copies_go_to_the_importer(data):
    from engine.domains.everyday.garmin.tools.import_tool import copies_dir

    assert _as(lambda: copies_dir(_settings(data), "u1")) == _his(data) / media_places.GARMIN
    assert copies_dir(_settings(data)) == _system(data) / media_places.GARMIN   # no owner account known: CarlEgid's


def test_a_recording_lives_in_its_chats_home_and_one_of_before_stays_whole(data):
    from engine.assistant.speech.recording import RecordingStore

    media_home.use_lookup(lambda chat: PERSON)
    store = RecordingStore(data / "recordings")
    made = store.create(CHAT, "u1", 30.0)
    assert store.chunk_path(made, 0).parent == _his(data) / media_places.RECORDINGS / CHAT / made["id"]
    old_id = "f" * 32
    legacy = data / "recordings" / CHAT / old_id
    legacy.mkdir(parents=True)
    (legacy / "meta.json").write_text(f'{{"id": "{old_id}", "conversation_id": "{CHAT}", "created_at": "1"}}')
    assert store.get(old_id)["id"] == old_id
    assert store.chunk_path(store.get(old_id), 1).parent == legacy           # never split between two places
    assert {item["id"] for item in store.list_for_conversation(CHAT)} == {made["id"], old_id}


def test_a_photo_memory_goes_to_her_media_and_one_of_before_is_read(data):
    from engine.memory.photo_memories import PhotoMemories

    store = PhotoMemories(data / "memory_photos")
    memory, old = "a" * 32, "b" * 32
    saved = _as(lambda: store.save(memory, "u1", b"jpeg", {}))
    assert Path(saved["path"]) == _his(data) / media_places.MEMORY_PHOTOS / "u1" / f"{memory}.jpg"
    legacy = data / "memory_photos" / "u1"
    legacy.mkdir(parents=True)
    (legacy / f"{old}.jpg").write_bytes(b"old")
    assert store.get(old, "u1")["path"] == str(legacy / f"{old}.jpg")
    assert store.memory_ids("u1") == {memory, old}
    assert store.remove(old, "u1") and not (legacy / f"{old}.jpg").exists()


def test_a_wallpaper_goes_to_his_persons_media(data):
    from engine.storage import user_appearance

    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    legacy = data / "appearance" / "pictures" / "u1.jpg"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"\xff\xd8\xff old")
    assert user_appearance.picture(_settings(data), "u1")[0] == legacy        # one of before is still shown
    user_appearance.save_picture(_settings(data), "u1", png)
    assert user_appearance.picture(_settings(data), "u1")[0] == _his(data) / media_places.APPEARANCE / "u1.png"
    assert not legacy.exists()                                                 # the one before: in the Trash
    user_appearance.save_picture(_settings(data), None, png)
    assert (_system(data) / media_places.APPEARANCE / "guest.png").is_file()   # the guest's: CarlEgid's


def test_the_slice_viewer_caches_in_its_chats_home(data):
    np = pytest.importorskip("numpy")
    from engine.formats.medical_imaging import viewer

    media_home.use_lookup(lambda chat: PERSON)
    fields = viewer.store(_settings(data), CHAT, "scan", frames=np.zeros((2, 4, 4), dtype=np.uint8))
    assert (_her(data) / media_places.MEDIMAGING / f"{fields['token']}.npy").is_file()
    assert viewer.load_meta(_settings(data), fields["token"])["token"] == fields["token"]
    assert not (data / "cache").exists()


def test_a_bench_copy_goes_to_her_media(data, tmp_path):
    from engine.domains.engineering.electronics import bench

    path = bench.path_for(data, "u1")
    bench.new_project(path, {"name": "Amp"})
    source = tmp_path / "board.kicad_pcb"
    source.write_text("pcb")
    entry = _as(lambda: bench.add_entry(path, "Amp", {"kind": "version"}, data, "u1", source))
    assert Path(entry["copy"]).parent == _his(data) / media_places.ELECTRONICS / "u1" / "Amp"
    assert not (data / "electronics" / "projects").exists()


def test_a_trained_voice_joins_the_users_saved_voices(data):
    from engine.domains.science.mlresearch.training.kinds.adoption import voices_store

    assert voices_store(_settings(data), "u1") == _his(data) / "voices" / "u1" / "trained"


def test_the_patched_piper_voices_of_before_are_still_used(tmp_path, monkeypatch):
    from engine.assistant.speech import piper_alignment

    model = tmp_path / "voice.onnx"
    model.write_bytes(b"onnx")
    stat = model.stat()
    key = hashlib.sha1(f"{model.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()[:12]
    legacy = tmp_path / "cache" / "piper_aligned"
    legacy.mkdir(parents=True)
    (legacy / f"voice-{key}.onnx").write_bytes(b"patched")
    (legacy / f"voice-{key}.onnx.json").write_text("{}")
    monkeypatch.setattr(piper_alignment, "_patch_module", lambda: None)      # nothing could be made now
    new = tmp_path / "CARLEGID_SYSTEM" / "media" / "cache" / "piper_aligned"
    assert piper_alignment.aligned_copy(model, new, tmp_path / "python") is None
    assert piper_alignment.aligned_copy(model, new, tmp_path / "python", legacy_dir=legacy) == legacy / f"voice-{key}.onnx"


def test_the_chats_folders_of_before_are_no_longer_made(tmp_path):
    from engine.core.settings import Settings

    data = tmp_path / "data"
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=data, files_dir=data / "files",
                                                     workspace_dir=data / "workspace"))
    Settings.ensure_directories(settings)
    assert settings.paths.data_dir.is_dir()
    assert not (tmp_path / "data" / "workspace").exists() and not (tmp_path / "data" / "files").exists()


def test_a_forks_free_space_is_read_without_making_its_folder(tmp_path):
    from engine.storage import fork_files

    missing = tmp_path / "data" / "files"
    assert fork_files._free_bytes(missing) > 0 and not missing.exists()
