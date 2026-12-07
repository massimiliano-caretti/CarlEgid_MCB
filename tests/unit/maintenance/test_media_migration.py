"""
The media migration (engine/maintenance/media_migration) on a fabricated data folder and ComfyUI: every file is
attributed from the evidence (the chats' databases, read from copies; the same content as a chat's file; the prompt
metadata of a PNG; an identity picture; CarlEgid's own test runs), the dry run moves nothing, never plans a file over
another, and --write moves, never overwrites, sends a duplicate's source to the Trash and records every move for the
records that keep the old path.
"""

from __future__ import annotations

import json
import sqlite3
import struct
import zlib
from pathlib import Path

import pytest

from engine.core import persons
from engine.maintenance.media_migration import moves, report
from engine.maintenance.media_migration.__main__ import build_plan, main
from engine.storage import media_home, media_moves

C1, C2, C9 = "a" * 32, "b" * 32, "9" * 32           # the person's chat, CarlEgid's chat, a chat that is gone
ART = "c" * 32
PERSON = "p_one"


def _png(words: str = "", body: bytes = b"") -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    prompt = json.dumps({"6": {"class_type": "CLIPTextEncode", "inputs": {"text": words}}}) if words else ""
    text = chunk(b"tEXt", b"prompt\x00" + prompt.encode()) if prompt else b""
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"\x00" * 13) + text + chunk(b"IDAT", body or b"x") + chunk(b"IEND", b"")


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _database(path: Path, script: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(script)


@pytest.fixture()
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(persons, "_LEGACY", True)        # a legacy profile's folder: storage.legacy_persons on
    data, comfy = tmp_path / "data", tmp_path / "ComfyUI"
    folder = persons.create(data, persons.Person(PERSON, "main", "Person", "One", "2026-01-01", owner="u1"),
                            persons.user_folder_name("u1", "u1"))
    _write(folder / "identity" / "self_image" / "me.png", _png(body=b"her face"))
    _database(data / "chat_history.sqlite3", f"""
        CREATE TABLE users (id TEXT, role TEXT); INSERT INTO users VALUES ('u1', 'admin');
        CREATE TABLE chat_spaces (conversation_id TEXT, space TEXT); INSERT INTO chat_spaces VALUES ('{C2}', 'carlegid:u1');
        CREATE TABLE artifacts (id TEXT, conversation_id TEXT, user_id TEXT);
        INSERT INTO artifacts VALUES ('{ART}', '{C1}', 'u1');""")
    _database(folder / "conversations" / "conversations.sqlite3", f"""
        CREATE TABLE conversations (id TEXT, user_id TEXT); INSERT INTO conversations VALUES ('{C1}', 'u1');
        CREATE TABLE messages (conversation_id TEXT, content TEXT, attachments TEXT, tool_calls TEXT);
        INSERT INTO messages VALUES ('{C1}', 'Image created: /somewhere/song_00001_.mp3', NULL, NULL);
        CREATE TABLE files (conversation_id TEXT, path TEXT, name TEXT);""")
    _write(data / "workspace" / C1 / "outputs" / "image_00001_.png", _png(body=b"bicycle"))
    _write(data / "workspace" / C2 / "outputs" / "chart.png", _png(body=b"chart"))
    _write(data / "workspace" / C9 / "outputs" / "old.png", _png(body=b"old"))
    _write(data / "files" / C1 / "photo.png", _png(body=b"photo"))
    _write(data / "artifacts" / ART / "blobs" / "f", b"blob")
    _write(data / "avatar_photo" / "heads" / "current.npz", b"her head")
    _write(data / "avatar_photo" / "heads" / "carlegid_head.npz", b"his head")
    _write(data / "voices" / "u1" / "mine.wav", b"RIFF voice")
    _write(data / "test_runs" / "music_i76" / "a.mp3", b"ID3 trial")
    _write(data / "plugins" / "kit" / "icon.png", _png(body=b"icon"))                         # a feature's own: listed
    _write(comfy / "output" / "chatbot_llm" / "image_00001_.png", _png(body=b"bicycle"))      # a download's copy
    _write(comfy / "output" / "carlegid_check_00001_.png", _png("a red cube", b"cube"))
    _write(comfy / "output" / "carlegid_check_00002_.png", _png("Person One on a beach", b"beach"))
    _write(comfy / "output" / "chatbot_llm" / "song_00001_.mp3", b"ID3 song")                 # named in her chat
    _write(comfy / "input" / "ref.png", _png(body=b"her face"))
    _write(comfy / "output" / "mystery.png", _png(body=b"who"))
    before = media_home._data_dir, media_home._lookup
    yield data, comfy, folder
    media_home._data_dir, media_home._lookup = before


def _find(entries, tail: str):
    found = [item for item in entries if item.old.endswith(tail)]
    assert len(found) == 1, (tail, [item.old for item in entries])
    return found[0]


def test_the_dry_run_attributes_every_file_and_moves_nothing(tree, tmp_path):
    data, comfy, folder = tree
    before = sorted(path for path in tmp_path.rglob("*") if path.is_file())
    entries, problems = build_plan(data, comfy, scratch=tmp_path / "scratch")
    assert problems == []
    mine, system = folder / "media", data / "CARLEGID_SYSTEM" / "media"
    expect = {
        f"workspace/{C1}/outputs/image_00001_.png": (f"person:{PERSON}", mine / "workspace" / C1 / "outputs" / "image_00001_.png"),
        f"workspace/{C2}/outputs/chart.png": ("system", system / "workspace" / C2 / "outputs" / "chart.png"),
        f"workspace/{C9}/outputs/old.png": ("unattributed", system / "unattributed" / "workspace" / C9 / "outputs" / "old.png"),
        f"files/{C1}/photo.png": (f"person:{PERSON}", mine / "files" / C1 / "photo.png"),
        f"artifacts/{ART}/blobs/f": (f"person:{PERSON}", mine / "artifacts" / ART / "blobs" / "f"),
        "heads/current.npz": (f"person:{PERSON}", mine / "avatar" / "heads" / "current.npz"),
        "heads/carlegid_head.npz": ("system", system / "avatar" / "heads" / "carlegid_head.npz"),
        "voices/u1/mine.wav": ("account:u1", data / "Synthetic_Person" / "u1_u1" / "media" / "voices" / "u1" / "mine.wav"),
        "music_i76/a.mp3": ("system", system / "test_runs" / "music_i76" / "a.mp3"),
        "kit/icon.png": ("unattributed", system / "unattributed" / "stray" / "plugins" / "plugins" / "kit" / "icon.png"),
        "chatbot_llm/image_00001_.png": (f"person:{PERSON}", mine / "comfyui" / "output" / "chatbot_llm" / "image_00001_.png"),
        "carlegid_check_00001_.png": ("system", system / "comfyui" / "output" / "carlegid_check_00001_.png"),
        "carlegid_check_00002_.png": (f"person:{PERSON}", mine / "comfyui" / "output" / "carlegid_check_00002_.png"),
        "chatbot_llm/song_00001_.mp3": (f"person:{PERSON}", mine / "comfyui" / "output" / "chatbot_llm" / "song_00001_.mp3"),
        "input/ref.png": (f"person:{PERSON}", mine / "comfyui" / "input" / "ref.png"),
        "output/mystery.png": ("unattributed", system / "unattributed" / "comfyui" / "output" / "mystery.png"),
    }
    for tail, (owner, new) in expect.items():
        item = _find(entries, tail)
        assert (item.owner, Path(item.new)) == (owner, new), (tail, item)
        assert item.size == Path(item.old).stat().st_size and len(item.sha256) == 64
    assert _find(entries, "music_i76/a.mp3").action == "move"               # CarlEgid's own test run: its media
    assert _find(entries, "kit/icon.png").action == "listed"                # its feature still reads it there
    assert sorted(path for path in tmp_path.rglob("*") if path.is_file() and "scratch" not in path.parts) == before
    assert not mine.exists() and not system.exists()                          # nothing moved, nothing made
    as_json, as_md = report.write(tmp_path / "out" / "dryrun", entries, problems, data, comfy)
    manifest = json.loads(as_json.read_text())
    assert manifest["unattributed"] == 3 and len(manifest["entries"]) == len(entries)
    text = as_md.read_text()
    assert "## Person One" in text and "## CarlEgid (system)" in text and "## unattributed" in text


def test_a_taken_destination_is_never_planned_over(tree, tmp_path):
    data, comfy, folder = tree
    target = folder / "media" / "workspace" / C1 / "outputs"
    _write(target / "image_00001_.png", b"another picture")                  # another content: a free name
    _write(folder / "media" / "files" / C1 / "photo.png", _png(body=b"photo"))  # the same content: a duplicate
    entries, _ = build_plan(data, comfy, scratch=tmp_path / "scratch")
    assert Path(_find(entries, f"workspace/{C1}/outputs/image_00001_.png").new).name == "image_00001___2.png"
    assert _find(entries, f"files/{C1}/photo.png").action == "duplicate"
    assert len({item.new for item in entries if item.action != "duplicate"}) == \
        len([item for item in entries if item.action != "duplicate"])         # two files never to one place


def test_write_moves_never_overwrites_and_records_the_old_paths(tree, tmp_path):
    data, comfy, folder = tree
    _write(folder / "media" / "files" / C1 / "photo.png", _png(body=b"photo"))
    entries, _ = build_plan(data, comfy, scratch=tmp_path / "scratch")
    taken = _find(entries, "carlegid_check_00001_.png")
    _write(Path(taken.new), b"appeared after the plan")                       # never overwritten
    results = moves.write(entries, data)
    assert taken.old in results["skipped: the destination exists (never overwritten; plan again)"]
    assert Path(taken.new).read_bytes() == b"appeared after the plan" and Path(taken.old).is_file()
    moved = _find(entries, f"workspace/{C1}/outputs/image_00001_.png")
    assert not Path(moved.old).exists() and Path(moved.new).is_file()
    duplicate = _find(entries, f"files/{C1}/photo.png")
    assert results["duplicate"] == [duplicate.old] and not Path(duplicate.old).exists()
    assert any((data / "trash").rglob("photo.png"))                           # the duplicate's source: in the Trash
    assert Path(_find(entries, "kit/icon.png").old).is_file()                 # listed: never touched
    media_home.configure(data)
    assert media_moves.current(moved.old) == moved.new                        # a record of before still finds it


def test_the_command_writes_the_list_and_moves_nothing(tree, tmp_path, capsys):
    data, comfy, _folder = tree
    assert main(["--dry-run", "--data-dir", str(data), "--comfyui", str(comfy), "--out", str(tmp_path / "list"),
                 "--scratch", str(tmp_path / "scratch")]) == 0
    assert (tmp_path / "list.md").is_file() and (tmp_path / "list.json").is_file()
    assert (data / "workspace" / C1 / "outputs" / "image_00001_.png").is_file()
