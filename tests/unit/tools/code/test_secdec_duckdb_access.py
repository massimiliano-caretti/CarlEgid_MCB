"""
sql_database on CSV / Parquet / JSON: files up to langpacks.duckdb_memory_mb are loaded into DuckDB's memory and every
other file access is turned off before the query runs; larger files are read in place with access limited to that one
file. The script is run for real when some Python with duckdb is on this computer (else those tests are skipped).
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.language_packs.sqlkit import DUCKDB_SCRIPT


def _duckdb_python() -> str | None:
    candidates = [sys.executable, shutil.which("python3") or ""]
    candidates += [str(p) for p in sorted(Path.home().glob("miniforge3/envs/*/bin/python"))]
    for candidate in filter(None, candidates):
        try:
            if subprocess.run([candidate, "-I", "-c", "import duckdb"], capture_output=True, timeout=30).returncode == 0:
                return candidate
        except (OSError, subprocess.SubprocessError):
            continue
    return None


PYTHON = _duckdb_python()
needs_duckdb = pytest.mark.skipif(PYTHON is None, reason="no Python with duckdb on this computer")


def _run(source: Path, sql: str, memory_bytes: int, action: str = "query") -> subprocess.CompletedProcess:
    return subprocess.run([PYTHON, "-I", "-c", DUCKDB_SCRIPT, str(source), action, sql, "50", str(memory_bytes)],
                          capture_output=True, text=True, timeout=120, cwd=source.parent)


@pytest.fixture()
def files(tmp_path):
    data = tmp_path / "data.csv"
    data.write_text("a,b\n1,2\n3,4\n")
    other = tmp_path / "private.csv"
    other.write_text("secret\nvalue\n")
    return data, other


@needs_duckdb
def test_small_file_in_memory_and_no_other_file(files):
    data, other = files
    done = _run(data, "SELECT sum(a) FROM data", 200 * 1024 * 1024)
    assert done.returncode == 0 and "[[4]]" in done.stdout.replace(" ", "")
    for sql in (f"SELECT * FROM read_csv('{other}')", f"SELECT * FROM '{other}'", f"SELECT * FROM read_csv('{data}')"):
        refused = _run(data, sql, 200 * 1024 * 1024)
        assert refused.returncode != 0 and "Permission" in refused.stderr, sql


@needs_duckdb
def test_large_file_read_in_place_only_that_file(files):
    data, other = files
    done = _run(data, "SELECT count(*) FROM data", 0)                    # 0 bytes: every file counts as large
    assert done.returncode == 0 and "[[2]]" in done.stdout.replace(" ", "")
    refused = _run(data, f"SELECT * FROM read_csv('{other}')", 0)
    assert refused.returncode != 0 and "Permission" in refused.stderr


@needs_duckdb
def test_schema_still_works(files):
    data, _ = files
    done = _run(data, "", 200 * 1024 * 1024, action="schema")
    assert done.returncode == 0 and '"data"' in done.stdout


def test_tool_passes_the_memory_limit_from_the_setting(tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox
    from engine.tools.code.language_packs import SqlDatabaseTool

    data = tmp_path / "data.csv"
    data.write_text("a\n1\n")
    seen = {}

    async def fake_run(plan, command, cwd, timeout_s, **kwargs):
        seen["command"] = command
        return SimpleNamespace(code=0, output='{"columns": ["a"], "rows": [[1]], "more": false}')

    monkeypatch.setattr(sandbox.runner, "run_sandboxed", fake_run)
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda context, **kwargs: SimpleNamespace(isolated=False))
    monkeypatch.setattr("engine.tools.code.python_session.python_prefix", lambda python: tmp_path)
    settings = SimpleNamespace(agent=SimpleNamespace(python_executable="python3", max_tool_output_chars=10000),
                               langpacks=SimpleNamespace(duckdb_memory_mb=5))

    async def status(text):
        return None

    context = SimpleNamespace(services=SimpleNamespace(settings=settings), workspace=tmp_path, status=status)
    result = asyncio.run(SqlDatabaseTool()._duckdb(data, "query", "SELECT * FROM data", context, 10))
    assert result.ok and seen["command"][-1] == str(5 * 1024 * 1024)
