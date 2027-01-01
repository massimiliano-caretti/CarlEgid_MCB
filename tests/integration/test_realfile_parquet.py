"""
T41: Parquet files written by the real libraries (DuckDB, pyarrow, pandas), read by CarlEgid's agent-side readers
(engine/sandbox/helpers/file_inspector.py -> pylib/carlegid_data.py / carlegid_arrays.py) and imported into SQLite the
way edit_sqlite does (its PARQUET_CONVERTER, then the writer's CSV import):

  - DuckDB: 60,000 rows in 3 row groups, NULLs, unicode, dates, timestamps, decimals, booleans, a list and a struct
    column (the description crashed on the list: "unhashable type: 'list'"; decimals were counted as free text);
  - pyarrow: dictionary, timezone timestamps, a map, decimals, float NaN / inf (a single NaN turned the whole float
    column into a frequency table), binary, large strings; pandas: a categorical, nullable integers, an index;
  - damaged files (truncated, a corrupt page, a footer length past the end, only the magic bytes): a readable
    "Cannot read the file" line, never a traceback;
  - the edit_sqlite import: nested cells arrive as JSON (SQLite's json functions read them), the counts and sums kept.

Every check runs in an interpreter that has pyarrow (CARLEGID_AGENT_PYTHON, the chatbot_agent environment, or this
one) and is skipped without one; the DuckDB file is skipped without the duckdb module.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

PYLIB = Path(__file__).resolve().parents[2] / "engine" / "sandbox" / "helpers" / "pylib"
INSPECTOR = PYLIB.parent / "file_inspector.py"
DUCK_ROWS = 60_000


def find_python(*modules: str) -> str | None:
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


ARROW_PYTHON = find_python("pyarrow", "pandas")
pytestmark = pytest.mark.skipif(ARROW_PYTHON is None, reason="no Python with pyarrow and pandas (the agent's env)")


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([ARROW_PYTHON, "-I", "-c", textwrap.dedent(script), *args], capture_output=True, text=True,
                          timeout=300)


def inspect(path: Path) -> subprocess.CompletedProcess:
    return subprocess.run([ARROW_PYTHON, "-I", str(INSPECTOR), str(path)], capture_output=True, text=True, timeout=300)


@pytest.fixture(scope="module")
def files(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("parquet")
    made = run("""
        import datetime, decimal, sys
        import pandas as pd, pyarrow as pa, pyarrow.parquet as pq
        folder = sys.argv[1]
        utc = datetime.timezone.utc
        pq.write_table(pa.table({
            "k": pa.array(["a", "b", None, "a"]).dictionary_encode(),
            "tz": pa.array([datetime.datetime(2026, 1, 1, tzinfo=utc)] * 3 + [None], pa.timestamp("ms", tz="Europe/Rome")),
            "m": pa.array([[("x", 1)], [], None, [("y", 2)]], pa.map_(pa.string(), pa.int32())),
            "d": pa.array([decimal.Decimal("1.10"), None, decimal.Decimal("-3.25"), decimal.Decimal("0")],
                          pa.decimal128(6, 2)),
            "f": pa.array([1.5, None, float("nan"), float("inf")], pa.float32()),
            "bin": pa.array([b"\\x00\\x01", None, b"", b"zz"]),
            "u": pa.array(["à", "é", "ö", "東"], pa.large_string())}), folder + "/arrow.parquet", compression="zstd")
        frame = pd.DataFrame({"when": pd.date_range("2026-01-01", periods=5, freq="h"),
                              "cat": pd.Categorical(["x", "y", "x", None, "y"]),
                              "n": pd.array([1, None, 3, 4, 5], dtype="Int64"),
                              "s": ["uno", "due", "tre", "quattro", "cinque"]}).set_index("when")
        frame.to_parquet(folder + "/pandas.parquet")
    """, str(folder))
    assert made.returncode == 0, made.stderr
    return {"arrow": folder / "arrow.parquet", "pandas": folder / "pandas.parquet", "folder": folder}


@pytest.fixture(scope="module")
def duck(files) -> Path:
    duckdb = pytest.importorskip("duckdb", reason="the duckdb module is not installed")
    target = files["folder"] / "duck.parquet"
    connection = duckdb.connect()
    connection.execute(f"""
        COPY (SELECT i AS id, i % 7 AS bucket, CASE WHEN i % 5 = 0 THEN NULL ELSE 'città ' || i END AS label,
                     i * 0.5 AS value, DATE '2026-01-01' + INTERVAL (i % 300) DAY AS day,
                     TIMESTAMP '2026-01-01 08:00:00' + INTERVAL (i) SECOND AS ts, i % 2 = 0 AS even,
                     [i, i + 1] AS pair, {{'a': i, 'b': '東京'}} AS rec,
                     CASE WHEN i = 3 THEN '😀 emoji' ELSE 'x' END AS note
              FROM range({DUCK_ROWS}) t(i))
        TO '{target}' (FORMAT parquet, ROW_GROUP_SIZE 20000)""")
    connection.close()
    return target


def test_a_duckdb_parquet_with_nested_and_decimal_columns_is_described(duck):
    started = time.perf_counter()
    done = inspect(duck)
    assert done.returncode == 0, done.stdout + done.stderr
    assert time.perf_counter() - started < 60
    text = done.stdout
    assert f"Cases (rows): {DUCK_ROWS}" in text and "3 row groups" in text and "written by DuckDB" in text
    assert "pair  string  format list<element: int64>" in text and "rec  string  format struct<a: int64, b: string>" in text
    assert "value: n=60000 mean=1.5e+04" in text                     # a decimal column: numeric statistics
    assert "label: n=48000 missing=12000" in text
    assert "even: n=60000 missing=0 frequencies True: 30000; False: 30000" in text
    assert "{'a': 3, 'b': '東京'}" in text and "😀 emoji" in text
    assert "Column statistics stored in the file" in text and "rec.b: min=東京 max=東京" in text


def test_pyarrow_and_pandas_parquet_types_are_described(files):
    arrow = inspect(files["arrow"])
    assert arrow.returncode == 0, arrow.stdout + arrow.stderr
    assert "written by parquet-cpp-arrow" in arrow.stdout and "Cases (rows): 4" in arrow.stdout
    assert "d: n=3 mean=-0.7167 sd=2.262 min=-3.25 max=1.1 missing=1" in arrow.stdout
    assert "f: n=1 mean=1.5 sd=0 min=1.5 max=1.5 missing=1 non-finite=2" in arrow.stdout
    assert "tz=Europe/Rome" in arrow.stdout and "2026-01-01 01:00:00+01:00" in arrow.stdout
    assert "k: n=3 missing=1 frequencies a: 2; b: 1" in arrow.stdout
    pandas = inspect(files["pandas"])
    assert pandas.returncode == 0, pandas.stdout + pandas.stderr
    assert "n: n=4 mean=3.25" in pandas.stdout and "cat: n=4 missing=1 frequencies x: 2; y: 2" in pandas.stdout
    assert "when: n=5 min=2026-01-01 max=2026-01-01 04:00:00" in pandas.stdout


def _damage(data: bytes, kind: str) -> bytes:
    if kind == "truncated":
        return data[:len(data) // 2]
    if kind == "magic only":
        return b"PAR1PAR1"
    damaged = bytearray(data)
    if kind == "corrupt page":
        damaged[len(data) // 2:len(data) // 2 + 4096] = b"\xff" * 4096
    else:                                                        # a footer length past the end of the file
        damaged[-8:-4] = (10 ** 9).to_bytes(4, "little")
    return bytes(damaged)


@pytest.mark.parametrize("kind", ["truncated", "magic only", "corrupt page", "footer length"])
def test_a_damaged_parquet_is_a_readable_error(duck, tmp_path, kind):
    damaged = tmp_path / "damaged.parquet"
    damaged.write_bytes(_damage(duck.read_bytes(), kind))
    done = inspect(damaged)
    assert done.returncode == 1 and done.stdout.startswith("Cannot read the file: ")
    assert "Traceback" not in done.stdout + done.stderr


def test_the_edit_sqlite_import_keeps_rows_and_nested_cells_as_json(duck, files, tmp_path):
    import sqlite3

    from engine.formats.sqlite.reader import run_query
    from engine.formats.sqlite.writer import apply_operations
    from engine.tools.files.sqlite import PARQUET_CONVERTER

    csvs = {}
    for name, source in (("duck", duck), ("arrow", files["arrow"])):
        csvs[name] = tmp_path / f"{name}.csv"
        done = subprocess.run([ARROW_PYTHON, "-I", "-c", PARQUET_CONVERTER, str(source), str(csvs[name]), str(PYLIB)],
                              capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stderr
    database = tmp_path / "imported.db"
    sqlite3.connect(database).close()
    result = apply_operations(database, [{"op": "import_csv", "path": str(csvs["duck"]), "table": "duck"},
                                         {"op": "import_csv", "path": str(csvs["arrow"]), "table": "arrow"}], Path, 120)
    assert result.log[0].startswith(f"imported {DUCK_ROWS:,} rows into duck")
    assert run_query(database, "SELECT count(*), count(label), sum(value) FROM duck").rows == [
        (DUCK_ROWS, DUCK_ROWS * 4 // 5, sum(i * 0.5 for i in range(DUCK_ROWS)))]
    assert run_query(database, "SELECT json_extract(rec, '$.b'), json_extract(pair, '$[1]') FROM duck "
                               "WHERE id = 3").rows == [("東京", 4)]
    assert run_query(database, "SELECT m FROM arrow ORDER BY rowid").rows == [('[["x", 1]]',), ("[]",), (None,),
                                                                             ('[["y", 2]]',)]
