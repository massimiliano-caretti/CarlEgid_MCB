"""
A new main person's conversations file beside a framework file already migrated (found by the fresh-installation
check: the first restart of a new installation, once its owner had created his person, failed every turn with "no
such column: plan_mode"). The new file gets every numbered step, and its own version says so.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing

from engine.storage.conversation_store.store import ConversationStore
from engine.storage.database import Database
from engine.storage.main_migrations import MAIN_STEPS


def _columns(path, table: str) -> set[str]:
    with closing(sqlite3.connect(path)) as connection:
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def _version(path) -> int:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("PRAGMA user_version").fetchone()[0]


def test_a_new_person_file_beside_a_migrated_framework_file_gets_every_step(tmp_path):
    framework = tmp_path / "chat_history.sqlite3"
    first, second = tmp_path / "first" / "conversations.sqlite3", tmp_path / "second" / "conversations.sqlite3"
    Database(framework, first).close()
    assert _version(framework) == len(MAIN_STEPS) and _version(first) == len(MAIN_STEPS)

    database = Database(framework, second)                  # the next start, another main person
    try:
        store = ConversationStore(database)
        chat = store.create_conversation(model="m", user_id="u")
        store.update_conversation(chat["id"], plan_mode=True)     # a column of a later step
        assert store.get_conversation(chat["id"])["plan_mode"]
    finally:
        database.close()
    assert _columns(second, "conversations") == _columns(first, "conversations")
    assert _version(second) == len(MAIN_STEPS)


def test_an_existing_person_file_is_left_as_it_is(tmp_path):
    framework, person = tmp_path / "chat_history.sqlite3", tmp_path / "p" / "conversations.sqlite3"
    Database(framework, person).close()
    with closing(sqlite3.connect(person)) as connection:
        connection.execute("PRAGMA user_version = 0")         # the split layout's files of before: no version
        connection.commit()
    Database(framework, person).close()
    assert _version(person) == 0
