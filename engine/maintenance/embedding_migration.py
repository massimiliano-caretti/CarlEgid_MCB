"""
Migration of the embeddings when the model changes (e.g. nomic-embed-text -> bge-m3).

Vectors of different models cannot be compared (their size changes too), so when the model changes every stored
vector is computed again: long-term memories, skills, indexed chat exchanges and the document index's chunks (from
their stored text and header, the same text the indexer embedded: no file is read again). The model in use is
recorded in the `meta` table.

CRIT-13 (owner's finding 2026-12-19): with the embedding model unavailable the old migration emptied the document
index, swallowed every file's error, reported success and left the source "ready" with 0 chunks. Now:

  - the new vectors are built ASIDE, in their own file (data/cache/embedding_migration.sqlite3, private), item by
    item with a digest of the text each was computed from; nothing in use changes while they are built;
  - that file is the persistent queue: a failure (model down, a batch refused) keeps what was staged, the `meta` row
    PENDING_KEY says what is pending, how far it got and why it stopped; the next start-up job, and the periodic
    retry the failure registers (every RETRY_INTERVAL_S, while idle), continue from there (an item whose text
    changed since is embedded again);
  - the switch happens only when the coverage is complete: in ONE transaction every item is checked against the
    staged vectors and written, the model recorded and the pending row removed; an item missing or changed meanwhile
    aborts the switch (rolled back) and is embedded in the next round;
  - until then the previous vectors stay in use (the documents' full-text search keeps working) and the function
    returns False: it never reports success without a complete index.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import sqlite3
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from engine.core.i18n import mark, msg
from engine.core.ids import utc_now_iso
from engine.knowledge.index_model import NOMIC_DOCUMENT_PREFIX
from engine.memory.conversation_recall import EMBED_BATCH
from engine.memory.long_term_memory import embedding_text
from engine.memory.skill_library import embedding_text as skill_embedding_text
from engine.core.service_views import ChatContext, ConversationStorage
from engine.storage.sql_transaction import atomic


logger = logging.getLogger(__name__)

META_KEY = "embedding_model"
PENDING_KEY = "embedding_migration_pending"     # JSON: target, attempts, error, covered, total, updated_at
STAGING_NAME = "embedding_migration.sqlite3"    # under data/cache (backup_manifest: "cache", never archived)
PAGE = 500                                      # rows read per page of a table
SWITCH_ROUNDS = 3                               # build + switch attempts in one run (items changing meanwhile)
RETRY_INTERVAL_S = 1800                         # a pending migration is tried again every half hour while idle
_running: set[int] = set()                      # one migration per database at a time (start-up job, retry job)


@dataclass(frozen=True)
class _Kind:
    """One table of vectors: how its rows are read, turned into the embedded text, encoded and written back."""
    name: str
    table: str
    columns: str
    text: Callable[[Any, str], str]             # (row, document prefix) -> the text the model embeds
    encode: Callable[[list[float]], Any]
    update: str


def _floats(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


KINDS = (
    _Kind("memories", "memories", "id, name, description, content",
          lambda row, _: embedding_text(row["name"], row["description"], row["content"]), json.dumps,
          "UPDATE memories SET embedding = ? WHERE id = ?"),
    _Kind("skills", "skills", "id, name, description, when_to_use",
          lambda row, _: skill_embedding_text(row["name"], row["description"], row["when_to_use"]), json.dumps,
          "UPDATE skills SET embedding = ? WHERE id = ?"),
    _Kind("exchanges", "conversation_exchanges", "id, text", lambda row, _: row["text"], _floats,
          "UPDATE conversation_exchanges SET embedding = ? WHERE id = ?"),
    # the chunk as the indexer embeds it (index_build._embed_chunks): document prefix, header, newline, text
    _Kind("chunks", "knowledge_chunks", "id, header, text", lambda row, prefix: f"{prefix}{row['header'] or ''}\n{row['text']}",
          _floats, "UPDATE knowledge_chunks SET embedding = ? WHERE id = ?"),
)


class _Incomplete(Exception):
    """The switch found items without a staged vector of their current text: rolled back, embedded next round."""


def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()


def _document_prefix(model: str) -> str:
    return NOMIC_DOCUMENT_PREFIX if "nomic" in model else ""     # as KnowledgeIndex embeds the chunks


# --------------------------------------------------------------------------- #
# The recorded model and the pending row
# --------------------------------------------------------------------------- #

def stored_embedding_model(services: ConversationStorage) -> str | None:
    rows = services.database.query("SELECT value FROM meta WHERE key = ?", (META_KEY,))
    return rows[0]["value"] if rows else None


def record_embedding_model(services: ConversationStorage, model: str) -> None:
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (META_KEY, model))


def pending(services: ConversationStorage) -> dict | None:
    """The migration waiting to be completed (target model, attempts, last error, covered / total), None: none."""
    rows = services.database.query("SELECT value FROM meta WHERE key = ?", (PENDING_KEY,))
    try:
        return json.loads(rows[0]["value"]) if rows else None
    except (TypeError, ValueError):
        return {"target": "", "attempts": 0, "error": "unreadable pending row"}


def _record_pending(services: ConversationStorage, target: str, error: str, covered: int, total: int) -> None:
    before = pending(services) or {}
    attempts = int(before.get("attempts") or 0) + 1 if before.get("target") == target else 1
    value = json.dumps({"target": target, "attempts": attempts, "error": error[:300], "covered": covered,
                        "total": total, "updated_at": utc_now_iso()}, ensure_ascii=False)
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (PENDING_KEY, value))


def staging_path(services: ConversationStorage) -> Path:
    return Path(services.settings.paths.data_dir) / "cache" / STAGING_NAME


# --------------------------------------------------------------------------- #
# The staged vectors (the persistent queue)
# --------------------------------------------------------------------------- #

class _Staging:
    """data/cache/embedding_migration.sqlite3: (kind, id) -> digest of the embedded text, encoded vector."""

    def __init__(self, path: Path, target: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))    # vectors of private texts
        except FileExistsError:
            pass
        self.path = path
        self.db = sqlite3.connect(path)
        with atomic(self.db):
            self.db.execute("CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS vectors (kind TEXT, id TEXT, digest TEXT, value BLOB, "
                            "PRIMARY KEY (kind, id)) WITHOUT ROWID")
            row = self.db.execute("SELECT value FROM info WHERE key = 'target'").fetchone()
            if row is None or row[0] != target:          # another model was being staged: started again
                self.db.execute("DELETE FROM vectors")
                self.db.execute("DELETE FROM info")
                self.db.execute("INSERT INTO info (key, value) VALUES ('target', ?)", (target,))
            dimension = self.db.execute("SELECT value FROM info WHERE key = 'dimension'").fetchone()
        self.dimension = int(dimension[0]) if dimension else None

    def lookup(self, kind: str, ids: list[str]) -> dict[str, tuple[str, Any]]:
        found: dict[str, tuple[str, Any]] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            found.update((row[0], (row[1], row[2])) for row in self.db.execute(
                f"SELECT id, digest, value FROM vectors WHERE kind = ? AND id IN ({','.join('?' * len(chunk))})",
                (kind, *chunk)))
        return found

    def add(self, kind: str, rows: list[tuple[str, str, Any]]) -> None:
        with atomic(self.db):                            # committed batch by batch: the progress survives a stop
            self.db.executemany("INSERT OR REPLACE INTO vectors (kind, id, digest, value) VALUES (?, ?, ?, ?)",
                                [(kind, *row) for row in rows])
            if self.dimension is not None:
                self.db.execute("INSERT OR REPLACE INTO info (key, value) VALUES ('dimension', ?)", (str(self.dimension),))

    def checked(self, vectors: Any, expected: int) -> list[list[float]]:
        """The model's answer, refused unless it is one vector per text, all of the same size, finite numbers."""
        if not isinstance(vectors, list) or len(vectors) != expected:
            raise ValueError(f"the embedding model returned {len(vectors) if isinstance(vectors, list) else 'no'} "
                             f"vectors for {expected} texts")
        for vector in vectors:
            size = len(vector) if isinstance(vector, (list, tuple)) else 0
            if not size or (self.dimension is not None and size != self.dimension):
                raise ValueError(f"the embedding model returned a vector of size {size}, expected {self.dimension}")
            if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in vector):
                raise ValueError("the embedding model returned a vector with invalid numbers")
            self.dimension = size
        return [list(vector) for vector in vectors]

    def count(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0])

    def close(self) -> None:
        self.db.close()


