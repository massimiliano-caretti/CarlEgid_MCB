"""LongTermMemory: the memories in SQLite, their search and embeddings (the Markdown mirror: helpers.MirrorMixin)."""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.ids import new_id, utc_now_iso
from engine.llm.backends import embedding_prompts
from engine.llm.backends.ollama_client import OllamaClient
from engine.memory.vector_cache import EmbeddingMatrixCache
from engine.storage.database import Database

from engine.memory.long_term_memory import history
from engine.memory.long_term_memory.history import ACTOR_ENGINE, ACTOR_USER, MemoryHistory
from engine.memory.long_term_memory.helpers import (
    DEFAULT_REVIEW_DAYS_FACT,
    DEFAULT_REVIEW_DAYS_FEEDBACK,
    DOCUMENT_TYPE,
    DUPLICATE_SIMILARITY,
    EMBEDDING_RETRY_S,
    FEEDBACK_INDEX_MAX,
    INDEX_MAX_ENTRIES,
    ORIGIN_DOCUMENT,
    ORIGIN_UNKNOWN,
    MirrorMixin,
    _row_to_dict,
    cosine_similarity,
    default_review_at,
    embedding_text,
    fts_query,
    gated_change,
    index_line,
    logger,
    normalize_origin,
    normalize_scope,
    normalize_type,
    slugify,
    unverified_document,
    why_from_content,
)

if TYPE_CHECKING:
    from engine.memory.long_term_memory.files import MemoryFiles


