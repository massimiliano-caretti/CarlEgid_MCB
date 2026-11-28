"""
Regression tests of the round-10 code review of engine/coding (outside verification/ and assist/): fixes that have no
better home among the existing test files.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from engine.coding.analysis import spectrum
from engine.coding.runtime_trace import _python_command
from engine.coding.runtime_trace.targets import PYTHON, Focus, TraceTarget


def test_spectrum_pythonpath_uses_the_platform_separator(tmp_path, monkeypatch):
    """The SBFL plugin folder joins PYTHONPATH with os.pathsep (";" on Windows), never a hard-coded ":"."""
    monkeypatch.setattr(os, "pathsep", ";")
    monkeypatch.setenv("PYTHONPATH", "")
    seen: dict = {}

    async def executor(command, root, budget_s, env):
        seen.update(env)
        return 0, ""

    asyncio.run(spectrum.collect(tmp_path, sys.executable, ["tests/test_x.py"], executor, tmp_path / "work", 30.0))
    assert seen["PYTHONPATH"].split(";")[0] == str(tmp_path / "work" / "sbfl_plugin")
    assert ":" not in seen["PYTHONPATH"]                     # POSIX test paths hold no ":" of their own


def test_runtime_trace_pythonpath_uses_the_platform_separator(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "pathsep", ";")
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    folder = tmp_path / "run"
    folder.mkdir()
    target = TraceTarget(PYTHON, kind="call", module="pkg.mod", call="f()")
    _, env = _python_command(target, root, folder, Focus(), sys.executable, 100, 5.0, "auto")
    assert env["PYTHONPATH"] == f"{root};{Path(root) / 'src'}"


def test_index_pruning_closes_the_connection_of_a_database_without_meta(tmp_path, monkeypatch):
    """A foreign / damaged .db in the index folder (no meta table) must not leak its sqlite connection."""
    import sqlite3

    from engine.coding import repo_index

    sqlite3.connect(str(tmp_path / "other.db")).close()               # a valid database without the meta table
    opened = []
    real_connect = sqlite3.connect

    def tracking_connect(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(repo_index, "_pruned", False)
    monkeypatch.setattr(repo_index.sqlite3, "connect", tracking_connect)
    repo_index._prune_stale(tmp_path)
    assert len(opened) == 1
    try:
        opened[0].execute("SELECT 1")
        raise AssertionError("the connection was left open")
    except sqlite3.ProgrammingError:
        pass                                                         # closed
    assert (tmp_path / "other.db").exists()                          # never deleted: its root is unknown


def test_duckdb_read_only_check_refuses_a_second_statement():
    """DuckDB runs every statement of the text: only ONE read-only statement passes (";" inside quotes is fine)."""
    from engine.coding.language_packs.sqlkit import is_read_only_sql

    for allowed in ("SELECT 1", "select a from data;", "SELECT ';' AS sep FROM data", "WITH t AS (SELECT 1) SELECT * FROM t",
                    "SELECT \"a;b\" FROM data;  \n", "SELECT 'it''s; ok'", "SUMMARIZE data", "PRAGMA table_info('data')"):
        assert is_read_only_sql(allowed), allowed
    for refused in ("SELECT 1; COPY data TO '/home/user/out.csv'", "select 1;\nDROP TABLE t", "DELETE FROM t",
                    "SELECT 1; ATTACH 'x.db'", "SELECT 'a'; SELECT 2"):
        assert not is_read_only_sql(refused), refused
