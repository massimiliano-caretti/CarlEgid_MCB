"""
The repository index of one project: a SQLite database in data/repo_index/<hash>.db.

Tables
  files     path, language, size, mtime, content hash, test flag + tested stem (naming convention), git churn / authors
  symbols   name, kind, file, line range, container, signature, first docstring line, exported
  imports   file -> module (+ imported name), resolved to a project file where possible
  refs      caller symbol -> callee name (call / instantiation / inheritance), resolved to a symbol when unambiguous
  cochange  pairs of files changed together in the recent git history
  chunks    embedded code chunks of the semantic search (semantic.py), keyed by the file's content hash
  test_links (view) test file -> code file / symbol, by import, by call or by naming convention

Updates are incremental: a sweep lists the files (git ls-files or a walk), compares mtime + size (and the content hash
when they differ) and re-extracts only the changed files; references and imports touched by the change are
re-resolved. Sweeps are throttled (adaptive interval from their measured cost); CarlEgid's own edits update the
edited file at once (update_paths).
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from pathlib import Path
from typing import Callable, Iterable

from engine.coding.repo_index import extractors
from engine.coding.repo_index.resolver import PathTable

from engine.coding.repo_index.index_common import (  # noqa: F401 - re-exported: the names stay importable here
    logger, SCHEMA_VERSION, MAX_FILE_BYTES, MINIFIED_LINE_CHARS, BATCH_FILES, SWEEP_MIN_INTERVAL_S, SWEEP_COST_FACTOR, GIT_CHECK_INTERVAL_S, SCHEMA, content_hash, normalized_name, _Extracted, Progress,
)
from engine.coding.repo_index.index_refresh import RefreshMixin
from engine.coding.repo_index.index_resolve import ResolveMixin


class RepoIndex(RefreshMixin, ResolveMixin):
    def __init__(self, root: Path, db_path: Path, max_files: int = 50_000, git_commits: int = 300,
                 use_tree_sitter: bool = True, scan_workers: int = 0):
        self.root = Path(root).resolve()
        self.db_path = Path(db_path)
        self.max_files = max(1, int(max_files))
        self.git_commits = max(0, int(git_commits))
        self.use_tree_sitter = use_tree_sitter
        self.scan_workers = scan_workers           # worker processes of a large scan (scan_pool.worker_count)
        self.lock = threading.RLock()
        self.build_lock = threading.Lock()          # one sweep at a time
        self.progress = Progress()
        self._last_sweep = 0.0
        self._sweep_cost = 0.0
        self._last_git_check = 0.0
        self._path_table: PathTable | None = None
        self._lsp_symbols: Callable[[Path, str, str], list[extractors.SymbolFact] | None] | None = None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        try:
            with self.lock:
                self.conn.execute("PRAGMA journal_mode=WAL").fetchone()
                self.conn.execute("PRAGMA synchronous=NORMAL")          # a rebuildable cache: WAL + NORMAL is safe
                version = self._meta_raw("schema")
                if version not in (None, SCHEMA_VERSION):
                    self._drop_all()
                self.conn.executescript(SCHEMA)
                self._set_meta("schema", SCHEMA_VERSION)
                self._set_meta("root", str(self.root))
                self.conn.commit()
        except BaseException:
            self.conn.close()               # a corrupt / locked database: the connection is not leaked
            raise
        if self.complete:
            self.progress.state = "ready"

    # ------------------------------------------------------------------ meta

    def _meta_raw(self, key: str) -> str | None:
        try:
            row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        except sqlite3.OperationalError:
            return None
        return row[0] if row else None

    def meta(self, key: str, default: str = "") -> str:
        with self.lock:
            value = self._meta_raw(key)
        return default if value is None else value

    def _set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, str(value)))

    def _drop_all(self) -> None:
        for statement in ("DROP VIEW IF EXISTS test_links", "DROP TABLE IF EXISTS files", "DROP TABLE IF EXISTS symbols",
                          "DROP TABLE IF EXISTS imports", "DROP TABLE IF EXISTS refs", "DROP TABLE IF EXISTS cochange",
                          "DROP TABLE IF EXISTS chunks",
                          "DELETE FROM meta"):
            try:
                self.conn.execute(statement)
            except sqlite3.OperationalError:
                pass

    @property
    def swept_in_this_process(self) -> bool:
        return self._last_sweep > 0

    @property
    def complete(self) -> bool:
        return self.meta("complete") == "1"

    def close(self) -> None:
        with self.lock:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass

    def set_lsp_source(self, provider: Callable[[Path, str, str], list[extractors.SymbolFact] | None] | None) -> None:
        """Optional precise symbol source (LSP documentSymbol) for the regex languages, used by update_paths only."""
        self._lsp_symbols = provider

    # ------------------------------------------------------------------ sweep

    def _go_module(self) -> str:
        try:
            for line in (self.root / "go.mod").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("module "):
                    return line.split()[1].strip()
        except (OSError, IndexError):
            pass
        return ""

    def _table(self, paths: list[str] | None = None) -> PathTable:
        if self._path_table is None or paths is not None:
            if paths is None:
                with self.lock:
                    paths = [r[0] for r in self.conn.execute("SELECT path FROM files")]
            self._path_table = PathTable(paths, self._go_module())
        return self._path_table

    def query(self, sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, tuple(params)).fetchall()

    def file_id(self, relative: str) -> int | None:
        rows = self.query("SELECT id FROM files WHERE path = ?", (relative,))
        return rows[0][0] if rows else None

    def stats(self) -> dict:
        counts = {}
        for table in ("files", "symbols", "imports", "refs", "cochange"):
            counts[table] = self.query(f"SELECT COUNT(*) FROM {table}")[0][0]
        counts["resolved_refs"] = self.query("SELECT COUNT(*) FROM refs WHERE target_id IS NOT NULL")[0][0]
        counts["complete"] = self.complete
        return counts


def default_db_dir() -> Path:
    override = os.environ.get("CARLEGID_REPO_INDEX_DIR")
    if override:
        return Path(override)
    try:
        from engine.core.settings import get_settings
        return get_settings().paths.data_dir / "repo_index"
    except Exception:
        return Path(__file__).resolve().parents[3] / "data" / "repo_index"


def db_path_for(root: Path, directory: Path | None = None) -> Path:
    digest = hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]
    return (directory or default_db_dir()) / f"{digest}.db"