class LongTermMemory(MirrorMixin):
    """
    Every operation receives user_id: each user has their own memories, the guest (None) has its own.
    """

    def __init__(self, database: Database, client: OllamaClient, embedding_model: str, mirror_dir: Path | None = None,
                 review_days_fact: float | None = DEFAULT_REVIEW_DAYS_FACT,
                 review_days_feedback: float | None = DEFAULT_REVIEW_DAYS_FEEDBACK):
        self._db = database
        self.review_days_fact = review_days_fact              # memory.review_days_fact (0 = never)
        self.review_days_feedback = review_days_feedback      # memory.review_days_feedback (0 = never)
        self.plan_labels = False                              # memory.plan_dates: plans dated in the index (container)
        self.dated = False                                    # memory.dated_memory: expired ones out of the index (EV-4)
        self._client = client
        self._embedding_model = embedding_model
        self._mirror_dir = mirror_dir
        self._embeddings_available: bool | None = None
        # Monotonic time of the next try after a failure (set by _embed; switched off by hand = never again)
        self._embeddings_retry_at = math.inf
        self._vectors = EmbeddingMatrixCache(database, "memories")
        self.history = MemoryHistory(database)                # every change keeps a version (P32, history.py)
        # Mirror: names changed per user waiting to be written, users already fully synchronised once
        self._mirror_lock = threading.Lock()
        self._mirror_pending: dict[str | None, set[str]] = {}
        self._mirror_scheduled: dict[str | None, asyncio.AbstractEventLoop] = {}
        self._mirror_synced: set[str | None] = set()
        self._mirror_tasks: set[asyncio.Task] = set()
        # One flush at a time per user: two overlapping flushes could write an older snapshot over a newer one
        self._mirror_flush_locks: dict[str | None, threading.Lock] = {}
        self.files: MemoryFiles | None = None                 # memory.memory_files: the two-way files (files.py)
        if mirror_dir:
            mirror_dir.mkdir(parents=True, exist_ok=True)
            self._rename_legacy_users_folder()

    @property
    def database(self) -> Database:
        return self._db

    # ------------------------------------------------------------------ #
    # Embedding
    # ------------------------------------------------------------------ #

    async def _embed(self, text: str) -> list[float] | None:
        if self._embeddings_available is False and time.monotonic() < self._embeddings_retry_at:
            return None
        try:
            vectors = await self._client.embed(self._embedding_model, [text])
        except Exception as exc:
            if self._embeddings_available is not False:
                logger.warning("Embeddings not available (%s): using text search. %s", self._embedding_model, exc)
            self._embeddings_available = False
            self._embeddings_retry_at = time.monotonic() + EMBEDDING_RETRY_S
            return None
        if self._embeddings_available is False:
            logger.info("Embeddings available again (%s): semantic memory search resumed", self._embedding_model)
        self._embeddings_available = True
        return vectors[0] if vectors else None

    # ------------------------------------------------------------------ #
    # Writing
    # ------------------------------------------------------------------ #

    async def save(
        self,
        content: str,
        description: str,
        memory_type: str = "user",
        name: str | None = None,
        source_conversation_id: str | None = None,
        user_id: str | None = None,
        why: str | None = None,
        scope: str | None = None,
        review_at: str | None = None,
        confirmed: bool = True,
        semantic_dedup: bool = True,
        actor: str = ACTOR_ENGINE,
        origin: str | None = None,
        valid_until: str | None = None,
    ) -> dict[str, Any]:
        """
        Saves a memory of the user. If the same fact already exists (same name or semantically
        almost identical) it is UPDATED instead of creating a duplicate.
        confirmed=False: inferred by the extractor (the user confirms it in the memory panel). Updating an existing
        memory never turns a confirmed memory back into an unconfirmed one; an explicit save confirms it.
        why: None = the "Why:" of the content; review_at: None = the default delay of the type (settings).
        semantic_dedup=False: only a memory with the same name is updated (photo memories: "where I put the keys" and
        "where I put the passport" read alike but are different facts).
        actor: who / what saved it, kept in the memory's history (history.ACTOR_*).
        origin: where it came from (helpers.ORIGINS; None = the actor's). A "document" one (SR26-32) is saved unconfirmed
        and never as a rule, and never changes a memory that is not itself an unverified document one.
        EV-4: the fact is dated as of today; valid_until (None = the limit its text states, memory_dating.stamp; "" = none).
        """
        from engine.memory.memory_dating import stamp

        origin = normalize_origin(origin, actor)
        document = origin == ORIGIN_DOCUMENT
        confirmed = confirmed and not document
        memory_type = normalize_type(memory_type)
        memory_type = DOCUMENT_TYPE if document and memory_type == "feedback" else memory_type
        name = slugify(name or description)
        content, description = content.strip(), description.strip()
        why = (" ".join(str(why).split())[:300] if why else None) or why_from_content(content)
        embedding = await self._embed(embedding_text(name, description, content))

        same_name = self.get_by_name(name, user_id)
        existing = same_name or (self._find_semantic_duplicate(embedding, user_id) if semantic_dedup else None)
        if existing and document and not unverified_document(existing):
            existing = None                              # a new memory beside it: the other one stays as it is
        if existing:
            # An inferred update keeps the reason already recorded; an explicit save replaces it and confirms
            replace_why = bool(why) and (confirmed or not existing.get("why"))
            return self.update(existing["id"], content=content, description=description,
                               memory_type=memory_type, embedding=embedding, why=why if replace_why else None,
                               confirmed=True if confirmed and not existing.get("confirmed", 1) else None,
                               actor=actor, action="updated" if same_name else "merged", as_of=date.today().isoformat(),
                               valid_until=valid_until)

        if review_at is None:
            review_at = default_review_at(memory_type, description, content, self.review_days_fact,
                                          self.review_days_feedback)
        memory_id, now = new_id(), utc_now_iso()
        unique_name = self._unique_name(name, user_id)      # outside the transaction (it runs a query itself)
        as_of, limit = stamp(description, content)
        with self._db.transaction() as conn:
            rowid = conn.execute(
                """INSERT INTO memories (id, name, type, description, content, embedding,
                                         source_conversation_id, user_id, created_at, updated_at,
                                         why, scope, review_at, confirmed, origin, as_of, valid_until)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (memory_id, unique_name, memory_type, description, content,
                 json.dumps(embedding) if embedding else None, source_conversation_id, user_id, now, now,
                 why, normalize_scope(scope), review_at or None, 1 if confirmed else 0, origin, as_of,
                 limit if valid_until is None else valid_until or None),
            ).lastrowid
            history.record(conn, memory_id, "created", actor, always=True)
        self._vectors.appended(user_id, memory_id, rowid, embedding or None)   # the matrix patched, not rebuilt
        self._write_mirror(user_id, unique_name)
        return self.get(memory_id)

    def update(
        self,
        memory_id: str,
        content: str | None = None,
        description: str | None = None,
        memory_type: str | None = None,
        embedding: list[float] | None = None,
        why: str | None = None,
        scope: str | None = None,
        review_at: str | None = None,
        confirmed: bool | None = None,
        actor: str = ACTOR_ENGINE,
        action: str = "edited",
        as_of: str | None = None,
        valid_until: str | None = None,
    ) -> dict[str, Any] | None:
        """Changes the given fields (None = as it is); a change of what the user sees is a version (history.py). The
        origin is kept; an unverified document memory is confirmed or made a rule only by the user (gated_change).
        EV-4: a text given is dated as of today, and a changed text's limit is read again from it (as_of / valid_until
        given: those; "" = none)."""
        confirmed, memory_type = gated_change(lambda: self.get(memory_id), actor, confirmed, memory_type)
        if content is not None and (as_of is None or valid_until is None):
            from engine.memory.memory_dating import stamp

            stated, limit = stamp(description or "", content)
            changed = content != ((self.get(memory_id) or {}).get("content"))
            as_of = as_of or stated
            valid_until = valid_until if valid_until is not None else limit or ("" if changed else None)
        fields: dict[str, Any] = {}
        if as_of is not None:
            fields["as_of"] = as_of or None
        if valid_until is not None:
            fields["valid_until"] = valid_until or None
        if why is not None:
            fields["why"] = " ".join(str(why).split())[:300] or None
        if scope is not None:
            fields["scope"] = normalize_scope(scope)
        if review_at is not None:
            fields["review_at"] = review_at or None          # "" = no review date
        if confirmed is not None:
            fields["confirmed"] = 1 if confirmed else 0
        if content is not None:
            fields["content"] = content
        if description is not None:
            fields["description"] = description
        if memory_type is not None:
            fields["type"] = normalize_type(memory_type)
        if embedding is not None:
            fields["embedding"] = json.dumps(embedding)
        if fields:
            fields["updated_at"] = utc_now_iso()
            assignments = ", ".join(f"{k} = ?" for k in fields)
            tracked = any(field in fields for field in history.FIELDS)
            with self._db.transaction() as conn:
                if tracked:
                    history.ensure_earlier(conn, memory_id)          # a memory of before: its state then first
                conn.execute(f"UPDATE memories SET {assignments} WHERE id = ?", (*fields.values(), memory_id))
                if tracked:
                    history.record(conn, memory_id, action, actor)
        memory = self.get(memory_id)
        if embedding is not None:                       # text-only edits leave the matrix as it is (I218 P1-6)
            self._vectors.replaced(memory["user_id"], memory_id, embedding) if memory else self._vectors.invalidate()
        if memory and fields:
            self._write_mirror(memory["user_id"], memory["name"])
        return memory

    async def update_and_reembed(self, memory_id: str, actor: str = ACTOR_ENGINE, action: str = "edited",
                                 **fields: Any) -> dict[str, Any] | None:
        """Update from the interface or a tool: also recomputes the embedding."""
        current = self.get(memory_id)
        if not current:
            return None
        merged = {**current, **{k: v for k, v in fields.items() if v is not None}}
        embedding = await self._embed(embedding_text(merged["name"], merged["description"], merged["content"]))
        return self.update(memory_id, content=fields.get("content"), description=fields.get("description"),
                           memory_type=fields.get("type"), embedding=embedding, why=fields.get("why"),
                           scope=fields.get("scope"), review_at=fields.get("review_at"),
                           confirmed=fields.get("confirmed"), actor=actor, action=action,
                           valid_until=fields.get("valid_until"))

    def confirm(self, memory_id: str, actor: str = ACTOR_USER) -> dict[str, Any] | None:
        """The user confirmed an inferred memory (memory panel): it becomes a confirmed memory."""
        return self.update(memory_id, confirmed=True, actor=actor, action="confirmed", as_of=date.today().isoformat())

    def keep(self, memory_id: str, today: date | None = None, actor: str = ACTOR_USER) -> dict[str, Any] | None:
        """
        The user kept a memory whose review date has passed: the next review moves forward by the delay of its
        type (from today); a memory without a delay (identity fact, delays set to 0) gets no review date.
        Keeping it also confirms it.
        """
        current = self.get(memory_id)
        if not current:
            return None
        review_at = default_review_at(current["type"], current["description"], current["content"],
                                      self.review_days_fact, self.review_days_feedback, today)
        return self.update(memory_id, review_at=review_at or "", confirmed=True, actor=actor, action="kept",
                           as_of=(today or date.today()).isoformat())

    def delete(self, memory_id_or_name: str, user_id: str | None = None, actor: str = ACTOR_ENGINE,
               action: str = "deleted") -> bool:
        """Deletes a memory of the given user (by id or by name); its history keeps it, so it can be restored."""
        with self._db.transaction() as conn:
            rows = [(row[0], row[1]) for row in conn.execute(
                "SELECT id, rowid FROM memories WHERE (id = ? OR name = ?) AND user_id IS ?",
                (memory_id_or_name, memory_id_or_name, user_id))]
            for row_id, _ in rows:
                history.record(conn, row_id, action, actor, always=True)    # as it was, before it goes
            conn.executemany("DELETE FROM memories WHERE id = ?", [(row_id,) for row_id, _ in rows])
            if rows:
                history.prune_deleted(conn, user_id)
        deleted = bool(rows)
        if deleted:
            self._vectors.removed(user_id, rows)
            self._write_mirror(user_id)
        return deleted

    async def restore(self, memory_id: str, version: int, user_id: str | None,
                      actor: str = ACTOR_USER) -> dict[str, Any] | None:
        """
        The user's explicit restore of an older version of their memory (a deleted one comes back with the same id).
        Every kept field returns as it was then (the name only when it is free); the embedding is recomputed; the
        restore is itself a version ("restored", "from version N"). None: no such version of this user's memory.
        """
        old = self.history.version(memory_id, version, user_id)
        current = self.get(memory_id)
        if old is None or (current is not None and current["user_id"] != user_id):
            return None
        name = old["name"]
        if current is None or name != current["name"]:
            taken = self.get_by_name(name, user_id)
            name = name if taken is None or taken["id"] == memory_id else (current or {}).get("name") or \
                self._unique_name(name, user_id)
        embedding = await self._embed(embedding_text(name, old["description"], old["content"]))
        origin = old.get("origin") or (current or {}).get("origin") or ORIGIN_UNKNOWN     # as it was then
        values = (name, old["type"], old["description"], old["content"], old["why"], old["scope"], old["review_at"],
                  old["confirmed"], origin, old["as_of"], old["valid_until"], json.dumps(embedding) if embedding else None,
                  utc_now_iso())
        created_at = self.history.first_at(memory_id) or values[-1] if current is None else None
        with self._db.transaction() as conn:
            if current is None:
                rowid = conn.execute(
                    """INSERT INTO memories (id, name, type, description, content, why, scope, review_at, confirmed,
                                             origin, as_of, valid_until, embedding, updated_at, created_at,
                                             source_conversation_id, user_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (memory_id, *values, created_at,
                     old["source_conversation_id"], user_id)).lastrowid
            else:
                conn.execute("""UPDATE memories SET name = ?, type = ?, description = ?, content = ?, why = ?,
                                       scope = ?, review_at = ?, confirmed = ?, origin = ?, as_of = ?, valid_until = ?,
                                       embedding = ?, updated_at = ? WHERE id = ?""", (*values, memory_id))
            history.record(conn, memory_id, "restored", actor, detail=f"from version {int(version)}", always=True)
        if current is None:
            self._vectors.appended(user_id, memory_id, rowid, embedding or None)
        elif embedding:
            self._vectors.replaced(user_id, memory_id, embedding)
        else:
            self._vectors.invalidate()
        self._write_mirror(user_id, name)
        return self.get(memory_id)

    def _unique_name(self, name: str, user_id: str | None) -> str:
        """Names are unique per user (index idx_memories_user_name): another user's memory never renames this one."""
        candidate, counter = name, 2
        while self._db.query("SELECT 1 FROM memories WHERE name = ? AND user_id IS ?", (candidate, user_id)):
            candidate = f"{name}-{counter}"
            counter += 1
        return candidate

    def _find_semantic_duplicate(self, embedding: list[float] | None, user_id: str | None) -> dict[str, Any] | None:
        if not embedding:
            return None
        scores = self._vectors.scores(user_id, embedding)
        if scores is not None:
            best_id, best_score = None, 0.0
            for memory_id, score in scores:
                if score > best_score:
                    best_id, best_score = memory_id, score
            return self.get(best_id) if best_id is not None and best_score >= DUPLICATE_SIMILARITY else None
        best, best_score = None, 0.0
        for row in self._rows_with_embedding(user_id):
            score = cosine_similarity(embedding, json.loads(row["embedding"]))
            if score > best_score:
                best, best_score = row, score
        return _row_to_dict(best) if best is not None and best_score >= DUPLICATE_SIMILARITY else None

    # ------------------------------------------------------------------ #
    # Reading and search
    # ------------------------------------------------------------------ #

    def get(self, memory_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM memories WHERE id = ?", (memory_id,))
        return _row_to_dict(rows[0]) if rows else None

    def get_by_name(self, name: str, user_id: str | None = None) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM memories WHERE name = ? AND user_id IS ?", (name, user_id))
        return _row_to_dict(rows[0]) if rows else None

    def list_all(self, user_id: str | None = None) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT * FROM memories WHERE user_id IS ? ORDER BY type, updated_at DESC", (user_id,))
        return [_row_to_dict(r) for r in rows]

    def dated_memories(self, user_id: str | None = None) -> list[dict[str, Any]]:
        """The project and user memories without their vectors: what dates and name corrections are read from."""
        rows = self._db.query(
            """SELECT id, name, type, description, content, created_at, updated_at, last_used_at, use_count, user_id,
                      why, scope, review_at, confirmed, source_conversation_id, origin, as_of, valid_until
               FROM memories WHERE type IN ('project', 'user') AND user_id IS ?""", (user_id,))
        return [_row_to_dict(row) for row in rows]

    def _rows_with_embedding(self, user_id: str | None):
        return self._db.query("SELECT * FROM memories WHERE embedding IS NOT NULL AND user_id IS ?", (user_id,))

    def index_text(self, user_id: str | None = None) -> str:
        """
        Compact index (like MEMORY.md) always present in the context. Stable: the most recently written
        memories plus every rule of the user (feedback, up to FEEDBACK_INDEX_MAX: a rule never falls out because
        newer facts were written), in order of creation; searches (use counts) never change it, so the prompt
        prefix stays the same. memory.plan_dates (`plan_labels`): a plan's line says its dates and whether it has
        begun (engine/memory/plan_dates.py; it changes only on the days a plan starts or ends), a superseded memory
        is left out.
        """
        rows = self._db.query(
            """SELECT name, type, description, content, created_at, origin, confirmed, valid_until FROM memories
               WHERE user_id IS ? AND rowid IN (
                   SELECT rowid FROM (SELECT rowid FROM memories WHERE user_id IS ?
                                      ORDER BY updated_at DESC, rowid DESC LIMIT ?)
                   UNION
                   SELECT rowid FROM (SELECT rowid FROM memories WHERE user_id IS ? AND type = 'feedback'
                                      ORDER BY updated_at DESC, rowid DESC LIMIT ?))
               ORDER BY created_at, rowid""",
            (user_id, user_id, INDEX_MAX_ENTRIES, user_id, FEEDBACK_INDEX_MAX),
        )
        if self.dated:                                   # memory.dated_memory: an expired fact is left out (EV-4)
            from engine.memory.memory_dating import expired

            rows = [r for r in rows if not expired(r)]
        if not self.plan_labels:
            return "\n".join(index_line(r) for r in rows)
        from engine.memory.plan_dates import plan_label, superseded

        today = date.today()
        lines = [(r, plan_label(dict(r), today)) for r in rows if not superseded(dict(r))]
        return "\n".join(index_line(r, label) for r, label in lines)

    async def search(self, query: str, top_k: int = 6, min_similarity: float = 0.45, user_id: str | None = None,
                     mark_used: bool = True) -> list[dict[str, Any]]:
        """
        The user's memories most relevant to the request (semantic, with a text fallback).
        mark_used=False for internal lookups (the memory extractor): they do not count as uses.
        """
        if not query.strip():
            return []
        if self.files is not None:                    # a hand edit of a memory file counts from this search on
            await self.files.sync(user_id)
        results: list[dict[str, Any]] = []
        embedding = await self._embed(embedding_prompts.query_text(self._embedding_model, query))
        if embedding:
            results = self._search_semantic(embedding, top_k, min_similarity, user_id,   # cold rebuild off the loop
                                            await self._vectors.scores_async(user_id, embedding))
        if not results:
            results = self._search_text(query, top_k, user_id)
        if mark_used:
            self._mark_used([r["id"] for r in results])
        return results

    def _search_semantic(self, embedding: list[float], top_k: int, min_similarity: float,
                         user_id: str | None, scores: Any = False) -> list[dict[str, Any]]:
        scores = self._vectors.scores(user_id, embedding) if scores is False else scores
        if scores is None:            # no cached matrix possible (e.g. vectors of different sizes): row by row
            scored = [(cosine_similarity(embedding, json.loads(row["embedding"])), row) for row in self._rows_with_embedding(user_id)]
            scored = sorted((s for s in scored if s[0] >= min_similarity), key=lambda s: s[0], reverse=True)
            return [_row_to_dict(row, score) for score, row in scored[:top_k]]
        best = sorted((s for s in scores if s[1] >= min_similarity), key=lambda s: s[1], reverse=True)[:top_k]
        if not best:
            return []
        placeholders = ", ".join("?" for _ in best)
        rows = {row["id"]: row for row in self._db.query(
            f"SELECT * FROM memories WHERE id IN ({placeholders})", tuple(memory_id for memory_id, _ in best))}
        return [_row_to_dict(rows[memory_id], score) for memory_id, score in best if memory_id in rows]

    def invalidate_cache(self) -> None:
        """After writes made outside this class (e.g. the embedding migration): the vectors are read again."""
        self._vectors.invalidate()

    def _search_text(self, query: str, top_k: int, user_id: str | None) -> list[dict[str, Any]]:
        match = fts_query(query)
        if not match:
            return []
        rows = self._db.query(
            """SELECT m.* FROM memories_fts f JOIN memories m ON m.rowid = f.rowid
               WHERE memories_fts MATCH ? AND m.user_id IS ? ORDER BY rank LIMIT ?""",
            (match, user_id, top_k),
        )
        return [_row_to_dict(r) for r in rows]

    def _mark_used(self, memory_ids: list[str]) -> None:
        if not memory_ids:
            return
        with self._db.transaction() as conn:
            conn.executemany(
                "UPDATE memories SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                [(utc_now_iso(), mid) for mid in memory_ids],
            )
