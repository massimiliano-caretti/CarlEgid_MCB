"""
Fault injection in the SQLite layer (engine/storage/database.py + the ConversationStore, T14 / AR-25).

The store's connection is wrapped so that "disk I/O error", "database or disk is full" and "database is locked"
(sqlite3.OperationalError) are raised at seeded random points: any execute / executemany of a write or of the read
that follows it, or the commit. A random sequence of store operations (create, add / re-save a message, update,
feedback, attachments, truncate, fork, delete, list) runs under it. Properties, checked after every operation through
a SECOND connection (what is really committed):
  - an operation either works or raises the honest sqlite3 error (never another exception, never a silent loss);
  - a failed operation whose commit did not happen leaves the committed rows exactly as they were (atomic);
  - the connection is never left inside a transaction;
  - the store's cached messages always equal the committed rows (regression: a fault in the read after a committed
    write skipped the cache update, and list_messages kept serving the chat without the saved message);
  - at the end the file passes PRAGMA integrity_check and the store works normally.
Seed: CARLEGID_FUZZ_SEED (tests/support/fuzz_seed.py); the failure message names it.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database
from tests.support.fuzz_seed import cases, fuzz_rng, seed_note

NAME = "sqlite_faults"
FAULTS = ("disk I/O error", "database or disk is full", "database is locked")


class _FaultyConnection:
    """The real connection with faults raised before execute / executemany / commit, at a seeded rate."""

    def __init__(self, real: sqlite3.Connection, rng):
        self._real, self._rng = real, rng
        self.rate = 0.0
        self.committed = False                 # a real commit succeeded during the current operation
        self.injected = 0

    def _maybe_fail(self) -> None:
        if self.rate and self._rng.random() < self.rate:
            self.injected += 1
            raise sqlite3.OperationalError(self._rng.choice(FAULTS))

    def execute(self, *args, **kwargs):
        self._maybe_fail()
        return self._real.execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        self._maybe_fail()
        return self._real.executemany(*args, **kwargs)

    def commit(self):
        self._maybe_fail()
        self._real.commit()
        self.committed = True

    def __getattr__(self, name):
        return getattr(self._real, name)


def _committed(path) -> tuple:
    with closing(sqlite3.connect(path)) as other:
        conversations = other.execute("SELECT * FROM conversations ORDER BY id").fetchall()
        messages = other.execute("SELECT * FROM messages ORDER BY seq").fetchall()
    return conversations, messages


def _visible(path, conversation_id: str) -> list[tuple]:
    with closing(sqlite3.connect(path)) as other:
        return other.execute("SELECT id, content, feedback, attachments FROM messages WHERE conversation_id = ? AND "
                             "hidden = 0 ORDER BY seq", (conversation_id,)).fetchall()


def _cached_view(store: ConversationStore, conversation_id: str) -> list[tuple]:
    import json

    return [(m["id"], m["content"], m.get("feedback"), json.dumps(m["attachments"], ensure_ascii=False)
             if m.get("attachments") else None) for m in store.list_messages(conversation_id)]


def _operation(rng, store: ConversationStore, chats: list[str], saved: list[tuple[str, str]]):
    """One random store call (a closure), its label."""
    chat = rng.choice(chats) if chats else None
    message = rng.choice(saved) if saved else None
    choices = [("create", lambda: chats.append(store.create_conversation(title="t")["id"]))]
    if chat:
        def add(again=message is not None and message[0] == chat and rng.random() < 0.2):
            kept = store.add_message(chat, "user", f"m{rng.randint(0, 999)}", message_id=message[1] if again else None)
            saved.append((chat, kept["id"]))
        choices += [("add", add), ("add", add), ("list", lambda: store.list_messages(chat)),
                    ("update", lambda: store.update_conversation(chat, title=f"t{rng.randint(0, 99)}")),
                    ("delete", lambda: store.delete_conversation(chat))]
        sources = [m for m in store.list_messages(chat)]
        if sources:
            choices.append(("fork", lambda: chats.append(store.fork_conversation(
                store.get_conversation(chat), sources, "fork")["id"])))
    if message:
        choices += [("feedback", lambda: store.set_feedback(message[1], rng.choice(("up", "down", None)), "c")),
                    ("attachments", lambda: store.set_attachments(message[1], [{"id": "a", "n": rng.randint(0, 9)}])),
                    ("truncate", lambda: store.delete_messages_from(message[0], message[1]))]
    return rng.choice(choices)


@pytest.mark.single_file_db
def test_faults_at_random_points_never_corrupt_nor_desync_the_store(tmp_path):
    rng = fuzz_rng(NAME)
    path = tmp_path / "faults.sqlite3"
    database = Database(path)
    faulty = _FaultyConnection(database._connection, rng)
    database._connection = faulty
    store = ConversationStore(database)
    chats: list[str] = []
    saved: list[tuple[str, str]] = []
    failures = 0
    for index in cases(400):
        label, call = _operation(rng, store, chats, saved)
        before = _committed(path)
        faulty.rate, faulty.committed = rng.choice((0.0, 0.15, 0.4)), False
        note = f"{seed_note(NAME)} step {index}: {label}"
        try:
            call()
        except sqlite3.OperationalError as exc:
            failures += 1
            assert str(exc) in FAULTS, f"another sqlite error: {exc} {note}"
            if not faulty.committed:
                assert _committed(path) == before, f"a failed {label} changed the committed rows {note}"
        except ValueError as exc:                        # the store's own refusal (a re-save across chats)
            assert "already belongs" in str(exc), f"{exc!r} {note}"
        finally:
            faulty.rate = 0.0
        assert not faulty._real.in_transaction, f"the connection was left inside a transaction {note}"
        existing = {row[0] for row in _committed(path)[0]}
        chats[:] = [chat for chat in chats if chat in existing]
        for chat in chats:
            assert _cached_view(store, chat) == _visible(path, chat), f"cache differs from the rows ({chat}) {note}"
    with closing(sqlite3.connect(path)) as other:
        assert other.execute("PRAGMA integrity_check").fetchone()[0] == "ok", seed_note(NAME)
    fresh = store.create_conversation(title="after")["id"]
    store.add_message(fresh, "user", "still works")
    assert [m["content"] for m in store.list_messages(fresh)] == ["still works"]
    assert failures and faulty.injected, f"the generator must inject faults {seed_note(NAME)}"
    database.close()


@pytest.mark.single_file_db
@pytest.mark.parametrize("write", ["add", "feedback", "attachments"])
def test_regression_a_fault_in_the_read_after_a_write_does_not_leave_a_stale_cache(tmp_path, write):
    """Before the fix the read ran after the commit: it failed, the cache was not updated, the saved row was hidden."""
    database = Database(tmp_path / "stale.sqlite3")
    store = ConversationStore(database)
    chat = store.create_conversation()["id"]
    first = store.add_message(chat, "user", "one")
    store.list_messages(chat)                          # cached
    real = database._connection
    faulty = _FaultyConnection(real, None)
    database._connection = faulty

    wrote = []

    def fail_the_read_after_the_write(sql, *args, **kwargs):
        statement = sql.lstrip().upper()
        if wrote and statement.startswith("SELECT"):
            raise sqlite3.OperationalError("disk I/O error")
        wrote.extend([statement] if statement.startswith(("INSERT", "UPDATE")) else [])
        return real.execute(sql, *args, **kwargs)

    faulty.execute = fail_the_read_after_the_write
    with pytest.raises(sqlite3.OperationalError):
        if write == "add":
            store.add_message(chat, "assistant", "two")
        elif write == "feedback":
            store.set_feedback(first["id"], "up", "good")
        else:
            store.set_attachments(first["id"], [{"id": "a"}])
    database._connection = real
    assert _cached_view(store, chat) == _visible(tmp_path / "stale.sqlite3", chat)
    database.close()
