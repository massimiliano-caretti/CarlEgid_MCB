"""
Bench of the repository index's first scan (PERF-5c): a cold build of each corpus, serial and with worker processes,
interleaved (A, B, A, B...: a shared machine drifts), each build in a fresh interpreter. Reported per build: the
seconds of refresh(), the peak memory of the whole process tree (sampled every 20 ms: the build and its workers) and
a strict sha256 of every table in rowid order (indexed_at, swept_at and root left out): equal hashes = the same
database, rowids included.

    python scripts/bench/repo_index_scan.py CORPUS [CORPUS...] [--workers 0,4] [--rounds 5] [--max-files N]
    python scripts/bench/repo_index_scan.py CORPUS --sizes 100,200,300,500,1000 --workers 0,4 --rounds 5

--sizes builds the first N files of the corpus; with --parallel-from 0 it measures the threshold below which the
build stays serial (SCAN_PARALLEL_FROM). Medians are printed at the end; --json FILE keeps every build.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIPPED_META = ("swept_at", "root")


def table_digest(db: Path) -> tuple[str, dict[str, int]]:
    """sha256 of every row of files / symbols / imports / refs / meta in rowid order, and the row counts."""
    digest, counts = hashlib.sha256(), {}
    with sqlite3.connect(str(db)) as connection:
        for table in ("files", "symbols", "imports", "refs", "meta"):
            cursor = connection.execute(f"SELECT * FROM {table} ORDER BY rowid")
            names = [column[0] for column in cursor.description]
            rows = cursor.fetchall()
            counts[table] = len(rows)
            for row in rows:
                values = dict(zip(names, row))
                values.pop("indexed_at", None)
                if table == "meta" and values["key"] in SKIPPED_META:
                    continue
                digest.update(repr((table, sorted(values.items()))).encode())
    return digest.hexdigest(), counts


def child(corpus: str, workers: int, db: str, max_files: int, parallel_from: int) -> None:
    sys.path.insert(0, str(ROOT))
    from engine.coding.repo_index import index_refresh, scan_pool
    from engine.coding.repo_index.index import RepoIndex

    if parallel_from >= 0:                                  # --parallel-from: the threshold measured, not used
        index_refresh.SCAN_PARALLEL_FROM = scan_pool.SCAN_PARALLEL_FROM = parallel_from

    started = time.perf_counter()
    index = RepoIndex(Path(corpus), Path(db), max_files=max_files, git_commits=0, scan_workers=workers)
    stats = index.refresh()
    seconds = time.perf_counter() - started
    index.close()
    sha, counts = table_digest(Path(db))
    print(json.dumps({"seconds": round(seconds, 3), "files": stats["files"], "sha256": sha, "counts": counts}))


def _tree_rss(process) -> tuple[int, int, int]:
    """RSS of the build and its workers together, of the largest worker, and the number of workers."""
    import psutil

    try:
        children = process.children(recursive=True)
        total = process.memory_info().rss
    except psutil.Error:
        return 0, 0, 0
    largest = 0
    for member in children:
        try:
            rss = member.memory_info().rss
        except psutil.Error:
            continue
        total += rss
        largest = max(largest, rss)
    return total, largest, len(children)


def run_one(corpus: str, workers: int, max_files: int, parallel_from: int = -1) -> dict:
    import psutil

    folder = Path(tempfile.mkdtemp(prefix="repo_index_scan_"))
    try:
        popen = subprocess.Popen([sys.executable, __file__, "--child", corpus, str(workers), str(folder / "i.db"),
                                  str(max_files), str(parallel_from)], stdout=subprocess.PIPE, cwd=str(ROOT))
        process, peak, peak_worker, peak_workers = psutil.Process(popen.pid), 0, 0, 0
        while popen.poll() is None:
            total, largest, count = _tree_rss(process)
            peak, peak_worker, peak_workers = max(peak, total), max(peak_worker, largest), max(peak_workers, count)
            time.sleep(0.02)
        out = popen.stdout.read().decode()
        if popen.returncode != 0:
            raise RuntimeError(f"build failed ({popen.returncode}): {out[-2000:]}")
        result = json.loads(out.strip().splitlines()[-1])
        result.update({"workers": workers, "peak_tree_mb": round(peak / 2**20, 1), "processes": peak_workers,
                       "peak_worker_mb": round(peak_worker / 2**20, 1),
                       "corpus": corpus, "max_files": max_files})
        return result
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(sys.argv[2], int(sys.argv[3]), sys.argv[4], int(sys.argv[5]), int(sys.argv[6]))
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("corpus", nargs="+")
    parser.add_argument("--workers", default="0,4")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--max-files", type=int, default=50_000)
    parser.add_argument("--sizes", default="")
    parser.add_argument("--json", default="")
    parser.add_argument("--parallel-from", type=int, default=-1, help="files to read from which workers start "
                        "(default: the engine's SCAN_PARALLEL_FROM; 0 with --sizes measures that threshold)")
    args = parser.parse_args()
    settings = [int(value) for value in args.workers.split(",")]
    sizes = [int(value) for value in args.sizes.split(",") if value] or [args.max_files]
    records = []
    for corpus in args.corpus:
        for size in sizes:
            for round_number in range(args.rounds):
                order = settings if round_number % 2 == 0 else settings[::-1]
                for workers in order:
                    record = run_one(str(Path(corpus).resolve()), workers, size, args.parallel_from)
                    record["round"] = round_number
                    records.append(record)
                    print(json.dumps(record), flush=True)
    print("\ncorpus | files | workers | median s | min s | peak tree MB (median) | largest worker MB | processes | "
          "sha256 (distinct)")
    failures = 0
    for corpus in args.corpus:
        for size in sizes:
            group = [r for r in records if r["corpus"] == str(Path(corpus).resolve()) and r["max_files"] == size]
            hashes = {r["sha256"] for r in group}
            failures += len(hashes) != 1
            for workers in settings:
                rows = [r for r in group if r["workers"] == workers]
                print(f"{Path(corpus).name} | {rows[0]['files']} | {workers} | "
                      f"{statistics.median(r['seconds'] for r in rows):.3f} | {min(r['seconds'] for r in rows):.3f} | "
                      f"{statistics.median(r['peak_tree_mb'] for r in rows):.0f} | "
                      f"{max(r['peak_worker_mb'] for r in rows):.0f} | "
                      f"{max(r['processes'] for r in rows)} | {len(hashes)} {sorted(hashes)[0][:16]}")
    if args.json:
        Path(args.json).write_text(json.dumps(records, indent=1))
    print("IDENTITY:", "FAILED" if failures else "every build of a corpus gave the same database")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
