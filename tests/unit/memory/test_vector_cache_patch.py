"""
I218 P1-6 engine/memory/vector_cache.py: the memory store's own writes patch the cached matrix (insert, embedding
change, delete) instead of dropping it, and the result is ALWAYS the matrix a full rebuild would read, bit for bit
(ids, order, values); a write made elsewhere meanwhile still forces a rebuild; text-only edits keep the matrix; a
cold rebuild from async code runs off the event loop.
"""

from __future__ import annotations

import asyncio
import random
import time

import numpy as np

from engine.memory.long_term_memory import LongTermMemory
from engine.memory.vector_cache import EmbeddingMatrixCache

SIZE = 16


class RandomEmbeddings:
    def __init__(self, seed: int = 1):
        self.rng = random.Random(seed)

    async def embed(self, model, texts):
        return [[self.rng.uniform(-1, 1) for _ in range(SIZE)] for _ in texts]


def _rebuilt(database, user_id):
    return EmbeddingMatrixCache(database, "memories")._entry(user_id)


def _assert_same(memory, database, user_id):
    cached = memory._vectors._entries.get(memory._vectors._key(user_id))   # keyed per chat space when spaces are on
    fresh = _rebuilt(database, user_id)
    if cached is None:                                   # dropped: the next search rebuilds it (the old behaviour)
        return False
    assert cached.ids == fresh.ids and cached.rowids == fresh.rowids
    assert np.array_equal(cached.matrix, fresh.matrix)
    assert cached.signature == fresh.signature
    return True


def test_random_writes_keep_the_cached_matrix_equal_to_a_rebuild(services):
    database = services.database
    memory = LongTermMemory(database, RandomEmbeddings(), "embed")
    rng = random.Random(4)
    query = [1.0] * SIZE
    names: list[str] = []
    patched = 0

    async def scenario():
        nonlocal patched
        for step in range(300):
            await memory.search("anything", user_id="alice")                     # builds / uses the matrix
            action = rng.random()
            if action < 0.5 or not names:
                name = f"fact-{step}"
                await memory.save(f"content {step}", f"fact {step}", "user", name=name, user_id="alice", semantic_dedup=False)
                names.append(name)
            elif action < 0.7:
                target = memory.get_by_name(rng.choice(names), "alice")
                await memory.update_and_reembed(target["id"], content=f"new content {step}")
            elif action < 0.85:
                target = memory.get_by_name(rng.choice(names), "alice")
                memory.update(target["id"], description=f"text only {step}")    # the matrix is kept as it is
            else:
                memory.delete(names.pop(rng.randrange(len(names))), "alice")
            patched += _assert_same(memory, database, "alice")
            assert memory._vectors.scores("alice", query) == EmbeddingMatrixCache(database, "memories").scores("alice", query)

    asyncio.run(scenario())
    assert patched > 250                                 # almost every write patched instead of dropping the matrix


def test_a_write_made_elsewhere_meanwhile_forces_a_rebuild(services):
    database = services.database
    memory = LongTermMemory(database, RandomEmbeddings(), "embed")

    async def scenario():
        await memory.save("a", "a", "user", name="a", user_id="bob", semantic_dedup=False)
        await memory.search("x", user_id="bob")
        with database.transaction() as conn:              # another writer (an account cleanup, a migration)
            conn.execute("INSERT INTO memories (id, name, type, description, content, embedding, user_id, created_at, "
                         "updated_at) VALUES ('ext', 'ext', 'user', 'd', 'c', '[1, 2]', 'bob', 'x', 'x')")
        await memory.save("b", "b", "user", name="b", user_id="bob", semantic_dedup=False)

    asyncio.run(scenario())
    assert memory._vectors._entries.get(memory._vectors._key("bob")) is None   # not patched over an unknown change: rebuilt next time
    assert "ext" in _rebuilt(database, "bob").ids


def test_a_cold_rebuild_runs_off_the_event_loop(services):
    database = services.database
    rng = random.Random(2)
    import json
    with database.transaction() as conn:
        conn.executemany("INSERT INTO memories (id, name, type, description, content, embedding, user_id, created_at, "
                         "updated_at) VALUES (?, ?, 'user', 'd', 'c', ?, 'carol', 'x', 'x')",
                         [(f"m{i}", f"m{i}", json.dumps([rng.random() for _ in range(1024)])) for i in range(3000)])
    cache = EmbeddingMatrixCache(database, "memories")

    async def main():
        gaps, last = [], time.monotonic()

        async def heartbeat():
            nonlocal last
            while True:
                await asyncio.sleep(0.005)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        beat = asyncio.create_task(heartbeat())
        await asyncio.sleep(0.02)
        started = time.monotonic()
        found = await cache.scores_async("carol", [1.0] * 1024)
        elapsed = time.monotonic() - started
        beat.cancel()
        return found, max(gaps), elapsed

    for _ in range(3):                                   # a rebuild ON the loop fails every attempt; a loaded
        cache = EmbeddingMatrixCache(database, "memories")   # machine's scheduling delay fails one at most (cold each)
        found, worst_gap, elapsed = asyncio.run(main())
        if worst_gap < max(0.1, elapsed / 3):
            break
    assert len(found) == 3000
    assert worst_gap < max(0.1, elapsed / 3)             # the loop kept ticking during the rebuild
