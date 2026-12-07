"""
engine/storage/task_store_files.py: read-only reports (scripts/bench/profile_runs.py --routing / --chat) read the
task store in the chats' file; a file without a task store, or no file at all, reads nothing.
"""

import json
import sqlite3

from engine.core import persons
from engine.storage.task_store_files import chat_files, task_parts


def _task_store(file, rows):
    file.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(file)
    connection.execute("CREATE TABLE task_state (run_id TEXT, part TEXT, data TEXT)")
    connection.executemany("INSERT INTO task_state VALUES (?, ?, ?)", rows)
    connection.commit()
    connection.close()


def test_the_chats_task_store_is_read(tmp_path):
    _task_store(persons.conversations_of(tmp_path),
                [("r1", "routing", json.dumps({"reason": "simple request", "auto": True})),
                 ("r2", "routing", json.dumps({"reason": "coding", "auto": True})),
                 ("r2", "other", json.dumps({"x": 1})), ("r3", "routing", "not json")])
    assert chat_files(tmp_path) == [persons.conversations_of(tmp_path)]
    assert sorted(p["reason"] for p in task_parts(tmp_path, "routing")) == ["coding", "simple request"]


def test_a_file_without_a_task_store_reads_nothing(tmp_path):
    file = persons.conversations_of(tmp_path)
    file.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(file).close()
    assert task_parts(tmp_path, "routing") == []


def test_no_file_on_disk_reads_nothing(tmp_path):
    assert chat_files(tmp_path) == [] and task_parts(tmp_path, "routing") == []