def _discard(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# The migration
# --------------------------------------------------------------------------- #

def _pages(read, kind: _Kind, prefix: str) -> Iterator[list[tuple[Any, str, str]]]:
    """(id as stored, text, digest) of every row of the kind's table, page by page."""
    last = 0
    while True:
        rows = read(f"SELECT rowid AS position, {kind.columns} FROM {kind.table} WHERE rowid > ? ORDER BY rowid LIMIT ?",
                    (last, PAGE))
        if not rows:
            return
        last = rows[-1]["position"]
        page = []
        for row in rows:
            text = kind.text(row, prefix)
            page.append((row["id"], text, _digest(text)))
        yield page


def _totals(database) -> int:
    return sum(int(database.query(f"SELECT COUNT(*) AS n FROM {kind.table}")[0]["n"]) for kind in KINDS)


async def _stage(services: ChatContext, stage: _Staging, current: str, progress) -> None:
    """Embeds every item whose current text has no staged vector yet (batches committed one by one)."""
    database, client, prefix = services.database, services.ollama, _document_prefix(current)
    total, done = _totals(database), 0
    for kind in KINDS:
        for page in _pages(database.query, kind, prefix):
            known = stage.lookup(kind.name, [str(item_id) for item_id, _, _ in page])
            todo = [item for item in page if known.get(str(item[0]), ("",))[0] != item[2]]
            done += len(page) - len(todo)
            for start in range(0, len(todo), EMBED_BATCH):
                batch = todo[start:start + EMBED_BATCH]
                vectors = stage.checked(await client.embed(current, [text for _, text, _ in batch]), len(batch))
                stage.add(kind.name, [(str(item_id), digest, kind.encode(vector))
                                      for (item_id, _, digest), vector in zip(batch, vectors)])
                done += len(batch)
                if progress:
                    await progress(msg("{done}/{total} done", done=done, total=total))


def _switch(services: ConversationStorage, stage: _Staging, current: str) -> None:
    """ONE transaction: every item checked against its staged vector and written, the model recorded, the pending row
    removed. _Incomplete (rolled back) when an item has no staged vector of its current text."""
    prefix = _document_prefix(current)
    with services.database.transaction() as conn:
        read = lambda sql, params: conn.execute(sql, params).fetchall()     # noqa: E731 - inside the transaction
        missing = 0
        for kind in KINDS:
            for page in _pages(read, kind, prefix):
                staged = stage.lookup(kind.name, [str(item_id) for item_id, _, _ in page])
                updates = []
                for item_id, _, digest in page:
                    hit = staged.get(str(item_id))
                    if hit is None or hit[0] != digest:
                        missing += 1
                    else:
                        updates.append((hit[1], item_id))
                if not missing:
                    conn.executemany(kind.update, updates)
        if missing:
            raise _Incomplete(f"{missing} items without a vector of their current text")
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (META_KEY, current))
        conn.execute("DELETE FROM meta WHERE key = ?", (PENDING_KEY,))


