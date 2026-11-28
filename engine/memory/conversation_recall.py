"""
Search in past conversations ("how did we solve that problem?").

Every exchange (the user's question + CarlEgid's final answer) is saved
with its embedding in the conversation_exchanges table. The search is by
meaning (cosine similarity) with a small boost for exact words, always
limited to the chats of the user who searches. Temporary chats are not
indexed; deleting a chat also removes its exchanges.

Indexing happens after every answer and, for older chats, in small
batches with a periodic job (index_pending).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from array import array
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from engine.core import persons
from engine.core.ids import new_id, utc_now_iso
from engine.llm.backends import embedding_prompts
from engine.llm.backends.ollama_client import OllamaClient
from engine.memory.exchange_vectors import ExchangeVectors
from engine.storage.database import Database

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 1500
MAX_ANSWER_CHARS = 2500
EMBED_BATCH = 16
LEXICAL_BOOST = 0.04
SNIPPET_CHARS = 500
UNANSWERED_GRACE = timedelta(minutes=15)      # a message without an answer is indexed on its own after this time
FORMER_LABEL = "CarlEgid:"                     # her label until 2026-11-05: rows indexed before keep it


def answer_label() -> str:
    """The speaker label of her answer (her name: persons.name()); the text of an exchange indexed without its
    answer ends with it."""
    return f"{persons.name(persons.MAIN)}:"


def exchange_text(question: str, answer: str) -> str:
    # Rows indexed before the conversion to English keep the old label "Utente:": the search works on both
    return f"User: {question.strip()[:MAX_QUESTION_CHARS]}\n{answer_label()} {answer.strip()[:MAX_ANSWER_CHARS]}".strip()


class ConversationRecall:
    def __init__(self, database: Database, client: OllamaClient, embedding_model: str):
        self._db = database
        self._client = client
        self._model = embedding_model
        self.vectors = ExchangeVectors(database)

    # ------------------------------------------------------------------ #
    # Indexing
    # ------------------------------------------------------------------ #

    def _pending(self, conversation_id: str | None, limit: int) -> list[dict[str, Any]]:
        """User messages not indexed yet, with the final answer that follows them."""
        condition = "AND m.conversation_id = ?" if conversation_id else ""
        label = answer_label().replace("'", "''")             # an SQL literal (her name from her person.json)
        # One query: the final answer of each question (last non-empty assistant message before the next question)
        rows = self._db.query(
            f"""SELECT m.conversation_id, m.seq, m.content, m.created_at, c.user_id,
                       (SELECT a.content FROM messages a
                         WHERE a.conversation_id = m.conversation_id AND a.seq > m.seq AND a.role = 'assistant'
                           AND a.hidden = 0 AND a.content != ''
                           AND a.seq < COALESCE((SELECT MIN(u.seq) FROM messages u
                                                  WHERE u.conversation_id = m.conversation_id AND u.seq > m.seq
                                                    AND u.role = 'user' AND u.hidden = 0), 9223372036854775807)
                         ORDER BY a.seq DESC LIMIT 1) AS answer
                FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE m.role = 'user' AND m.hidden = 0 AND c.temporary = 0 AND m.content != '' {condition}
                  AND NOT EXISTS (SELECT 1 FROM conversation_exchanges e
                                  WHERE e.conversation_id = m.conversation_id AND e.user_seq = m.seq
                                    AND e.text NOT LIKE '%' || char(10) || '{label}'
                                    AND e.text NOT LIKE '%' || char(10) || '{FORMER_LABEL}')
                  -- indexed before its answer arrived (late answer): indexed again once the answer exists
                  AND (NOT EXISTS (SELECT 1 FROM conversation_exchanges e
                                   WHERE e.conversation_id = m.conversation_id AND e.user_seq = m.seq)
                       OR answer IS NOT NULL)
                ORDER BY m.created_at DESC LIMIT ?""",
            ((conversation_id, limit) if conversation_id else (limit,)))
        pending = []
        recent = (datetime.now(timezone.utc) - UNANSWERED_GRACE).isoformat(timespec="seconds")
        for row in rows:
            if row["answer"] is None and row["created_at"] > recent:
                continue                                   # the answer is probably still arriving
            pending.append({**dict(row), "answer": row["answer"] or ""})
        return pending

    async def index_pending(self, conversation_id: str | None = None, limit: int = 48) -> int:
        """Indexes the missing exchanges (of one chat, in its space, or in batches of all, in every chat space:
        storage.chat_spaces). Returns how many it added."""
        from engine.storage import space_routing
        from engine.storage.chat_spaces import chat_space

        if conversation_id is not None or not space_routing.routed(self._db):
            return await self._index_here(conversation_id, limit)
        added = 0
        for space in self._db.spaces():
            with chat_space(space):
                added += await self._index_here(None, limit)
        return added

    async def _index_here(self, conversation_id: str | None, limit: int) -> int:
        """Indexes the missing exchanges of the current space (of one chat or, in batches, of all)."""
        pending = self._pending(conversation_id, limit)
        added = 0
        for start in range(0, len(pending), EMBED_BATCH):
            batch = pending[start:start + EMBED_BATCH]
            texts = [exchange_text(item["content"], item["answer"]) for item in batch]
            try:
                vectors = await self._client.embed(self._model, texts)
            except Exception as exc:
                logger.warning("Chat indexing failed: %s", exc)
                break
            with self._db.transaction() as conn:
                # The chat may have been deleted while the embeddings were computed: insert only if it still exists
                conn.executemany(
                    """INSERT INTO conversation_exchanges (id, conversation_id, user_id, user_seq, text, embedding, created_at)
                       SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM conversations WHERE id = ?)
                       ON CONFLICT(conversation_id, user_seq) DO UPDATE SET text = excluded.text, embedding = excluded.embedding""",
                    [(new_id(), item["conversation_id"], item["user_id"], item["seq"], text, array("f", vector).tobytes(), utc_now_iso(),
                      item["conversation_id"])
                     for item, text, vector in zip(batch, texts, vectors)])
                written = conn.execute(
                    """SELECT e.rowid, e.user_id FROM conversation_exchanges e JOIN json_each(?) j
                         ON e.conversation_id = json_extract(j.value, '$[0]') AND e.user_seq = json_extract(j.value, '$[1]')""",
                    (json.dumps([[item["conversation_id"], item["seq"]] for item in batch]),)).fetchall()
            for user_id in {row[1] for row in written}:
                self.vectors.written(user_id, [row[0] for row in written if row[1] == user_id])
            added += len(batch)
        return added

    def invalidate_cache(self) -> None:
        """The stored vectors were changed elsewhere (the embedding migration): the matrices are read again."""
        self.vectors.invalidate()

    # ------------------------------------------------------------------ #
    # Search
    # ------------------------------------------------------------------ #

    async def search(self, query: str, user_id: str | None, top_k: int = 5,
                     exclude_conversation_id: str | None = None) -> list[dict[str, Any]]:
        if not query.strip():
            return []
        # The light columns and the cached matrix off the loop (I218 P1-6: 205 ms of loop blocked at 5000 exchanges)
        rows = await asyncio.to_thread(self._visible, user_id, exclude_conversation_id)
        if not rows:
            return []
        vector = np.array((await self._client.embed(self._model, [embedding_prompts.query_text(self._model, query[:2000])]))[0],
                          dtype=np.float32)
        vector /= np.linalg.norm(vector) + 1e-9
        found = await asyncio.to_thread(self._scored, rows, user_id, vector, top_k * 4)
        if found is None:
            return []
        candidates, scores, order = found
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 3]
        results: list[dict[str, Any]] = []
        seen: dict[str, int] = {}
        for index in order:
            row = candidates[int(index)]
            lowered = row["text"].lower()
            score = float(scores[index]) + LEXICAL_BOOST * sum(1 for word in words if word in lowered)
            # at most two exchanges per chat: several different conversations are better
            if seen.get(row["conversation_id"], 0) >= 2:
                continue
            seen[row["conversation_id"]] = seen.get(row["conversation_id"], 0) + 1
            results.append({"conversation_id": row["conversation_id"], "title": row["title"], "updated_at": row["updated_at"],
                            "text": row["text"], "score": round(score, 3)})
        results.sort(key=lambda item: item["score"], reverse=True)
        return results[:top_k]

    def _visible(self, user_id: str | None, exclude_conversation_id: str | None) -> list:
        """The user's exchanges a search may return, without text and vector, in rowid order (blocking)."""
        # Exchanges whose question was later hidden (edited, regenerated, deleted) are not returned
        return self._db.query(
            """SELECT e.rowid, e.conversation_id, e.user_seq, c.title, c.updated_at FROM conversation_exchanges e
               JOIN conversations c ON c.id = e.conversation_id
               JOIN messages q ON q.conversation_id = e.conversation_id AND q.seq = e.user_seq AND q.hidden = 0
               WHERE e.user_id IS ? AND e.conversation_id IS NOT ? ORDER BY e.rowid""", (user_id, exclude_conversation_id))

    def _scored(self, rows: list, user_id: str | None, vector: np.ndarray,
                candidates: int) -> tuple[dict[int, dict[str, Any]], np.ndarray, np.ndarray] | None:
        """
        ({index: row with its text}, scores, the `candidates` best indexes) over `rows` (from _visible) with vectors
        of the query's size; None when there are none. Blocking: runs in a worker thread.
        """
        # Vectors of another embedding model (migration not finished) have another size: they cannot be compared
        group = self.vectors.group(user_id, vector.shape[0])
        if group is None:
            return None
        rowids = np.fromiter((row[0] for row in rows), dtype=np.int64, count=len(rows))
        positions = np.minimum(np.searchsorted(group.rowids, rowids), len(group.rowids) - 1)
        admitted = group.rowids[positions] == rowids
        if not admitted.any():
            return None
        positions = positions[admitted]
        rows = [row for row, keep in zip(rows, admitted.tolist()) if keep]
        # The same sub-matrix in the same order as a matrix built for this search alone: the same scores, bit for bit
        matrix = group.matrix if len(positions) == len(group.rowids) else group.matrix[positions]
        scores = matrix @ vector
        order = np.argsort(-scores)[:candidates]
        texts = dict(self._db.query(
            "SELECT rowid, text FROM conversation_exchanges WHERE rowid IN (SELECT value FROM json_each(?))",
            (json.dumps([rows[int(index)][0] for index in order]),)))
        return {int(index): {**dict(rows[int(index)]), "text": texts.get(rows[int(index)][0], "")}
                for index in order}, scores, order


def format_recall_hits(hits: list[dict[str, Any]]) -> str:
    """Results readable by the model: title, date, excerpt and reference to the chat."""
    blocks = []
    for number, hit in enumerate(hits, 1):
        excerpt = hit["text"] if len(hit["text"]) <= SNIPPET_CHARS * 2 else hit["text"][:SNIPPET_CHARS * 2] + "..."
        blocks.append(f"[{number}] Chat \"{hit['title']}\" (updated {hit['updated_at'][:10]}, relevance {hit['score']}, "
                      f"link: #/c/{hit['conversation_id']})\n{excerpt}")
    return "\n\n".join(blocks)
