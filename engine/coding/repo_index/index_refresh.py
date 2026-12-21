"""Keeping the repository index fresh (a mixin of RepoIndex, index.py): reading files, the sweeps, git, changed paths."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Callable, Iterable, Iterator

from engine.storage.sql_transaction import atomic
from engine.coding.repo_index import extractors, gitinfo, walker
from engine.coding.repo_index.index_common import (  # noqa: F401
    logger, SCHEMA_VERSION, MAX_FILE_BYTES, MINIFIED_LINE_CHARS, BATCH_FILES, SWEEP_MIN_INTERVAL_S, SWEEP_COST_FACTOR, GIT_CHECK_INTERVAL_S, SCHEMA, REF_INDEXES, content_hash, normalized_name, _Extracted, Progress,
    SCAN_PARALLEL_FROM, extract_data, read_extract,
)


class RefreshMixin:
    def _job(self, relative: str, known: sqlite3.Row | None,
             force: bool = False) -> tuple[_Extracted | None, tuple | None]:
        """(None, the arguments of read_extract) when the file changed and must be read; else (what _read returns,
        None): None for an unchanged or gone file, the facts of a skipped one (too large)."""
        path = self.root / relative
        try:
            stat = path.stat()
        except OSError:
            return None, None
        if known is not None and not force and known["mtime"] == stat.st_mtime and known["size"] == stat.st_size:
            return None, None
        if stat.st_size > MAX_FILE_BYTES:
            return _Extracted(relative, stat.st_size, stat.st_mtime, f"size:{stat.st_size}:{stat.st_mtime}",
                              extractors.FileFacts(extractors.language_of(relative)), "too large"), None
        return None, (path, relative, stat.st_size, stat.st_mtime, known["hash"] if known is not None else None, force,
                      self.use_tree_sitter)

    def _read(self, relative: str, known: sqlite3.Row | None, force: bool = False,
              precise: bool = False) -> _Extracted | None:
        """Stat + (when changed) read and extract one file; None when the file is unchanged or gone."""
        item, job = self._job(relative, known, force)
        if job is None:
            return item
        if not (precise and self._lsp_symbols is not None):
            return read_extract(*job)
        try:
            data = job[0].read_bytes()
        except OSError:
            return None
        item = extract_data(data, *job[1:])
        facts = item.facts
        if facts is not None and facts.source == "regex" and not facts.error and not item.skipped:
            try:
                symbols = self._lsp_symbols(self.root, relative, data.decode("utf-8", errors="replace"))
            except Exception:
                symbols = None
            if symbols:
                facts.symbols, facts.source = symbols, "lsp"
        return item

    def _items(self, files: list[str], known: dict[str, sqlite3.Row]) -> Iterator[_Extracted | None]:
        """What _read returns for every listed file, in order: read here, or by worker processes (PERF-5c, a first
        build or a large refresh; scan_pool.py) with the same result."""
        if self.scan_workers and len(files) >= SCAN_PARALLEL_FROM:
            from engine.coding.repo_index import scan_pool          # lazy: only a large scan starts processes
            workers = scan_pool.worker_count(self.scan_workers)
            if workers >= 2:
                return scan_pool.parallel_items(self, files, known, workers)
        return (self._read(relative, known.get(relative)) for relative in files)

    def refresh(self, budget_s: float | None = None, on_progress: Callable[[int, int], None] | None = None) -> dict:
        """
        Full incremental sweep. Returns statistics. With a budget the sweep stops early (index marked incomplete);
        the next sweep continues where it stopped (unchanged files are skipped by mtime).
        """
        with self.build_lock:
            return self._refresh(budget_s, on_progress)

    def _refresh(self, budget_s: float | None, on_progress: Callable[[int, int], None] | None) -> dict:
        started = time.monotonic()
        self.progress = Progress("building", 0, 0, time.time())
        cold = False
        try:
            files, truncated = walker.list_source_files(self.root, self.max_files)
            with self.lock:
                known = {row["path"]: row for row in self.conn.execute("SELECT id, path, mtime, size, hash FROM files")}
            # a first build (it resolves every reference, never by callee / file): the reference indexes at the end
            cold = not known and bool(files) and not self.complete
            if cold:
                self._reference_indexes(False)
            listed = set(files)
            deleted = [path for path in known if path not in listed]
            added = [path for path in files if path not in known]
            self.progress.total = len(files)
            stats = {"files": len(files), "deleted": len(deleted), "added": len(added), "reindexed": 0,
                     "truncated": truncated, "complete": True}
            changed_ids: list[int] = []
            affected_names: set[str] = set()
            set_changed = bool(deleted or added)
            if deleted:
                with self.lock, atomic(self.conn):          # rolled back on any interruption (CRIT-4)
                    affected_names |= self._delete_files([known[p]["id"] for p in deleted])
            table = self._table(files) if set_changed or self._path_table is None else self._path_table
            batch: list[_Extracted] = []
            with contextlib.closing(self._items(files, known)) as items:     # worker processes end on any exit
                for number, item in enumerate(items, 1):
                    if item is not None:
                        batch.append(item)
                    if len(batch) >= BATCH_FILES or (batch and number == len(files)):
                        ids, names = self._write_batch(batch)
                        changed_ids += ids
                        affected_names |= names
                        stats["reindexed"] += sum(1 for b in batch if b.facts is not None)
                        batch = []
                    self.progress.done = number
                    if on_progress is not None and (number % 200 == 0 or number == len(files)):
                        on_progress(number, len(files))
                    if budget_s is not None and time.monotonic() - started > budget_s and number < len(files):
                        if batch:
                            ids, names = self._write_batch(batch)
                            changed_ids += ids
                            affected_names |= names
                        stats["complete"] = False
                        break
            self._resolve(changed_ids, affected_names, table, set_changed or not self.complete)
            if cold:
                cold = False
                self._reference_indexes(True)
            git_changed = self._refresh_git()
            with self.lock, atomic(self.conn):          # rolled back on any interruption (CRIT-4)
                self._set_meta("complete", "1" if stats["complete"] else "0")
                self._set_meta("truncated", "1" if truncated else "0")
                self._set_meta("swept_at", str(time.time()))
            stats["git"] = git_changed
            self._last_sweep = time.monotonic()
            self._sweep_cost = self._last_sweep - started
            stats["seconds"] = round(self._sweep_cost, 3)
            self.progress.state = "ready" if stats["complete"] else "building"
            self.progress.finished = time.time()
            return stats
        except Exception as exc:
            self.progress.state, self.progress.error = "error", f"{type(exc).__name__}: {exc}"
            raise
        finally:
            if cold:                                # interrupted: the indexes back before anything else reads
                try:
                    self._reference_indexes(True)
                except sqlite3.Error as exc:        # never hides the interruption (every open creates them too)
                    logger.warning("Repository index: the reference indexes were not created again: %s", exc)

    def _reference_indexes(self, on: bool) -> None:
        """Drop (a first build: faster writes and resolution) or create the indexes of the references (PERF-5)."""
        with self.lock, atomic(self.conn):          # rolled back on any interruption (CRIT-4)
            for name, statement in REF_INDEXES.items():
                self.conn.execute(statement if on else f"DROP INDEX IF EXISTS {name}")

    def _refresh_git(self, force: bool = False) -> bool:
        if self.git_commits <= 0 or not walker.git_toplevel(self.root):
            return False
        now = time.monotonic()
        if not force and now - self._last_git_check < GIT_CHECK_INTERVAL_S and self.meta("git_head"):
            return False
        self._last_git_check = now
        head = gitinfo.head_of(self.root)
        if not head or (head == self.meta("git_head") and not force):
            return False
        facts = gitinfo.collect(self.root, self.git_commits)
        if facts is None:
            return False
        minimum = 2 if facts.commits >= 20 else 1
        with self.lock, atomic(self.conn):          # rolled back on any interruption (CRIT-4)
            self.conn.execute("DELETE FROM cochange")
            self.conn.executemany("INSERT INTO cochange(a, b, count) VALUES (?,?,?)",
                                  [(a, b, n) for (a, b), n in facts.pairs.items() if n >= minimum])
            self.conn.execute("UPDATE files SET churn = 0, authors = '', last_commit = 0")
            self.conn.executemany("UPDATE files SET churn = ?, authors = ?, last_commit = ? WHERE path = ?",
                                  [(n, json.dumps(facts.authors.get(p, [])), facts.last_change.get(p, 0.0), p)
                                   for p, n in facts.churn.items()])
            self._set_meta("git_head", head)
            self._set_meta("git_commits", str(facts.commits))
        return True

    # ------------------------------------------------------------------ targeted updates

    def update_paths(self, paths: Iterable[Path | str]) -> int:
        """Re-index the given files now (CarlEgid's own edits; deleted files are removed). Returns files updated."""
        relatives: list[str] = []
        for raw in paths:
            path = Path(raw)
            try:
                relative = (path if path.is_absolute() else self.root / path).resolve().relative_to(self.root).as_posix()
            except (ValueError, OSError):
                continue
            if walker.is_source(relative) and not walker.is_vendored(relative):
                relatives.append(relative)
        if not relatives:
            return 0
        with self.build_lock:
            with self.lock:
                known = {r["path"]: r for r in self.conn.execute(
                    f"SELECT id, path, mtime, size, hash FROM files WHERE path IN ({','.join('?' * len(relatives))})", relatives)}
            gone = [known[r]["id"] for r in relatives if r in known and not (self.root / r).is_file()]
            affected: set[str] = set()
            if gone:
                with self.lock, atomic(self.conn):          # rolled back on any interruption (CRIT-4)
                    affected |= self._delete_files(gone)
            batch = [item for r in relatives if (self.root / r).is_file()
                     for item in [self._read(r, known.get(r), precise=True)] if item is not None]
            changed, names = self._write_batch(batch) if batch else ([], set())
            affected |= names
            set_changed = bool(gone) or any(r not in known for r in relatives if (self.root / r).is_file())
            if changed or gone:
                if set_changed:
                    self._path_table = None                 # files added / removed: the path table is built again
                self._resolve(changed, affected, self._table(None), set_changed)       # (once: it reads every path)
            return len(changed) + len(gone)

    def ensure_fresh(self, force: bool = False) -> bool:
        """Sweep for external changes when the last sweep is older than the adaptive interval. True if swept."""
        interval = max(SWEEP_MIN_INTERVAL_S, self._sweep_cost * SWEEP_COST_FACTOR)
        if not force and time.monotonic() - self._last_sweep < interval:
            return False
        if not self.build_lock.acquire(blocking=False):      # a build is running: it is the fresh state
            return False
        try:
            self._refresh(None, None)
        finally:
            self.build_lock.release()
        return True

    # ------------------------------------------------------------------ queries
