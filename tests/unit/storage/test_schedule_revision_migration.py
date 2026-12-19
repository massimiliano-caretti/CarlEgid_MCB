"""
CRIT-7: main migration step 42, scheduled_tasks.revision (engine/storage/main_migrations_more.py).

  - a database of version 41 with scheduled tasks reaches 42: every task at revision 0, nothing else of the rows changed
  - the step is idempotent (run again on the migrated database: no change, no error)
  - what the previous release writes still works on the migrated database: its INSERT names no revision (0), its
    UPDATEs leave it as it is; a database of version 42 is opened by it as it is and its tasks read as before
"""

from __future__ import annotations

from engine.assistant.scheduler.task_store import TaskStore
from engine.storage import database as database_module
from engine.storage.database import Database
from engine.storage.main_migrations_more import schedule_revision
from engine.storage.migrations import user_version

OLD_TASK_INSERT = ("INSERT INTO scheduled_tasks (id, user_id, title, kind, prompt, schedule_type, schedule, next_run_at, "
                   "enabled, created_at, skill_id, automation, conversation_id) VALUES (?, NULL, ?, 'agent_task', 'p', "
                   "'interval', '{\"every_minutes\": 60}', '2026-12-19T08:00:00+00:00', 1, '2026-12-01T08:00:00+00:00', "
                   "NULL, NULL, NULL)")


def _rows(connection, sql):
    return [tuple(row) for row in connection.execute(sql).fetchall()]


def test_a_version_41_database_reaches_42_with_every_task_at_revision_0(tmp_path, monkeypatch):
    path = tmp_path / "main.sqlite3"
    steps = database_module.MAIN_STEPS
    assert steps[41].version == 42 and steps[41].apply is schedule_revision
    monkeypatch.setattr(database_module, "MAIN_STEPS", steps[:41])
    old = Database(path)
    assert user_version(old._connection) == 41
    with old.transaction() as conn:
        conn.execute(OLD_TASK_INSERT, ("t1", "Digest"))
    before = _rows(old._connection, "SELECT * FROM scheduled_tasks")
    old.close()

    monkeypatch.setattr(database_module, "MAIN_STEPS", steps)
    database = Database(path)
    try:
        connection = database._connection
        assert user_version(connection) == len(steps) >= 42
        assert _rows(connection, "SELECT id, user_id, title, kind, prompt, schedule_type, schedule, next_run_at, "
                                 "last_run_at, last_status, enabled, conversation_id, created_at, state, skill_id, "
                                 "automation FROM scheduled_tasks") == [row[:16] for row in before]
        assert _rows(connection, "SELECT revision FROM scheduled_tasks") == [(0,)]
        columns = _rows(connection, "SELECT name, type FROM pragma_table_info('scheduled_tasks')")
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        schedule_revision(connection)                               # idempotent: nothing to add a second time
        connection.commit()
        assert _rows(connection, "SELECT name, type FROM pragma_table_info('scheduled_tasks')") == columns
        connection.execute(OLD_TASK_INSERT, ("t2", "Old release"))   # the previous release's write: no revision named
        connection.execute("UPDATE scheduled_tasks SET enabled = 0 WHERE id = 't1'")
        connection.commit()
        assert _rows(connection, "SELECT id, revision FROM scheduled_tasks ORDER BY id") == [("t1", 0), ("t2", 0)]
        assert TaskStore(database).get("t2")["revision"] == 0
    finally:
        database.close()

    monkeypatch.setattr(database_module, "MAIN_STEPS", steps[:41])     # the previous release opens it as it is
    previous = Database(path)
    try:
        assert user_version(previous._connection) == len(steps)
        assert sorted(task["title"] for task in TaskStore(previous).list(None)) == ["Digest", "Old release"]
    finally:
        previous.close()
