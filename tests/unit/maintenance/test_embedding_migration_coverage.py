"""
CRIT-13 (owner's finding 2026-12-19, P1): with the embedding model unavailable the migration reported success and
the document source "ready" with 0 chunks (engine/maintenance/embedding_migration.py emptied the index first and the
rebuild swallowed every file's error). Now the new vectors are built aside, their coverage checked, the progress kept
in a persistent queue, and the switch made in one transaction only when every item is covered.
"""

from __future__ import annotations

import asyncio
import json
from array import array
from pathlib import Path

from engine.maintenance import embedding_migration as migration
from engine.maintenance.embedding_migration import migrate_embeddings_if_needed, record_embedding_model, stored_embedding_model

DOCUMENT = ("# Boiler\n\nThe boiler of the house is serviced every year in October by the technician of the "
            "heating company, who checks the burner, the flue and the pressure of the circuit.\n") * 3


class Embedder:
    """The embedding model: `size` numbers per text, unavailable while `down` (or after `budget` texts)."""

    def __init__(self, size: int):
        self.size, self.down, self.budget, self.texts = size, False, None, 0

    async def embed(self, model, texts):
        if self.down or (self.budget is not None and self.texts + len(texts) > self.budget):
            raise ConnectionError(f"the embedding model {model} is not available")
        self.texts += len(texts)
        return [[1.0] + [0.25] * (self.size - 1) for _ in texts]


def _setup(services, tmp_path, monkeypatch, memory: bool = True) -> tuple[Embedder, dict]:
    old = Embedder(3)
    monkeypatch.setattr(services.ollama, "embed", old.embed)
    folder = tmp_path / "documents"
    folder.mkdir()
    for number in range(3):
        (folder / f"boiler_{number}.md").write_text(DOCUMENT.replace("Boiler", f"Boiler {number}"), encoding="utf-8")
    source = services.knowledge.add_source(str(folder), None)
    asyncio.run(services.knowledge.index_source(source["id"]))
    with services.database.transaction() as conn:
        conn.execute("DELETE FROM memories" if not memory else "INSERT INTO memories (id, user_id, name, description, type, content, embedding, created_at, "
                     "updated_at) VALUES ('m1', NULL, 'boiler', 'when the boiler is serviced', 'fact', 'October', ?, "
                     "'2026-01-01', '2026-01-01')", () if not memory else (json.dumps([0.5, 0.5, 0.5]),))
    record_embedding_model(services, "old-embedder")
    services.settings.memory.embedding_model = "new-embedder"
    new = Embedder(4)
    monkeypatch.setattr(services.ollama, "embed", new.embed)
    return new, source


class Jobs:
    """The scheduler's system jobs, as registered."""

    def __init__(self):
        self.added = []

    def add_system_job(self, name, interval_s, action, run_soon=False):
        self.added.append((name, interval_s, action))


async def _idle(model) -> bool:
    return True


def _chunk_sizes(services) -> list[int]:
    return [len(row["embedding"]) for row in services.database.query("SELECT embedding FROM knowledge_chunks")]


def test_an_unavailable_model_never_reports_success_and_keeps_the_index(services, tmp_path, monkeypatch):
    """The owner's scenario: documents only (no memory, no skill), the embedding model down."""
    new, source = _setup(services, tmp_path, monkeypatch, memory=False)
    chunks_before = _chunk_sizes(services)
    assert chunks_before and set(chunks_before) == {3 * 4}
    new.down = True
    jobs = Jobs()
    monkeypatch.setattr(services, "scheduler", jobs)
    assert asyncio.run(migrate_embeddings_if_needed(services)) is False
    assert stored_embedding_model(services) == "old-embedder"             # not switched: retried later
    assert _chunk_sizes(services) == chunks_before                       # the index is still there (full text works)
    row = services.knowledge.get_source(source["id"])
    assert row["chunk_count"] == len(chunks_before) and row["file_count"] == 3
    pending = migration.pending(services)
    assert pending["target"] == "new-embedder" and pending["attempts"] == 1 and "not available" in pending["error"]

    assert [name for name, _, _ in jobs.added] == ["Embedding migration"]   # the failure registered its retry

    new.down = False                                                      # the model is back: the retry completes
    if getattr(services, "residency", None) is not None:
        monkeypatch.setattr(services.residency, "can_run_background", _idle)
    assert asyncio.run(jobs.added[0][2]()) is True
    assert stored_embedding_model(services) == "new-embedder"
    assert set(_chunk_sizes(services)) == {4 * 4} and len(_chunk_sizes(services)) == len(chunks_before)
    assert migration.pending(services) is None
    assert not migration.staging_path(services).exists()
    assert asyncio.run(migrate_embeddings_if_needed(services)) is False   # nothing left to do


