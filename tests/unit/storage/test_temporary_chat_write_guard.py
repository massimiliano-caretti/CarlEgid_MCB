"""
engine/storage/temporary_chat/write_guard.py: the audit hook's decisions, called directly (the hook itself is never
installed here: it would stay for the whole test process). A fake temporary chat with its own data and temp folders.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from engine.storage.temporary_chat import manifest, registry, write_guard


@pytest.fixture
def chat(tmp_path, monkeypatch):
    data, system_temp = tmp_path / "data", tmp_path / "systmp"
    root = data / "TEMPORARY_CHAT" / "c1"
    for folder in (root / "tmp", system_temp):
        folder.mkdir(parents=True)
    layout = SimpleNamespace(root=root, tmp_dir=root / "tmp", conversation_id="c1")
    monkeypatch.setattr(write_guard.scope, "current", lambda: layout)
    monkeypatch.setattr(registry, "data_dir", lambda: data)
    monkeypatch.setattr(write_guard, "_original_gettempdir", lambda: str(system_temp))
    monkeypatch.setattr(write_guard.temporary_scope, "projects", lambda: ())
    monkeypatch.setattr(write_guard, "_told", set())
    return SimpleNamespace(layout=layout, data=data, temp=system_temp, root=root, outside=tmp_path / "home")


def test_the_temporary_folder_is_the_chat_s_while_it_runs(chat, monkeypatch):
    assert write_guard._scoped_gettempdir() == str(chat.layout.tmp_dir)
    assert write_guard.system_temp_dir() == str(chat.temp)
    monkeypatch.setattr(write_guard.scope, "current", lambda: None)
    assert write_guard._scoped_gettempdir() == str(chat.temp)


def test_what_is_refused_and_what_is_not(chat, monkeypatch):
    assert write_guard.refused(str(chat.data / "memory.json"), chat.root)
    assert write_guard.refused(str(chat.temp / "x.txt"), chat.root)
    assert write_guard.refused(str(manifest.own_part(chat.root) / "record"), chat.root)
    assert not write_guard.refused(str(chat.root / "notes.txt"), chat.root)
    assert not write_guard.refused(str(chat.outside / "project" / "a.py"), chat.root)
    project = chat.temp / "project"
    monkeypatch.setattr(write_guard.temporary_scope, "projects", lambda: (str(project), str(chat.temp)))
    assert not write_guard.refused(str(project / "a.py"), chat.root)          # an open project inside the temp folder
    assert write_guard.refused(str(chat.temp / "other.py"), chat.root)


def test_the_paths_each_event_writes():
    targets = write_guard._targets
    assert targets("open", ("a.txt", "w", 0)) == ["a.txt"]
    assert targets("open", ("a.txt", "r", 0)) == []
    assert targets("open", ("a.txt", None, os.O_WRONLY | os.O_CREAT)) == ["a.txt"]
    assert targets("open", (3, "w", 0)) == []                                  # a descriptor
    assert targets("os.mkdir", ("/surely/not/there", 0o777, -1)) == ["/surely/not/there"]
    assert targets("os.mkdir", ("/", 0o777, -1)) == []                           # already there
    assert targets("os.rename", ("a", "b", -1, -1)) == ["a", "b"]
    assert targets("shutil.copyfile", ("a", "b")) == ["b"] and targets("os.truncate", ("a", 0)) == ["a"]
    assert targets("sqlite3.connect", ("/surely/not/there.db",)) == ["/surely/not/there.db"]
    assert targets("sqlite3.connect", (":memory:",)) == [] and targets("sqlite3.connect", ("file:x?mode=ro",)) == []
    assert targets("os.chmod", ("a",)) == []
    assert write_guard._text(None) == "" and write_guard._text(b"a/b") == "a/b" and write_guard._text(object()) == ""


def test_the_hook_refuses_a_write_outside_the_chat_and_notes_what_it_makes(chat, caplog):
    write_guard._audit("open", (str(chat.outside / "made.txt"), "w", 0))         # allowed, remembered for the end
    assert str(chat.outside / "made.txt") in manifest.paths(chat.root)
    write_guard._audit("open", (str(chat.root / "own.txt"), "w", 0))             # its own folder: not noted
    assert str(chat.root / "own.txt") not in manifest.paths(chat.root)
    caplog.set_level("INFO", logger=write_guard.logger.name)
    for _ in range(2):
        with pytest.raises(PermissionError):
            write_guard._audit("open", (str(chat.data / "memory.json"), "a", 0))
    assert sum("was refused" in record.message for record in caplog.records) == 1      # told once
    write_guard._audit("open", (str(chat.data / "memory.json"), "r", 0))         # reads are never refused
    write_guard._audit("os.listdir", (str(chat.data),))                          # not watched


def test_removals_are_refused_only_in_the_chat_s_own_part(chat):
    own = manifest.own_part(chat.root)
    with pytest.raises(PermissionError):
        write_guard._audit("os.remove", (str(own / "record"), -1))
    with pytest.raises(PermissionError):
        write_guard._audit("shutil.rmtree", (str(chat.root),))                  # a folder holding it
    write_guard._audit("os.remove", (str(chat.data / "old.json"), -1))
    write_guard._audit("os.remove", ())


def test_trusted_bookkeeping_and_ordinary_chats_pass(chat, monkeypatch):
    with write_guard.trusted():
        write_guard._audit("open", (str(chat.data / "memory.json"), "w", 0))
    monkeypatch.setattr(write_guard.scope, "current", lambda: None)
    write_guard._audit("open", (str(chat.data / "memory.json"), "w", 0))


def test_the_told_paths_are_bounded(chat, monkeypatch):
    monkeypatch.setattr(write_guard, "_told", {("c0", str(index)) for index in range(1001)})
    write_guard._tell("c1", "/a")
    assert write_guard._told == {("c1", "/a")}
