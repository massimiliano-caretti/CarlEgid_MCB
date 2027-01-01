"""
I218 P1-6 (recall part) engine/memory/exchange_vectors.py: the past-chats recall keeps its normalised matrix per
user instead of decoding every exchange at each search, and its results stay EXACTLY the old search's (same hits,
same scores, same order) through indexing, late answers re-indexed in place, hidden questions, deleted chats,
vectors of another size and writes made elsewhere; its own writes patch the matrix instead of rebuilding it.
"""

from __future__ import annotations

import asyncio
import random
import re

import numpy as np
import pytest

from engine.llm.backends import embedding_prompts
from engine.memory.conversation_recall import LEXICAL_BOOST, ConversationRecall
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database

SIZE = 12
OLD = "2020-01-01T00:00:00+00:00"


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "carlegid.db")
    yield db
    db.close()


class Embeddings:
    """Deterministic per text; `size` and `salt` can change (another model, a re-embedding)."""

    def __init__(self):
        self.size, self.salt, self.calls = SIZE, 0, 0

    async def embed(self, model, texts):
        self.calls += 1
        return [list(np.random.default_rng(abs(hash((text, self.salt))) % 2 ** 32).uniform(-1, 1, self.size))
                for text in texts]


async def old_search(db, client, model, query, user_id, top_k=5, exclude_conversation_id=None):
    """The search before the cache (HEAD 4c39a3c5), verbatim."""
    rows = db.query(
        """SELECT e.conversation_id, e.text, e.embedding, e.user_seq, c.title, c.updated_at FROM conversation_exchanges e
           JOIN conversations c ON c.id = e.conversation_id
           JOIN messages q ON q.conversation_id = e.conversation_id AND q.seq = e.user_seq AND q.hidden = 0
           WHERE e.user_id IS ? AND e.conversation_id IS NOT ?""", (user_id, exclude_conversation_id))
    if not rows:
        return []
    vector = np.array((await client.embed(model, [embedding_prompts.query_text(model, query[:2000])]))[0],
                      dtype=np.float32)
    vector /= np.linalg.norm(vector) + 1e-9
    vectors = [np.frombuffer(row["embedding"], dtype=np.float32) for row in rows]
    keep = [index for index, item in enumerate(vectors) if item.shape == vector.shape]
    if not keep:
        return []
    rows = [rows[index] for index in keep]
    matrix = np.array([vectors[index] for index in keep])
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9
    scores = matrix @ vector
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 3]
    results, seen = [], {}
    for index in np.argsort(-scores)[: top_k * 4]:
        row = rows[int(index)]
        lowered = row["text"].lower()
        score = float(scores[index]) + LEXICAL_BOOST * sum(1 for word in words if word in lowered)
        if seen.get(row["conversation_id"], 0) >= 2:
            continue
        seen[row["conversation_id"]] = seen.get(row["conversation_id"], 0) + 1
        results.append({"conversation_id": row["conversation_id"], "title": row["title"], "updated_at": row["updated_at"],
                        "text": row["text"], "score": round(score, 3)})
    results.sort(key=lambda item: item["score"], reverse=True)
    return results[:top_k]


def _age_messages(database):
    with database.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ?", (OLD,))


async def _same(recall, database, client, query, user_id, exclude=None):
    new = await recall.search(query, user_id, 5, exclude_conversation_id=exclude)
    old = await old_search(database, client, "fake", query, user_id, 5, exclude)
    assert new == old
    return new


def test_random_history_same_results_and_patched(database, monkeypatch):
    client = Embeddings()
    store = ConversationStore(database)
    recall = ConversationRecall(database, client, "fake")
    loads = []
    load = recall.vectors._load
    monkeypatch.setattr(recall.vectors, "_load", lambda *a: loads.append(1) or load(*a))
    rng = random.Random(7)
    words = "python server error docker kernel memory chart install model alpha".split()
    chats = {user: [store.create_conversation(user_id=user)["id"] for _ in range(3)] for user in ("alice", "bob")}
    questions: list[tuple[str, dict]] = []

    async def run():
        hits_seen = 0
        for step in range(120):
            action = rng.random()
            user = rng.choice(("alice", "bob"))
            if action < 0.45:                                       # a new exchange (sometimes still unanswered)
                chat = rng.choice(chats[user])
                question = store.add_message(chat, "user", " ".join(rng.choices(words, k=6)))
                questions.append((chat, question))
                if rng.random() < 0.8:
                    store.add_message(chat, "assistant", " ".join(rng.choices(words, k=10)))
                _age_messages(database)
                await recall.index_pending()
            elif action < 0.55 and questions:                       # a late answer: the exchange re-embedded in place
                chat, _ = rng.choice(questions)
                store.add_message(chat, "assistant", "late " + " ".join(rng.choices(words, k=5)))
                _age_messages(database)
                await recall.index_pending()
            elif action < 0.62 and questions:                       # a question hidden (edited / regenerated)
                _, question = rng.choice(questions)
                with database.transaction() as conn:
                    conn.execute("UPDATE messages SET hidden = 1 WHERE id = ?", (question["id"],))
            elif action < 0.65:                                     # a chat deleted (its exchanges with it)
                chat = chats[user].pop(0)
                store.delete_conversation(chat)
                questions[:] = [item for item in questions if item[0] != chat]
                chats[user].append(store.create_conversation(user_id=user)["id"])
            else:
                exclude = rng.choice(chats[user] + [None])
                hits_seen += len(await _same(recall, database, client, " ".join(rng.choices(words, k=3)), user,
                                             exclude))
        return hits_seen

    assert asyncio.run(run()) > 50

    assert len(loads) < 20, "the own writes patch the matrix: full rebuilds only after deletions (6 here)"


def test_reembedded_in_place_and_invalidated(database):
    client = Embeddings()
    store = ConversationStore(database)
    recall = ConversationRecall(database, client, "fake")
    chat = store.create_conversation(user_id="alice")["id"]
    for number in range(5):
        store.add_message(chat, "user", f"question {number} about docker")
        store.add_message(chat, "assistant", f"answer {number}")
    _age_messages(database)

    async def run():
        await recall.index_pending()
        await _same(recall, database, client, "docker question", "alice")
        # A write made elsewhere that changes only the vectors (same rowids, same count): the migration's case
        client.salt = 1
        rows = database.query("SELECT id, text FROM conversation_exchanges")
        vectors = await client.embed("fake", [row["text"] for row in rows])
        with database.transaction() as conn:
            conn.executemany("UPDATE conversation_exchanges SET embedding = ? WHERE id = ?",
                             [(np.asarray(v, dtype=np.float32).tobytes(), row["id"]) for row, v in zip(rows, vectors)])
        recall.invalidate_cache()
        await _same(recall, database, client, "docker question", "alice")
        # Another embedding model's size for some rows: they are not compared, the others still are
        client.size = SIZE + 4
        store.add_message(chat, "user", "a question embedded by the new model")
        store.add_message(chat, "assistant", "its answer")
        _age_messages(database)
        await recall.index_pending()
        assert await _same(recall, database, client, "new model question", "alice")
        client.size = SIZE
        assert len(await _same(recall, database, client, "docker question", "alice")) == 2   # two per chat

    asyncio.run(run())


def test_no_rows_no_embedding_request(database):
    client = Embeddings()
    recall = ConversationRecall(database, client, "fake")
    assert asyncio.run(recall.search("anything", "alice")) == []
    assert client.calls == 0
