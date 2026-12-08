"""
Each user's engine choice per model (engine/llm/engines/preferences.py): auto by default and never stored, one record
per user, the migration of the older shapes automatic and idempotent (written back once), a newer version's file read
but never rewritten, an unreadable file left alone (everyone on auto).
"""

from __future__ import annotations

import json

import pytest

from engine.llm.engines import preferences
from engine.llm.engines.preferences import LOCAL_USER, VERSION, EnginePreferences, migrate


def stored(tmp_path) -> dict:
    return json.loads((tmp_path / preferences.FILE_NAME).read_text(encoding="utf-8"))


def test_auto_by_default_and_never_stored(tmp_path):
    prefs = EnginePreferences(tmp_path)
    assert prefs.get(None, "qwen3.5:9b") == "auto" and prefs.choices("u1") == {}
    assert not (tmp_path / preferences.FILE_NAME).exists()          # nothing chosen: no file at all
    prefs.set(None, "qwen3.5:9b", "llamacpp")
    prefs.set("u1", "qwen3.5:9b", "ollama")
    assert prefs.get(None, "qwen3.5:9b") == "llamacpp" and prefs.get("u1", "qwen3.5:9b") == "ollama"
    assert stored(tmp_path) == {"version": VERSION, "users": {LOCAL_USER: {"qwen3.5:9b": "llamacpp"},
                                                              "u1": {"qwen3.5:9b": "ollama"}}}
    prefs.set("u1", "qwen3.5:9b", "auto")
    assert prefs.get("u1", "qwen3.5:9b") == "auto" and "u1" not in stored(tmp_path)["users"]


def test_unknown_engines_and_names_are_refused(tmp_path):
    prefs = EnginePreferences(tmp_path)
    with pytest.raises(ValueError):
        prefs.set(None, "m", "tensorrt")
    with pytest.raises(ValueError):
        prefs.set(None, "", "ollama")
    assert prefs.get(None, "m") == "auto"


def test_another_process_writing_the_file_is_seen(tmp_path):
    prefs = EnginePreferences(tmp_path)
    prefs.set(None, "a", "colibri")
    other = EnginePreferences(tmp_path)
    other.set(None, "b", "vllm")
    assert prefs.get(None, "b") == "vllm" and prefs.get(None, "a") == "colibri"


def test_the_flat_shape_becomes_the_local_owners_and_is_written_back_once(tmp_path):
    path = tmp_path / preferences.FILE_NAME
    path.write_text(json.dumps({"qwen3.5:9b": "llamacpp", "bad": "tensorrt", "x": "auto"}), encoding="utf-8")
    prefs = EnginePreferences(tmp_path)
    assert prefs.get(None, "qwen3.5:9b") == "llamacpp" and prefs.get(None, "bad") == "auto"
    assert stored(tmp_path) == {"version": VERSION, "users": {LOCAL_USER: {"qwen3.5:9b": "llamacpp"}}}
    written = path.stat().st_mtime_ns
    assert EnginePreferences(tmp_path).get(None, "qwen3.5:9b") == "llamacpp"
    assert path.stat().st_mtime_ns == written                       # migrated once: the second read writes nothing


@pytest.mark.parametrize("raw", [
    {"qwen": "ollama"},
    {"users": {"u1": {"qwen": "colibri", "y": 3}, "u2": {}}, "keep_me": [1]},
    {"version": 1, "users": {"u1": {"qwen": "vllm"}}},
    {"version": 1, "users": "broken"},
    None,
    [1, 2],
])
def test_the_migration_is_idempotent(raw):
    once, _ = migrate(raw)
    twice, changed = migrate(once)
    assert twice == once and not changed and once["version"] == VERSION
    if isinstance(raw, dict) and "keep_me" in raw:
        assert once["keep_me"] == [1] and once["users"] == {"u1": {"qwen": "colibri"}}


def test_a_newer_version_is_read_and_never_rewritten(tmp_path):
    path = tmp_path / preferences.FILE_NAME
    newer = {"version": VERSION + 1, "users": {LOCAL_USER: {"m": "vllm", "n": "future-engine"}}, "calibration": {}}
    path.write_text(json.dumps(newer), encoding="utf-8")
    prefs = EnginePreferences(tmp_path)
    assert prefs.get(None, "m") == "vllm" and prefs.get(None, "n") == "auto"
    with pytest.raises(ValueError):
        prefs.set(None, "m", "ollama")
    assert json.loads(path.read_text(encoding="utf-8")) == newer


def test_an_unreadable_file_is_everyone_on_auto_and_left_alone(tmp_path):
    path = tmp_path / preferences.FILE_NAME
    path.write_text("{not json", encoding="utf-8")
    assert EnginePreferences(tmp_path).get(None, "m") == "auto"
    assert path.read_text(encoding="utf-8") == "{not json"


def test_user_keys_are_safe_file_content():
    assert preferences.user_key(None) == LOCAL_USER
    assert preferences.user_key("a/b c") == "a_b_c" and preferences.user_key("id-1") == "id-1"