async def migrate_embeddings_if_needed(services: ChatContext, progress=None) -> bool:
    """Recomputes all the embeddings if the configured model differs from the one used so far. True only when the
    new vectors cover every item and are in use; False when nothing was needed or the migration is pending (retried
    by the next run, from where it stopped)."""
    current = services.settings.memory.embedding_model
    previous = stored_embedding_model(services)
    path = staging_path(services)
    if previous == current:
        if path.exists():                                # left by a migration the model change made useless
            _discard(path)
        if pending(services) is not None:                # the owner went back to the model in use: nothing pending
            with services.database.transaction() as conn:
                conn.execute("DELETE FROM meta WHERE key = ?", (PENDING_KEY,))
        return False
    key = id(services.database)
    if key in _running:
        return False
    _running.add(key)
    stage = None
    try:
        logger.info("Embedding model changed (%s -> %s): computing the new vectors aside", previous, current)
        stage = _Staging(path, current)
        for _ in range(SWITCH_ROUNDS):
            await _stage(services, stage, current, progress)
            try:
                _switch(services, stage, current)
                break
            except _Incomplete as exc:
                logger.info("Embedding migration: %s, embedded in another round", exc)
        else:
            raise RuntimeError("the items kept changing while they were embedded")
    except Exception as exc:                             # the model down, a refused batch: nothing switched
        covered = stage.count() if stage is not None else 0
        _record_pending(services, current, f"{type(exc).__name__}: {exc}", covered, _totals(services.database))
        logger.warning("Embedding migration to %s not completed (%s): the previous vectors stay in use, %d items "
                       "staged, retried later", current, exc, covered)
        _schedule_retry(services)
        return False
    finally:
        _running.discard(key)
        if stage is not None:
            stage.close()
    _discard(path)
    for store in (services.knowledge, services.long_term_memory, getattr(services, "skills", None),
                  getattr(services, "recall", None)):                                        # old model's vectors
        if store is not None:
            store.invalidate_cache()
    logger.info("Embedding migration completed: every stored vector is of %s", current)
    return True


def _schedule_retry(services: ChatContext) -> None:
    """A failed migration registers its periodic retry (a system job of the same name: registered once, updated after;
    an engine whose migration never failed has no such job)."""
    scheduler = getattr(services, "scheduler", None)
    if scheduler is not None and hasattr(scheduler, "add_system_job"):
        scheduler.add_system_job(mark("Embedding migration"), RETRY_INTERVAL_S, lambda: retry_pending(services))


async def retry_pending(services: ChatContext) -> bool:
    """The periodic retry: runs the migration only while one is pending (one `meta` read otherwise), and only when
    the embedding model can run without evicting the loaded chat model (as warm_up.idle_only)."""
    if pending(services) is None:
        return False
    residency = getattr(services, "residency", None)
    if residency is not None and not await residency.can_run_background(services.settings.memory.embedding_model):
        return False
    return await migrate_embeddings_if_needed(services)
