"""
Fault injection (b): the disk fills during a chat turn.

The database really fills (PRAGMA max_page_count: SQLite raises "database or disk is full" exactly as on a full
disk), and an output file meets ENOSPC on its write. Every case ends with: what was stored before intact (the chat's
earlier messages, the person's message, the original file), no half-written file, an honest message (the disk is
full, the answer was not saved) and the chat usable again once there is room.
"""

from __future__ import annotations

import errno
import os
import sqlite3

import pytest

from engine.agents.chat import failure_note
from engine.agents.chat.runner import ChatRunner
from engine.core import atomic_write as atomic_write_module
from engine.storage.temporary_chat import chat_folder
from tests.support.fault_turns import (
    conversation_of, messages, of_type, offline_turns, request, run_turn, temp_leftovers,
)
from tests.unit.agents.runs.test_crash_resume import journal_rows, tool_call_chunk

FULL = "the disk is full, so the answer could not be saved"
BIG_ANSWER = "word " * 40_000                 # about 200 kB: needs new database pages


class DatabaseFull:
    """The database file may not grow past its pages now (plus `spare`): SQLite answers SQLITE_FULL."""

    def __init__(self, services, spare: int = 5):
        self.connection = services.database._connection
        self.spare = spare
        self.unlimited = self.connection.execute("PRAGMA max_page_count").fetchone()[0]

    def fill(self) -> None:
        pages = self.connection.execute("PRAGMA page_count").fetchone()[0]
        self.connection.execute(f"PRAGMA max_page_count = {pages + self.spare}")

    def free(self) -> None:
        self.connection.execute(f"PRAGMA max_page_count = {self.unlimited}")


def _chat_with_history(services):
    chat = services.conversations.create_conversation()
    services.conversations.add_message(chat["id"], "user", "What is in the box?")
    services.conversations.add_message(chat["id"], "assistant", "A red ball.", model="m-test")
    return chat["id"]


def _texts(services, conversation_id):
    return [(m["role"], m["content"]) for m in messages(services, conversation_id)]


def test_the_disk_full_reason_is_recognised():
    assert failure_note.disk_full(OSError(errno.ENOSPC, "No space left on device"))
    assert failure_note.disk_full(sqlite3.OperationalError("database or disk is full"))
    wrapped = RuntimeError("store failed")
    wrapped.__cause__ = OSError(errno.ENOSPC, "No space left on device")
    assert failure_note.disk_full(wrapped)
    assert not failure_note.disk_full(OSError(errno.EACCES, "Permission denied"))
    assert not failure_note.disk_full(sqlite3.OperationalError("database is locked"))
    text = failure_note.text(sqlite3.OperationalError("database or disk is full"), "en", False)
    assert text.startswith(f"I could not finish this answer: {FULL}.") and "free some space" in text


def test_the_answer_cannot_be_saved_and_the_chat_says_so(services):
    offline_turns(services, [[{"message": {"content": BIG_ANSWER}, "done": True}],
                             [{"message": {"content": "Short answer."}, "done": True}]])
    conversation_id = _chat_with_history(services)
    runner = ChatRunner(services)
    disk = DatabaseFull(services)
    disk.fill()
    events = run_turn(runner, request("Describe the ball at length", conversation_id=conversation_id))
    assert events[-1]["type"] == "done"
    assert any("database or disk is full" in e["text"] for e in of_type(events, "error"))
    streamed = "".join(e["text"] for e in of_type(events, "token"))
    assert FULL in streamed and "free some space" in streamed            # the person reads why, live
    rows = _texts(services, conversation_id)
    assert rows[:3] == [("user", "What is in the box?"), ("assistant", "A red ball."),
                        ("user", "Describe the ball at length")]           # nothing stored before is lost
    assert all(BIG_ANSWER.strip() not in text for _, text in rows)        # no half-stored answer
    assert journal_rows(services) == []

    disk.free()                                                           # room again: the chat goes on
    after = run_turn(runner, request("Shorter, please", conversation_id=conversation_id))
    assert not of_type(after, "error") and _texts(services, conversation_id)[-1] == ("assistant", "Short answer.")
    assert services.database.query("PRAGMA integrity_check")[0][0] == "ok"


def test_the_persons_message_cannot_be_saved(services):
    """Full before the turn could store the request: an error, no model call, no answer pretending it was heard."""
    scripted = offline_turns(services, [[{"message": {"content": "Done."}, "done": True}]])
    conversation_id = _chat_with_history(services)
    runner = ChatRunner(services)
    disk = DatabaseFull(services, spare=0)
    disk.fill()
    try:
        events = run_turn(runner, request("Remember this: " + BIG_ANSWER, conversation_id=conversation_id))
    finally:
        disk.free()
    assert events[-1]["type"] == "done" and of_type(events, "error")
    assert scripted.calls == []                                           # nothing was asked of the model
    assert _texts(services, conversation_id) == [("user", "What is in the box?"), ("assistant", "A red ball.")]
    assert journal_rows(services) == []


@pytest.fixture()
def full_on_temp_files(monkeypatch):
    """os.fsync of the atomic writer's temporary files fails with ENOSPC; every other fsync runs."""
    real = os.fsync

    def fsync(fd):
        if os.readlink(f"/proc/self/fd/{fd}").endswith(atomic_write_module.TEMP_SUFFIX):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(fd)

    monkeypatch.setattr(atomic_write_module.os, "fsync", fsync)


def test_an_output_file_hits_enospc_and_the_original_is_intact(services, isolated_settings, full_on_temp_files):
    scripted = offline_turns(services, [[tool_call_chunk("read_file", {"path": "keep.txt"})],
                                        [tool_call_chunk("write_file", {"path": "keep.txt", "content": "new\n"})],
                                        [tool_call_chunk("write_file", {"path": "fresh.txt", "content": "x\n"})],
                                        [{"message": {"content": "The disk is full: I could not write."},
                                          "done": True}]],
                             tools=("read_file", "write_file"))
    chat = services.conversations.create_conversation()
    folder = chat_folder(isolated_settings.paths.workspace_dir, chat["id"], "workspace")
    folder.mkdir(parents=True)
    (folder / "keep.txt").write_text("original\n")
    runner = ChatRunner(services)
    events = run_turn(runner, request("Rewrite keep.txt and create fresh.txt", conversation_id=chat["id"]))
    results = {e["call_id"]: e for e in of_type(events, "tool_result")}
    writes = [e for e in results.values() if e["name"] == "write_file"]
    assert len(writes) == 2 and not any(e["ok"] for e in writes)
    assert all("No space left on device" in e["output"] for e in writes)  # the model is told the real cause
    assert (folder / "keep.txt").read_text() == "original\n"            # never truncated, never half-written
    assert not (folder / "fresh.txt").exists() and temp_leftovers(folder) == []
    tool_rows = [m for m in messages(services, chat["id"]) if m["role"] == "tool"]
    assert [m["tool_ok"] for m in tool_rows] == [True, False, False]     # the history says which steps failed
    assert events[-1]["type"] == "done" and len(scripted.calls) == 4
    final = messages(services, chat["id"])[-1]["content"]
    assert "disk is full" in final.lower() or "write_file failed" in final
