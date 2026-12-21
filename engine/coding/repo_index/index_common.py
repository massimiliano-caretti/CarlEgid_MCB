"""The repository index's schema, limits and the extracted facts of a file (index.py)."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from engine.coding.repo_index import extractors
from engine.coding.repo_index.resolver import split_identifier

logger = logging.getLogger("engine.coding.repo_index.index")

SCHEMA_VERSION = "2"                 # 2: tree-sitter extractors for the compiled languages, code chunks
MAX_FILE_BYTES = 1_000_000          # bigger files are listed but not parsed
MINIFIED_LINE_CHARS = 1000          # average line length above which a file is treated as minified / generated
BATCH_FILES = 400                   # files extracted between two commits
SCAN_PARALLEL_FROM = 300            # files to read from which worker processes extract them (scan_pool.py, PERF-5c)
SWEEP_MIN_INTERVAL_S = 5.0          # sweeps on query at most this often (scaled up by their measured cost)
SWEEP_COST_FACTOR = 15.0
GIT_CHECK_INTERVAL_S = 60.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(
    id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, language TEXT, size INTEGER, mtime REAL, hash TEXT,
    is_test INTEGER DEFAULT 0, tested_stem TEXT DEFAULT '', stem TEXT DEFAULT '', source TEXT DEFAULT '',
    error TEXT DEFAULT '', churn INTEGER DEFAULT 0, authors TEXT DEFAULT '', last_commit REAL DEFAULT 0,
    indexed_at REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS files_stem ON files(stem);
CREATE TABLE IF NOT EXISTS symbols(
    id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, name TEXT NOT NULL, name_norm TEXT, kind TEXT, line INTEGER,
    end_line INTEGER, container TEXT, signature TEXT, doc TEXT, exported INTEGER);
CREATE INDEX IF NOT EXISTS symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS symbols_norm ON symbols(name_norm);
CREATE INDEX IF NOT EXISTS symbols_file ON symbols(file_id);
CREATE TABLE IF NOT EXISTS imports(
    id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, module TEXT, name TEXT, level INTEGER, line INTEGER,
    system INTEGER DEFAULT 0, target_file_id INTEGER);
CREATE INDEX IF NOT EXISTS imports_file ON imports(file_id);
CREATE INDEX IF NOT EXISTS imports_target ON imports(target_file_id);
CREATE TABLE IF NOT EXISTS refs(
    id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, caller_id INTEGER, callee TEXT, qualifier TEXT, line INTEGER,
    kind TEXT, target_id INTEGER);
CREATE INDEX IF NOT EXISTS refs_file ON refs(file_id);
CREATE INDEX IF NOT EXISTS refs_callee ON refs(callee);
CREATE INDEX IF NOT EXISTS refs_target ON refs(target_id);
CREATE INDEX IF NOT EXISTS refs_caller ON refs(caller_id);
CREATE TABLE IF NOT EXISTS cochange(a TEXT NOT NULL, b TEXT NOT NULL, count INTEGER, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS chunks(
    id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, file_hash TEXT, model TEXT, start_line INTEGER,
    end_line INTEGER, name TEXT, kind TEXT, vector BLOB);
CREATE INDEX IF NOT EXISTS chunks_file ON chunks(file_id);
CREATE INDEX IF NOT EXISTS cochange_b ON cochange(b);
CREATE VIEW IF NOT EXISTS test_links AS
    SELECT i.file_id AS test_file_id, i.target_file_id AS file_id, NULL AS symbol_id, 'import' AS reason
      FROM imports i JOIN files t ON t.id = i.file_id
     WHERE t.is_test = 1 AND i.target_file_id IS NOT NULL AND i.target_file_id != i.file_id
    UNION
    SELECT r.file_id, s.file_id, s.id, 'call'
      FROM refs r JOIN files t ON t.id = r.file_id JOIN symbols s ON s.id = r.target_id
     WHERE t.is_test = 1 AND s.file_id != r.file_id
    UNION
    SELECT t.id, f.id, NULL, 'name'
      FROM files t JOIN files f ON f.stem = t.tested_stem AND f.is_test = 0
     WHERE t.is_test = 1 AND t.tested_stem != '';
"""

# The indexes of the references: an empty index (a first build) creates them once after the references are written
# and resolved, faster than keeping them up to date row by row (PERF-5); every open of the index creates them too.
REF_INDEXES = {line.split()[5]: line.strip() for line in SCHEMA.splitlines()
               if line.startswith("CREATE INDEX IF NOT EXISTS refs_")}


def content_hash(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def normalized_name(name: str) -> str:
    return "".join(split_identifier(name))


@dataclass
class _Extracted:
    path: str
    size: int
    mtime: float
    digest: str
    facts: extractors.FileFacts | None      # None: unchanged content (only mtime refreshed)
    skipped: str = ""


def read_extract(path: Path, relative: str, size: int, mtime: float, known_hash: str | None, force: bool,
                 use_tree_sitter: bool) -> _Extracted | None:
    """Read, hash and extract one changed file (RefreshMixin._read, or a worker process of scan_pool.py: the same code
    either way). None when the file cannot be read."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return extract_data(data, relative, size, mtime, known_hash, force, use_tree_sitter)


def extract_data(data: bytes, relative: str, size: int, mtime: float, known_hash: str | None, force: bool,
                 use_tree_sitter: bool) -> _Extracted:
    """The facts of a file's content; facts None when the content did not change (only its mtime is refreshed)."""
    digest = content_hash(data)
    if known_hash == digest and not force:
        return _Extracted(relative, size, mtime, digest, None)
    text = data.decode("utf-8", errors="replace")
    lines = text.count("\n") + 1
    if len(text) / lines > MINIFIED_LINE_CHARS:
        return _Extracted(relative, size, mtime, digest, extractors.FileFacts(extractors.language_of(relative)),
                          "minified")
    return _Extracted(relative, size, mtime, digest, extractors.extract(relative, text, use_tree_sitter))


@dataclass
class Progress:
    state: str = "idle"           # idle | building | ready | error
    done: int = 0
    total: int = 0
    started: float = 0.0
    finished: float = 0.0
    error: str = ""

    def as_dict(self) -> dict:
        return dict(self.__dict__)
