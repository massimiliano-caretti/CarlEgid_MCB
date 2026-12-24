"""
The media migration's second pass (engine/maintenance/media_migration/sources.py PLACES): the features' own folders
of before (camera clips, FIT copies, meeting recordings, photo memories, wallpapers, bench copies), CarlEgid's
proposals and the media of its test runs, the slice viewer's and the Piper voices' caches, each planned to the same
feature's folder in the right home, with its evidence; the features' records next to them (a camera's list, a test
run's JSON) are never planned, and the dry run moves nothing.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from engine.core import accounts_folder, persons
from engine.maintenance.media_migration.__main__ import build_plan
from engine.storage import media_home
from tests.support.legacy_cards import write_card

C1 = "a" * 32
REC, TOKEN = "e" * 32, "f" * 32
PERSON = "p_one"


def _write(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def _database(path: Path, script: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(script)


@pytest.fixture()
def tree(tmp_path):
    data = tmp_path / "data"
    folder = write_card(data, persons.Person(PERSON, "main", "Person", "One", "2026-01-01", owner="u1"),
                        accounts_folder.user_folder_name("u1", "u1"))
    _database(data / "chat_history.sqlite3", "CREATE TABLE users (id TEXT, role TEXT); "
                                             "INSERT INTO users VALUES ('u1', 'admin');")
    _database(folder / "conversations" / "conversations.sqlite3", f"""
        CREATE TABLE conversations (id TEXT, user_id TEXT); INSERT INTO conversations VALUES ('{C1}', 'u1');
        CREATE TABLE messages (conversation_id TEXT, content TEXT, attachments TEXT, tool_calls TEXT);
        INSERT INTO messages VALUES ('{C1}', 'Snapshot: 101010_snapshot.jpg', NULL, NULL);""")
    _write(data / "cameras" / "cameras.json", "{}")                                     # the feature's record
    _write(data / "cameras" / "archive" / "media" / "door" / "2026-01-01" / "101010_snapshot.jpg", b"door")
    _write(data / "cameras" / "archive" / "media" / "door" / "2026-01-01" / "111111_motion.jpg", b"motion")
    _write(data / "garmin" / "files" / "Activity" / "run.fit", b"fit")
    _write(data / "presence" / "voice" / "u1.json", '{"samples": []}')
    _write(data / "presence" / "state.json", "{}")                                     # the feature's record
    _write(data / "recordings" / C1 / REC / "chunk_00000.webm", b"webm")
    _write(data / "recordings" / C1 / REC / "transcript.md", "words")
    _write(data / "memory_photos" / "u1" / ("b" * 32 + ".jpg"), b"keys")
    _write(data / "memory_photos" / "guest" / ("c" * 32 + ".jpg"), b"guest")
    _write(data / "appearance" / "pictures" / "u1.png", b"wall")
    _write(data / "appearance" / "u1.json", "{}")                                       # the feature's record
    _write(data / "electronics" / "projects" / "owner" / "Amp" / "v1_board.pdf", b"pdf")
    _write(data / "proposals" / "8e" / "after.png", b"shot")
    _write(data / "proposals" / "8e" / "notes.md", "draft")
    _write(data / "test_runs" / "music" / "song.mp3", b"ID3")
    _write(data / "test_runs" / "music" / "summary.json", "{}")                         # read by its feature
    _write(data / "cache" / "piper_aligned" / "voice-123.onnx", b"onnx")
    _write(data / "cache" / "medimaging" / f"{TOKEN}.npy", b"voxels")
    _write(data / "cache" / "medimaging" / f"{TOKEN}.json", json.dumps({"conversation_id": C1}))
    before = media_home._data_dir, media_home._lookup
    yield data, folder
    media_home._data_dir, media_home._lookup = before


def test_every_place_of_before_is_planned_to_its_home(tree, tmp_path):
    data, folder = tree
    files_before = sorted(path for path in tmp_path.rglob("*") if path.is_file())
    entries, problems = build_plan(data, None, scratch=tmp_path / "scratch")
    assert problems == []
    mine, system = folder / "media", data / "CARLEGID_SYSTEM" / "media"
    his = folder.parent / "media"                                               # the account's own (u1, the admin)
    planned = {Path(item.old).relative_to(data).as_posix(): item for item in entries}
    expect = {
        "cameras/archive/media/door/2026-01-01/101010_snapshot.jpg":
            ("account:u1", his / "camera_archive" / "door" / "2026-01-01" / "101010_snapshot.jpg"),
        "cameras/archive/media/door/2026-01-01/111111_motion.jpg":
            ("account:u1", his / "camera_archive" / "door" / "2026-01-01" / "111111_motion.jpg"),
        "garmin/files/Activity/run.fit": ("account:u1", his / "garmin" / "Activity" / "run.fit"),
        "presence/voice/u1.json": ("account:u1", his / "presence_voice" / "u1.json"),
        f"recordings/{C1}/{REC}/chunk_00000.webm":
            ("account:u1", his / "meeting_recordings" / C1 / REC / "chunk_00000.webm"),
        f"recordings/{C1}/{REC}/transcript.md":
            ("account:u1", his / "meeting_recordings" / C1 / REC / "transcript.md"),
        f"memory_photos/u1/{'b' * 32}.jpg": ("account:u1", his / "memory_photos" / "u1" / f"{'b' * 32}.jpg"),
        f"memory_photos/guest/{'c' * 32}.jpg": ("system", system / "memory_photos" / "guest" / f"{'c' * 32}.jpg"),
        "appearance/pictures/u1.png": ("account:u1", his / "appearance" / "u1.png"),
        "electronics/projects/owner/Amp/v1_board.pdf":
            ("account:u1", his / "electronics" / "owner" / "Amp" / "v1_board.pdf"),
        "proposals/8e/after.png": ("system", system / "proposals" / "8e" / "after.png"),
        "proposals/8e/notes.md": ("system", system / "proposals" / "8e" / "notes.md"),
        "test_runs/music/song.mp3": ("system", system / "test_runs" / "music" / "song.mp3"),
        "cache/piper_aligned/voice-123.onnx": ("system", system / "cache" / "piper_aligned" / "voice-123.onnx"),
        f"cache/medimaging/{TOKEN}.npy": (f"person:{PERSON}", mine / "cache" / "medimaging" / f"{TOKEN}.npy"),
        f"cache/medimaging/{TOKEN}.json": (f"person:{PERSON}", mine / "cache" / "medimaging" / f"{TOKEN}.json"),
    }
    assert set(planned) == set(expect), sorted(set(planned) ^ set(expect))   # the records are never planned
    for old, (owner, new) in expect.items():
        assert (planned[old].owner, Path(planned[old].new), planned[old].action) == (owner, new, "move"), old
    assert sorted(path for path in tmp_path.rglob("*") if path.is_file() and "scratch" not in path.parts) == files_before
    assert not mine.exists() and not system.exists() and not his.exists()     # nothing moved, nothing made
