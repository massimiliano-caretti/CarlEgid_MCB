"""The chat's BM25 index is built in a thread (first search of a long chat: up to 291 ms on the loop, 2026-10-24)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from engine.agents.virtual_context.index import IndexCache


class _Archive:
    def __init__(self, n):
        self.rows = [{"id": i, "text": f"chunk {i} timeout_ms value", "label": "", "path": ""} for i in range(1, n + 1)]

    def chunks(self, conversation_id, after_id=0):
        return [r for r in self.rows if r["id"] > after_id]


def test_two_searches_at_once_add_each_chunk_once():
    cache, archive = IndexCache(), _Archive(400)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: cache.get("c", archive), range(16)))
    index, meta = cache.get("c", archive)
    assert len(index.ids) == 400 == len(set(index.ids)) and len(meta) == 400


class _ShrinkingArchive(_Archive):
    def chunk_count(self, conversation_id, up_to_id):
        return sum(1 for r in self.rows if r["id"] <= up_to_id)


def test_chunks_of_a_deleted_branch_leave_the_index():
    # Review 2026-10-29: the index only grew, so an edited/regenerated branch came back through the recall
    cache, archive = IndexCache(), _ShrinkingArchive(10)
    cache.get("c", archive)
    archive.rows = [r for r in archive.rows if r["id"] <= 6]         # messages 7..10 deleted (ON DELETE CASCADE)
    index, meta = cache.get("c", archive)
    assert sorted(index.ids) == [1, 2, 3, 4, 5, 6] and sorted(meta) == [1, 2, 3, 4, 5, 6]
    archive.rows.append({"id": 11, "text": "new branch", "label": "", "path": ""})
    index, _ = cache.get("c", archive)
    assert sorted(index.ids) == [1, 2, 3, 4, 5, 6, 11]
