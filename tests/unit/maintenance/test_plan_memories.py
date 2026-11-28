"""
The memories that tell a dated plan as the present, marked superseded (engine/maintenance/plan_memories.py): a dry run
by default, a backup before any write, never a deletion, refused while the engine runs. The shapes are those of the
owner's memories of 25 October and 17 November 2026 (an invented place).
"""

from __future__ import annotations

import sqlite3
from datetime import date

from engine.maintenance import plan_memories

SCHEMA = """
CREATE TABLE memories (id TEXT PRIMARY KEY, name TEXT, type TEXT, description TEXT, content TEXT, embedding TEXT,
    source_conversation_id TEXT, created_at TEXT, updated_at TEXT, last_used_at TEXT, use_count INTEGER DEFAULT 0,
    user_id TEXT, why TEXT, scope TEXT DEFAULT 'user', review_at TEXT, confirmed INTEGER DEFAULT 1);
CREATE TABLE memory_versions (memory_id TEXT, version INTEGER, user_id TEXT, action TEXT, actor TEXT, detail TEXT,
    name TEXT, type TEXT, description TEXT, content TEXT, why TEXT, scope TEXT, review_at TEXT, confirmed INTEGER,
    source_conversation_id TEXT, created_at TEXT, PRIMARY KEY (memory_id, version));
CREATE TABLE messages (seq INTEGER PRIMARY KEY, id TEXT, conversation_id TEXT, role TEXT, content TEXT, created_at TEXT);
"""
ROWS = [
    ("plan", "user-uppsala-stay", "project", "Ricerca di tre mesi a Uppsala, 1 marzo - 30 maggio 2027",
     "Andrà all'università di Uppsala dal 1 marzo al 30 maggio 2027.", "c1", "2026-10-25T12:00:00+00:00"),
    ("now", "user-workplace", "user", "User works at Uppsala.", "The user conducts research at Uppsala.", "c2",
     "2026-11-17T17:56:00+00:00"),
    ("older", "user-home", "user", "User lives in Uppsala.", "The user lives in Uppsala.", "c0",
     "2026-10-01T10:00:00+00:00"),                                      # older than the plan: true when written
    ("lost", "user-lab-visit", "project", "Visita al laboratorio di chimica", "L'utente visiterà il laboratorio di "
     "chimica per i modelli.", "c3", "2026-11-17T18:10:00+00:00"),
    ("likes", "user-likes-uppsala", "user", "User likes Uppsala.", "The user finds Uppsala beautiful.", "c2",
     "2026-11-17T18:00:00+00:00"),                                      # a taste, not what he does there
]


def _store(path):
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO memories (id, name, type, description, content, source_conversation_id, "
                         "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [(*row, row[-1]) for row in ROWS])
        conn.execute("INSERT INTO messages (id, conversation_id, role, content, created_at) VALUES ('m1', 'c3', 'user', "
                     "'tra qualche mese, a febbraio, visiterò il laboratorio di chimica per i modelli', "
                     "'2026-11-17T17:40:00+00:00')")
    return path


def _rows(path):
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return {row["id"]: dict(row) for row in conn.execute("SELECT * FROM memories")}, \
            [dict(row) for row in conn.execute("SELECT * FROM memory_versions ORDER BY memory_id, version")]


def test_a_dry_run_lists_the_marks_and_changes_nothing(tmp_path):
    path = _store(tmp_path / "conversations.sqlite3")
    before = _rows(path)
    report = plan_memories.run(path, today=date(2026, 11, 24))
    assert [(item["id"], item["kind"]) for item in report["memories"]] == [("now", "plan_as_present"),
                                                                           ("lost", "lost_dates")]
    assert report["written"] is False and _rows(path) == before and not list(tmp_path.glob("*.bak_plans_*"))


def test_a_write_backs_up_first_marks_and_deletes_nothing(tmp_path):
    path = _store(tmp_path / "conversations.sqlite3")
    report = plan_memories.run(path, write=True, today=date(2026, 11, 24))
    assert report["marked"] == 2 and len(list(tmp_path.glob("conversations.sqlite3.bak_plans_*"))) == 1
    memories, versions = _rows(path)
    assert len(memories) == len(ROWS)
    marked = memories["now"]
    assert marked["description"] == "[superseded] User works at Uppsala." and marked["confirmed"] == 0
    assert marked["review_at"] == "2026-11-24" and "(Superseded on 2026-11-24: plan as present" in marked["content"]
    assert [(v["memory_id"], v["action"], v["actor"]) for v in versions if v["memory_id"] == "now"] == [
        ("now", "earlier", "earlier"), ("now", "edited", "engine")]
    assert memories["older"]["description"] == "User lives in Uppsala."
    assert plan_memories.run(path, write=True)["memories"] == []                   # marked once


def test_it_refuses_while_the_engine_runs(tmp_path, monkeypatch):
    path = _store(tmp_path / "conversations.sqlite3")
    monkeypatch.setattr(plan_memories, "engine_running", lambda _path: True)
    assert "refused" in plan_memories.run(path, write=True)
    assert not list(tmp_path.glob("*.bak_plans_*"))
