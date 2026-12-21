"""
PERF-5c: the first scan of a project parsed in worker processes gives the serial scan's database byte for byte
(rowids included), falls back to one file at a time on any failure with the same result, and never leaves a worker
process behind (a budget that stops early, the engine killed or ending mid-build).
"""

from __future__ import annotations

import hashlib
import os
import signal
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from engine.coding.repo_index import index_refresh, scan_pool
from engine.coding.repo_index.index import RepoIndex

ROOT = Path(__file__).resolve().parents[4]
SLOW_BOOT = ("import sys, time; sys.path.insert(0, sys.argv[1]); import engine.coding.repo_index.index_common as c; "
             "real = c.read_extract; c.read_extract = lambda *a: (time.sleep(0.05), real(*a))[1]; "
             "from engine.coding.repo_index.scan_worker import main; main()")     # 50 ms a file: a long build
psutil = pytest.importorskip("psutil")


def _digest(db: Path) -> str:
    digest = hashlib.sha256()
    with sqlite3.connect(db) as connection:
        for table in ("files", "symbols", "imports", "refs", "meta"):
            cursor = connection.execute(f"SELECT * FROM {table} ORDER BY rowid")
            names = [column[0] for column in cursor.description]
            for row in cursor.fetchall():
                values = dict(zip(names, row))
                values.pop("indexed_at", None)
                if table == "meta" and values["key"] in ("swept_at", "root"):
                    continue
                digest.update(repr((table, sorted(values.items()))).encode())
    return digest.hexdigest()


