"""
scripts/dev/private_text.py (TODO_LIST R28.1): an exported file never carries a real line of the persons' lives (their
talks, personal chats, memories, dreams) nor an account's name; a string the program says (a template that the talks
repeat) and a line of code are no leak. All on a made-up data folder: no real record is read.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
LIFE = "Oggi ho passato tutto il pomeriggio a leggere di vecchi treni a vapore in montagna"


def _module():
    sys.path.insert(0, str(PROJECT / "scripts" / "dev"))
    spec = importlib.util.spec_from_file_location("script_private_text", PROJECT / "scripts" / "dev" / "private_text.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _data(root: Path) -> Path:
    data = root / "data"
    talks = data / "Synthetic_Person" / "u1" / "Ada_2026-01-01" / "relationships"
    talks.mkdir(parents=True)
    with sqlite3.connect(talks / "talks_with_bea.sqlite3") as db:
        db.execute("CREATE TABLE lines (talk_id TEXT, seq INT, speaker TEXT, text TEXT, at REAL)")
        db.execute("INSERT INTO lines VALUES ('t', 1, 'ada', ?, 0)", (LIFE,))
    mind = data / "Synthetic_Person" / "u1" / "Ada_2026-01-01" / "mind"
    mind.mkdir()
    with sqlite3.connect(mind / "personality.sqlite3") as db:
        db.execute("CREATE TABLE state (key TEXT, value TEXT, updated_at REAL)")
        db.execute("INSERT INTO state VALUES ('mind/imagination/dreams', ?, 0)",
                   (json.dumps([{"dream": "You walk across a frozen lake while a silver whale sings under the ice"}]),))
    with sqlite3.connect(data / "chat_history.sqlite3") as db:
        db.execute("CREATE TABLE users (display_name TEXT)")
        db.executemany("INSERT INTO users VALUES (?)", [("prova",), ("Luca Bianchi",)])
    return data


def test_a_real_line_or_a_name_in_a_comment_or_docstring_is_found(tmp_path):
    module = _module()
    data = _data(tmp_path)
    code = tmp_path / "engine" / "leaky.py"
    code.parent.mkdir()
    code.write_text(
        '"""A fix (live: she said "Oggi ho passato tutto il pomeriggio a leggere di vecchi\n'
        'treni a vapore in montagna", wrapped over two lines)."""\n'
        '# the account "prova" saw it, and Luca Bianchi too\n'
        'TEMPLATE = "Oggi ho passato tutto il pomeriggio a leggere di vecchi treni a vapore in montagna"\n'
        'x = call("prova")  # a word, not quoted in prose\n')
    hits = module.leaks(tmp_path, ["engine/leaky.py"], data)
    kinds = sorted(hit.split(": ")[1] for hit in hits)
    assert any(hit.startswith("engine/leaky.py:1: real line") for hit in hits)      # a quote wrapped over lines
    assert "name 'Luca Bianchi'" in kinds and "name 'prova'" in kinds
    assert not any(":4:" in hit and "real line" in hit for hit in hits)             # a string the program says


def test_a_dream_in_a_doc_is_found_and_a_clean_file_passes(tmp_path):
    module = _module()
    data = _data(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "notes.md").write_text("A dream: you walk across a frozen lake while a silver whale sings.\n")
    (tmp_path / "docs" / "clean.md").write_text("A rule: a wish names the part of the day of this hour.\n")
    assert len(module.leaks(tmp_path, ["docs/notes.md"], data)) == 1
    assert module.leaks(tmp_path, ["docs/clean.md"], data) == []


def test_the_export_check_calls_it():
    source = (PROJECT / "scripts" / "dev" / "sync_export.py").read_text()
    assert "from private_text import leaks" in source and "PRIVATE TEXT?" in source
