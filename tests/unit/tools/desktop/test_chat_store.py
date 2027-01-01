"""
The chat's Desktop chip and mode kept across restarts (engine/tools/desktop/chat_store.py): a few lines in
<data_dir>/desktop_chats.json, private (0600), only the chats that differ from the default (chip off, guide); an
unreadable file or an unknown mode falls back to the default; a "restart" (the memory forgotten) reads it back; the
memory wins over an older file; at most MAX_CHATS lines; the modes are the desktop agent's own.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.tools.desktop import chat_store, modes


@pytest.fixture(autouse=True)
def clean():
    chat_store.forget_all()
    yield
    chat_store.forget_all()


def settings_for(tmp_path):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))


def test_the_chip_and_the_mode_survive_a_restart(tmp_path):
    chat_store.bind(settings_for(tmp_path))
    chat_store.set_on("a", True)
    chat_store.set_mode("a", "background")
    chat_store.set_mode("b", "simulation")
    chat_store.set_on("c", True)
    chat_store.set_on("c", False)                                   # back to the default: no line
    path = tmp_path / chat_store.FILE_NAME
    assert path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text())["chats"] == {"a": {"mode": "background", "on": True},
                                                     "b": {"mode": "simulation", "on": False}}
    chat_store.forget_all()                                          # the restart
    assert not chat_store.on("a") and chat_store.mode("a") == "guide"
    chat_store.bind(settings_for(tmp_path))
    assert chat_store.on("a") and chat_store.mode("a") == "background"
    assert not chat_store.on("b") and chat_store.mode("b") == "simulation"
    assert not chat_store.on("new") and chat_store.mode("new") == "guide"   # a new chat: chip off, guide


def test_a_broken_file_or_an_unknown_mode_falls_back_to_the_default(tmp_path):
    path = tmp_path / chat_store.FILE_NAME
    path.write_text("{not json")
    chat_store.bind(settings_for(tmp_path))
    assert not chat_store.on("a") and chat_store.mode("a") == "guide"
    chat_store.forget_all()
    path.write_text(json.dumps({"version": 9, "chats": {"a": {"on": "yes", "mode": "turbo"}, "": {"on": True},
                                                         "b": ["on"], "c": {"on": True, "mode": "direct"}}}))
    chat_store.bind(settings_for(tmp_path))
    assert not chat_store.on("a") and chat_store.mode("a") == "guide"
    assert not chat_store.on("b") and chat_store.on("c") and chat_store.mode("c") == "direct"
    with pytest.raises(ValueError):
        chat_store.set_mode("c", "turbo")


def test_without_a_data_folder_it_stays_in_memory_and_memory_wins(tmp_path):
    chat_store.bind(SimpleNamespace())                               # a script: nothing written
    chat_store.set_on("a", True)
    assert chat_store.on("a") and not list(tmp_path.iterdir())
    (tmp_path / chat_store.FILE_NAME).write_text(json.dumps({"chats": {"a": {"on": False, "mode": "simulation"}}}))
    chat_store.bind(settings_for(tmp_path))
    assert chat_store.on("a") and chat_store.mode("a") == "guide"    # the newer choice in memory wins


def test_the_oldest_lines_age_out_and_the_modes_are_the_agents(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_store, "MAX_CHATS", 3)
    chat_store.bind(settings_for(tmp_path))
    for name in "abcde":
        chat_store.set_on(name, True)
    saved = json.loads((tmp_path / chat_store.FILE_NAME).read_text())["chats"]
    assert sorted(saved) == ["c", "d", "e"]
    assert chat_store.MODES == modes.MODES and chat_store.DEFAULT_MODE == modes.GUIDE