def _project(root: Path, modules: int = 40) -> Path:
    for number in range(modules):
        package = root / f"pkg{number % 4}"
        package.mkdir(parents=True, exist_ok=True)
        (package / f"mod{number}.py").write_text(textwrap.dedent(f'''\
            """Module {number}."""
            from pkg{(number + 1) % 4}.mod{(number + 1) % modules} import helper_{(number + 1) % modules}


            class Thing{number}(Base):
                def run(self, value):
                    return helper_{(number + 1) % modules}(value) + self.save(value)


            def helper_{number}(x):
                return Thing{number}().run(x) if x else load(x)
            '''), encoding="utf-8")
        (root / f"web/part{number}.js").parent.mkdir(exist_ok=True)
        (root / f"web/part{number}.js").write_text(
            f"import {{ util{number} }} from './util';\nexport function part{number}(x) {{ return util{number}(x); }}\n",
            encoding="utf-8")
    (root / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    (root / "deep.py").write_text("x = (\n" + "    a +\n" * 3000 + "    a)\n", encoding="utf-8")       # too deep
    (root / "latin.py").write_bytes("def caf\xe9():\n    return 1\n".encode("latin-1"))
    (root / "minified.js").write_text("var a=" + "1+" * 3000 + "1;\n", encoding="utf-8")
    return root


@pytest.fixture
def parallel(monkeypatch):
    """Worker processes from 10 files to read, chunks of 4 files, 8 cores seen (2 workers allowed)."""
    monkeypatch.setattr(index_refresh, "SCAN_PARALLEL_FROM", 10)
    monkeypatch.setattr(scan_pool, "SCAN_PARALLEL_FROM", 10)
    monkeypatch.setattr(scan_pool, "CHUNK_MIN", 4)
    monkeypatch.setattr(scan_pool, "CHUNK_MAX", 4)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    started = []
    real_start = scan_pool._Pool.start

    def start(pool, count, hello):
        grammars = real_start(pool, count, hello)
        started.append(grammars is not None)
        return grammars

    monkeypatch.setattr(scan_pool._Pool, "start", start)
    read_here = []
    real_read = RepoIndex._read

    def read(index, relative, *args, **kwargs):
        if index.scan_workers:
            read_here.append(relative)
        return real_read(index, relative, *args, **kwargs)

    monkeypatch.setattr(RepoIndex, "_read", read)
    return {"started": started, "read_here": read_here}


def _build(project: Path, db: Path, workers: int) -> RepoIndex:
    index = RepoIndex(project, db, git_commits=0, scan_workers=workers)
    index.refresh()
    return index


def _serial_digest(project: Path, db: Path) -> str:
    _build(project, db, 0).close()
    return _digest(db)


def _workers_of(pid: int) -> list:
    try:
        children = psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return []
    found = []
    for child in children:
        try:
            if any("scan_worker" in part for part in child.cmdline()):
                found.append(child)
        except psutil.Error:
            pass
    return found


def _gone(processes: list, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        alive = []
        for process in processes:
            try:
                if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                    alive.append(process)
            except psutil.Error:
                pass
        if not alive:
            return True
        time.sleep(0.05)
    return False


def test_worker_count_never_above_half_the_cores(monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 20)
    assert [scan_pool.worker_count(value) for value in (-1, "auto", 0, 2, 64)] == [4, 4, 0, 2, 10]
    monkeypatch.setattr(os, "cpu_count", lambda: 3)
    assert scan_pool.worker_count(-1) == 1                    # below 2: RefreshMixin._items stays serial


def test_parallel_first_build_and_large_refresh_give_the_serial_database(tmp_path, parallel):
    project = _project(tmp_path / "p")
    index = _build(project, tmp_path / "par" / "i.db", 2)
    assert parallel["started"] == [True]
    assert parallel["read_here"] == ["deep.py"]               # only the file too deep for a worker, here again
    assert _digest(tmp_path / "par" / "i.db") == _serial_digest(project, tmp_path / "ser" / "i.db")
    serial = RepoIndex(project, tmp_path / "ser" / "i.db", git_commits=0)
    for number in range(0, 40, 2):                            # a large refresh: 20 files changed, 2 added, 1 gone
        path = project / f"pkg{number % 4}" / f"mod{number}.py"
        path.write_text(path.read_text(encoding="utf-8").replace("load(x)", f"store_{number}(x)"), encoding="utf-8")
        os.utime(path, (2_000_000_000 + number, 2_000_000_000 + number))
    (project / "new_a.py").write_text("def helper_3(x):\n    return x\n", encoding="utf-8")
    (project / "new_b.py").write_text("def store_2(x):\n    return x\n", encoding="utf-8")
    (project / "pkg1" / "mod1.py").unlink()
    try:
        index.refresh()
        serial.refresh()
    finally:
        index.close()
        serial.close()
    assert parallel["started"] == [True, True]
    assert _digest(tmp_path / "par" / "i.db") == _digest(tmp_path / "ser" / "i.db")


@pytest.mark.parametrize("failure", ["worker dies", "chunk raises", "no python", "other grammars"])
def test_any_failure_falls_back_to_serial_with_the_same_database(tmp_path, parallel, monkeypatch, failure):
    project = _project(tmp_path / "p")
    if failure in ("worker dies", "chunk raises"):
        action = "os._exit(3)" if failure == "worker dies" else "raise ValueError('boom')"
        monkeypatch.setattr(scan_pool, "BOOT", (
            "import os, sys; sys.path.insert(0, sys.argv[1]); import engine.coding.repo_index.index_common as c\n"
            "real, seen = c.read_extract, []\n"
            f"def read(*args):\n    seen.append(1)\n    if len(seen) == 6:\n        {action}\n    return real(*args)\n"
            "c.read_extract = read\nfrom engine.coding.repo_index.scan_worker import main; main()"))
    elif failure == "no python":
        monkeypatch.setattr(sys, "executable", str(tmp_path / "missing" / "python"))
    else:
        real = scan_pool.extractors.tree_sitter_available
        monkeypatch.setattr(scan_pool.extractors, "tree_sitter_available",
                            lambda language: not real(language) if language == "javascript" else real(language))
    expected = _serial_digest(project, tmp_path / "ser" / "i.db")
    _build(project, tmp_path / "par" / "i.db", 2).close()
    assert _digest(tmp_path / "par" / "i.db") == expected
    assert parallel["started"] == [failure != "no python"]
    assert len(parallel["read_here"]) > 5                     # this thread did the rest
    assert _workers_of(os.getpid()) == []


def test_a_budget_that_stops_early_leaves_no_worker(tmp_path, parallel):
    index = RepoIndex(_project(tmp_path / "p"), tmp_path / "db" / "i.db", git_commits=0, scan_workers=2)
    try:
        stats = index.refresh(budget_s=0.0)
    finally:
        index.close()
    assert stats["complete"] is False and parallel["started"] == [True]
    assert _workers_of(os.getpid()) == []


def test_the_engine_stop_ends_the_workers_and_the_build_finishes_alone(tmp_path, parallel, monkeypatch):
    project = _project(tmp_path / "p", modules=60)
    expected = _serial_digest(project, tmp_path / "ser" / "i.db")
    monkeypatch.setattr(scan_pool, "BOOT", SLOW_BOOT)
    index = RepoIndex(project, tmp_path / "par" / "i.db", git_commits=0, scan_workers=2)
    build = threading.Thread(target=index.refresh)
    build.start()
    deadline, workers = time.monotonic() + 20, []
    while time.monotonic() < deadline and len(workers) < 2:
        workers = _workers_of(os.getpid())
        time.sleep(0.02)
    assert len(workers) == 2
    assert scan_pool.stop_workers() == 1                      # engine/app/main.py, "helper workers"
    build.join(60)
    index.close()
    assert not build.is_alive() and _gone(workers)
    assert _digest(tmp_path / "par" / "i.db") == expected     # the rest one file at a time, the same database


@pytest.mark.skipif(os.name != "posix", reason="signals of POSIX")
@pytest.mark.parametrize("ending", ["SIGKILL", "SIGTERM", "exit"])
def test_the_engine_stopped_mid_build_leaves_no_orphan(tmp_path, ending):
    project = _project(tmp_path / "p", modules=150)
    script = tmp_path / "build.py"
    script.write_text(textwrap.dedent(f'''\
        import os, sys, threading, time
        sys.path.insert(0, {str(ROOT)!r})
        from engine.coding.repo_index import index_refresh, scan_pool
        from engine.coding.repo_index.index import RepoIndex
        index_refresh.SCAN_PARALLEL_FROM = scan_pool.SCAN_PARALLEL_FROM = 10
        scan_pool.CHUNK_MIN = scan_pool.CHUNK_MAX = 4
        os.cpu_count = lambda: 8
        scan_pool.BOOT = {SLOW_BOOT!r}
        index = RepoIndex({str(project)!r}, {str(tmp_path / "db" / "i.db")!r}, git_commits=0, scan_workers=2)
        threading.Thread(target=index.refresh, daemon=True).start()     # the engine's background build
        print("building", flush=True)
        time.sleep(60 if {ending!r} != "exit" else 2.0)                 # "exit": the engine ends mid-build
        '''), encoding="utf-8")
    process = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, cwd=str(tmp_path))
    try:
        assert process.stdout.readline().strip() == b"building"
        deadline, workers = time.monotonic() + 20, []
        while time.monotonic() < deadline and len(workers) < 2:
            workers = _workers_of(process.pid)
            time.sleep(0.05)
        assert len(workers) == 2, "the build did not start its workers"
        if ending != "exit":
            os.kill(process.pid, getattr(signal, ending))
        process.wait(timeout=20)
        assert _gone(workers), f"orphan workers after {ending}: {[w.pid for w in workers]}"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
