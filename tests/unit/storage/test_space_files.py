"""
engine/storage/space_files.py: read-only reports (scripts/bench/profile_runs.py --routing / --chat) read every chat
space's task store, not only the default space's: CarlEgid's coding chats live in data/CARLEGID_SYSTEM.
"""

import json
import sqlite3

from engine.core import persons
from engine.storage.space_files import every_space_file, task_parts


def _task_store(file, rows):
    file.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(file)
    connection.execute("CREATE TABLE task_state (run_id TEXT, part TEXT, data TEXT)")
    connection.executemany("INSERT INTO task_state VALUES (?, ?, ?)", rows)
    connection.commit()
    connection.close()


def test_every_space_is_read_and_a_space_without_a_task_store_is_skipped(tmp_path):
    person = persons.create(tmp_path, persons.default(persons.MAIN), user_folder="owner_12345678")
    _task_store(persons.layout(person, persons.MAIN).conversations_file,
                [("r1", "routing", json.dumps({"reason": "simple request", "auto": True}))])
    system = persons.system_conversations_file(tmp_path, "owner", "12345678")
    _task_store(system, [("r2", "routing", json.dumps({"reason": "coding", "auto": True})),
                         ("r2", "other", json.dumps({"x": 1})), ("r3", "routing", "not json")])
    empty = tmp_path / persons.SYSTEM_ROOT / "second_abcdefgh" / "conversations" / "conversations.sqlite3"
    empty.parent.mkdir(parents=True)
    sqlite3.connect(empty).close()                       # a space whose chats never ran a task

    files = every_space_file(tmp_path)
    assert files[0] == persons.layout(person, persons.MAIN).conversations_file and system in files and empty in files
    assert sorted(p["reason"] for p in task_parts(tmp_path, "routing")) == ["coding", "simple request"]


def test_no_space_on_disk_reads_nothing(tmp_path):
    assert every_space_file(tmp_path) == [] and task_parts(tmp_path, "routing") == []
