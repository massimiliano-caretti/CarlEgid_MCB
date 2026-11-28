"""
Migration of the embeddings when the model changes (e.g. nomic-embed-text -> bge-m3).

Vectors of different models cannot be compared (their size changes too),
so when the model changes:
  - long-term memories, skills and indexed chat exchanges are recomputed
  - the document index is emptied and rebuilt in the background
The model in use is recorded in the `meta` table.
"""

from __future__ import annotations

import json
import logging
from array import array
from contextlib import nullcontext

from engine.core.i18n import msg
from engine.memory.conversation_recall import EMBED_BATCH
from engine.memory.long_term_memory import embedding_text
from engine.memory.skill_library import embedding_text as skill_embedding_text
from engine.core.service_views import ChatContext, ConversationStorage
from engine.storage import space_routing
from engine.storage.chat_spaces import chat_space


logger = logging.getLogger(__name__)

META_KEY = "embedding_model"


def stored_embedding_model(services: ConversationStorage) -> str | None:
    rows = services.database.query("SELECT value FROM meta WHERE key = ?", (META_KEY,))
    return rows[0]["value"] if rows else None


def record_embedding_model(services: ConversationStorage, model: str) -> None:
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (META_KEY, model))


async def migrate_embeddings_if_needed(services: ChatContext, progress=None) -> bool:
    """Recomputes all the embeddings if the configured model differs from the one used so far."""
    current = services.settings.memory.embedding_model
    previous = stored_embedding_model(services)
    if previous == current:
        return False
    database, client = services.database, services.ollama
    logger.info("Embedding model changed (%s -> %s): recomputing the vectors", previous, current)

    spaces = database.spaces() if space_routing.routed(database) else [None]   # every chat space's memories and
    for space in spaces:                                                         # exchanges (storage.chat_spaces)
        with chat_space(space) if space else nullcontext():
            await _memories(database, client, current, progress)

    for row in database.query("SELECT id, name, description, when_to_use FROM skills"):
        vector = (await client.embed(current, [skill_embedding_text(row["name"], row["description"], row["when_to_use"])]))[0]
        with database.transaction() as conn:
            conn.execute("UPDATE skills SET embedding = ? WHERE id = ?", (json.dumps(vector), row["id"]))

    for space in spaces:
        with chat_space(space) if space else nullcontext():
            await _exchanges(database, client, current, progress)

    # Documents: the index is emptied (it will be rebuilt with the new model)
    with database.transaction() as conn:
        conn.execute("DELETE FROM knowledge_chunks")
        conn.execute("DELETE FROM knowledge_files")
        conn.execute("UPDATE knowledge_sources SET status = 'to reindex', file_count = 0, chunk_count = 0")
    knowledge = services.knowledge                     # None: a profile without documents
    for store in (knowledge, services.long_term_memory, getattr(services, "skills", None),
                  getattr(services, "recall", None)):                                        # old model's vectors
        if store is not None:
            store.invalidate_cache()
    for source in knowledge.all_sources() if knowledge is not None else []:
        await knowledge.index_source(source["id"], progress)

    record_embedding_model(services, current)
    logger.info("Embedding migration completed")
    return True


async def _memories(database, client, current: str, progress) -> None:
    """The long-term memories of the current chat space embedded again."""
    memories = database.query("SELECT id, name, description, content FROM memories")
    for number, row in enumerate(memories, 1):
        if progress:
            await progress(msg("Memories: {done}/{total}", done=number, total=len(memories)))
        vector = (await client.embed(current, [embedding_text(row["name"], row["description"], row["content"])]))[0]
        with database.transaction() as conn:
            conn.execute("UPDATE memories SET embedding = ? WHERE id = ?", (json.dumps(vector), row["id"]))


async def _exchanges(database, client, current: str, progress) -> None:
    """The chat exchanges (conversation recall) of the current chat space embedded again, in batches."""
    exchanges = database.query("SELECT id, text FROM conversation_exchanges")
    for start in range(0, len(exchanges), EMBED_BATCH):
        batch = exchanges[start:start + EMBED_BATCH]
        if progress:
            await progress(msg("Chats: {done}/{total}", done=start + len(batch), total=len(exchanges)))
        vectors = await client.embed(current, [row["text"] for row in batch])
        with database.transaction() as conn:
            conn.executemany("UPDATE conversation_exchanges SET embedding = ? WHERE id = ?",
                             [(array("f", vector).tobytes(), row["id"]) for row, vector in zip(batch, vectors)])
