"""
The block cache: the result of a costly block (a model call, a check, a tool call) for one row, keyed by the sha256 of
everything that decides it: the block's own fields, the model it ran on, the values of the blocks it reads and, for a
model call, the row's seed. An edited block changes its key, and its new value changes the keys of the blocks that
read it, so a re-run recomputes the edited block and the ones downstream and reads every other result from here.
Previews and full runs share it (a full run starts with the rows its preview made).

One SQLite file (WAL, synchronous NORMAL: the engine's durability rule, owner-only) shared by every recipe; writes
are batched (BATCH entries, and at every flush) and a lookup is one primary-key read. A lost write only means a
recomputation.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.data_builder.recipe import canonical
from engine.storage.sql_transaction import atomic

VERSION = 1                              # raise it when a block's computation changes: every entry is redone
FILE = "block_cache.sqlite3"
BATCH = 64


def key(block_config: dict, model: str, inputs: dict, row_seed: int | None) -> bytes:
    payload = canonical([VERSION, block_config, model, inputs, row_seed])
    return hashlib.sha256(payload.encode()).digest()


class BlockCache:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / FILE
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL").fetchone()
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("CREATE TABLE IF NOT EXISTS results (key BLOB PRIMARY KEY, block TEXT, value TEXT, "
                         "made REAL) WITHOUT ROWID")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._pending: dict[bytes, tuple[bytes, str, str, float]] = {}
        self.hits = self.misses = 0

    def get(self, entry: bytes) -> tuple[bool, Any]:
        """(found, value)."""
        with self._lock:
            pending = self._pending.get(entry)
            if pending is not None:
                self.hits += 1
                return True, json.loads(pending[2])
            row = self._db.execute("SELECT value FROM results WHERE key = ?", (entry,)).fetchone()
        if row is None:
            self.misses += 1
            return False, None
        self.hits += 1
        return True, json.loads(row[0])

    def put(self, entry: bytes, block: str, value: Any) -> None:
        with self._lock:
            self._pending[entry] = (entry, block, json.dumps(value, ensure_ascii=False, default=str), time.time())
            if len(self._pending) >= BATCH:
                self._flush()

    def flush(self) -> None:
        with self._lock:
            self._flush()

    def _flush(self) -> None:
        if not self._pending:
            return
        with atomic(self._db, "BEGIN"):          # never left open by a failed or interrupted batch (CRIT-4)
            self._db.executemany("INSERT OR REPLACE INTO results VALUES (?, ?, ?, ?)", self._pending.values())
        self._pending = {}

    def entries(self) -> int:
        with self._lock:
            self._flush()
            return int(self._db.execute("SELECT COUNT(*) FROM results").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._flush()
            self._db.close()