def test_a_model_failing_half_way_switches_nothing_and_resumes_where_it_stopped(services, tmp_path, monkeypatch):
    new, _ = _setup(services, tmp_path, monkeypatch)
    total = len(_chunk_sizes(services)) + 1                               # the chunks and the memory
    new.budget = total - 1                                                # it fails on the last batch
    assert asyncio.run(migrate_embeddings_if_needed(services)) is False
    assert set(_chunk_sizes(services)) == {3 * 4}                         # nothing switched: one model at a time
    (memory,) = services.database.query("SELECT embedding FROM memories WHERE id = 'm1'")
    assert len(json.loads(memory["embedding"])) == 3
    done_before = new.texts
    new.budget = None
    assert asyncio.run(migrate_embeddings_if_needed(services)) is True
    assert new.texts - done_before < total                                # the staged vectors were kept, not redone
    assert set(_chunk_sizes(services)) == {4 * 4}


def test_an_item_changed_during_the_migration_is_embedded_again(services, tmp_path, monkeypatch):
    new, _ = _setup(services, tmp_path, monkeypatch)
    new.budget = 1                                                        # one text embedded, then the model stops
    asyncio.run(migrate_embeddings_if_needed(services))
    with services.database.transaction() as conn:                         # meanwhile the memory is edited
        conn.execute("UPDATE memories SET content = 'November' WHERE id = 'm1'")
    new.budget = None
    assert asyncio.run(migrate_embeddings_if_needed(services)) is True
    staged_texts = new.texts
    assert staged_texts >= 2
    (memory,) = services.database.query("SELECT embedding FROM memories WHERE id = 'm1'")
    assert len(json.loads(memory["embedding"])) == 4


def test_the_queue_survives_a_restart(services, tmp_path, monkeypatch):
    """The staged vectors live in their own file beside the database (data/cache), the pending row in `meta`."""
    new, _ = _setup(services, tmp_path, monkeypatch)
    new.budget = 2
    asyncio.run(migrate_embeddings_if_needed(services))
    staged = migration.staging_path(services)
    assert staged.is_file() and Path(staged).parent.name == "cache"
    state = migration.pending(services)
    assert 1 <= state["covered"] < state["total"]                        # the memory staged, the chunks waiting
    assert (staged.stat().st_mode & 0o777) == 0o600                      # vectors of private texts


def test_chat_exchanges_are_switched_with_the_rest(services, tmp_path, monkeypatch):
    new, _ = _setup(services, tmp_path, monkeypatch)
    conversation_id = services.conversations.create_conversation(user_id="alice")["id"]
    message = services.conversations.add_message(conversation_id, "user", "q")
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO conversation_exchanges (id, conversation_id, user_id, user_seq, text, embedding, "
                     "created_at) VALUES ('x1', ?, 'alice', ?, 'User: q', ?, '2026-01-01')",
                     (conversation_id, message["seq"], array("f", [0.3] * 3).tobytes()))
    assert asyncio.run(migrate_embeddings_if_needed(services)) is True
    (row,) = services.database.query("SELECT embedding FROM conversation_exchanges WHERE id = 'x1'")
    assert len(row["embedding"]) == 4 * 4
