"""
FEAT-22 the vector-store contract (engine/knowledge/vector_stores/): the local index's store and an in-memory store
(tests/support/fake_vector_store.py, the contract's reference) answer the same search; the copies both ways are
idempotent and never delete on the side they read; a copy prunes only this computer's stale records; vectors of two
embedding models are never mixed; the PostgreSQL settings never carry a password in clear.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from engine.knowledge.vector_stores.contract import Scope, StoreUnavailable, normalised
from engine.knowledge.vector_stores.local_store import LocalVectorStore
from engine.knowledge.vector_stores.migration import copy_namespace, push_collection
from engine.knowledge.vector_stores.selection import origin_of, set_collection_store
from tests.support.fake_vector_store import FakeVectorStore
from tests.unit.knowledge.test_document_rag import FILLER, fake_vector, make_index, run, write

TOPICS = ["tomatoes need water in the evening", "the lease of the flat ends in March", "the boiler was serviced",
          "invoices of the suppliers are paid monthly", "the cat eats twice a day", "the car insurance renews in May"]


WORDS = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet", "kilo", "lima"]


def corpus(tmp_path: Path, distinct: bool = False, **options):
    """An index with a "Home" collection (folder home) and a folder outside it (work). distinct: a word of its own in
    every note, so no two chunks tie on a score (a server may order equal scores otherwise)."""
    index, client, database = make_index(tmp_path, **options)
    for n, text in enumerate(TOPICS * 2):
        own = f" {WORDS[n]} {WORDS[n]}" * (n + 1) if distinct else ""
        write(tmp_path / "home", f"note{n}.txt", f"{text}{own}. {FILLER[: 60 + n]}")
    write(tmp_path / "work", "office.txt", "The office boiler contract covers repairs. " + FILLER)
    home = index.add_source(str(tmp_path / "home"), None)
    work = index.add_source(str(tmp_path / "work"), None)
    for source in (home, work):
        run(index.index_source(source["id"]))
    collection = index.create_collection("Home", None)
    index.set_collection_sources(collection["id"], [home["id"]], None)
    return index, home, work, index.collection_row(collection["id"])


def query_vectors(index, *texts: str) -> list[np.ndarray]:
    return [normalised(fake_vector(index._query_prefix + text)) for text in texts]


# --------------------------------------------------------------------------- #
# The contract: the same answers from both stores
# --------------------------------------------------------------------------- #

def test_the_local_and_the_reference_store_answer_the_same_search(tmp_path):
    index, home, work, collection = corpus(tmp_path)
    local, fake, cid = LocalVectorStore(index), FakeVectorStore(), collection["id"]
    copied = run(copy_namespace(local, cid, fake, cid, index._model, origin="here"))
    assert copied["copied"] == copied["source"] == run(local.count(cid)) == run(fake.count(cid)) > 10
    assert run(local.keys(cid)) == run(fake.keys(cid))
    assert {source for source in run(local.keys(cid)).values()} == {home["id"]}        # the collection's folder only
    vectors = query_vectors(index, "when does the lease end", "is the boiler serviced")
    some = list(run(local.keys(cid)))[:3]
    mine, theirs = (run(store.search(cid, index._model, vectors, 5, score_ids=some)) for store in (local, fake))
    for a, b in zip(mine.rankings, theirs.rankings):
        assert [cid_ for cid_, _ in a] == [cid_ for cid_, _ in b]
        assert np.allclose([s for _, s in a], [s for _, s in b], atol=1e-6)
    assert set(mine.scores) == set(theirs.scores) and set(some) <= set(mine.scores)
    assert all(abs(mine.scores[k] - theirs.scores[k]) < 1e-6 for k in mine.scores)
    assert mine.rows == theirs.rows
    # The scores are the best over EVERY query vector, as the local search's cosine of a candidate
    first = mine.rankings[0][0][0]
    record = run(local.fetch(cid, [first]))[0]
    assert mine.scores[first] == pytest.approx(max(float(record.embedding @ v) for v in vectors), abs=1e-6)
    fetched = run(fake.fetch(cid, [first]))[0]
    assert fetched.payload() == record.payload() and np.array_equal(fetched.embedding, record.embedding)
    assert abs(np.linalg.norm(record.embedding) - 1.0) < 1e-5                         # stored normalised


def test_the_scope_keeps_this_computers_records_to_the_collections_folders():
    assert Scope().admits("s1", "") and Scope(sources=frozenset({"s1"})).admits("s1", "x")
    assert not Scope(sources=frozenset({"s1"})).admits("s2", "x")
    mine = Scope(origin="here", origin_sources=frozenset({"s1"}))
    assert mine.admits("s1", "here") and not mine.admits("s2", "here")      # a folder taken out of the collection
    assert mine.admits("s2", "there")                                       # another computer's folder: kept


def test_vectors_of_another_embedding_model_are_refused(tmp_path):
    index, _, _, collection = corpus(tmp_path)
    fake = FakeVectorStore()
    run(fake.add("ns", "another-model", run(LocalVectorStore(index).fetch(collection["id"],
                                                                          list(run(LocalVectorStore(index).keys(collection["id"])))[:2]))))
    with pytest.raises(StoreUnavailable):
        run(copy_namespace(LocalVectorStore(index), collection["id"], fake, "ns", index._model))
    with pytest.raises(StoreUnavailable):
        run(LocalVectorStore(index).add(collection["id"], "another-model", []))
    assert run(fake.count("ns")) == 2                                          # nothing written


# --------------------------------------------------------------------------- #
# Copies: idempotent, never deleting the side read
# --------------------------------------------------------------------------- #

def test_copies_both_ways_are_idempotent_and_never_delete_the_source(tmp_path):
    index, home, _, collection = corpus(tmp_path / "a", pgvector=True)
    fake, cid = FakeVectorStore(), collection["id"]
    index.vector_store = fake
    first = run(push_collection(index, collection))
    again = run(push_collection(index, collection))
    assert first["copied"] == first["source"] > 0 and (again["copied"], again["removed"]) == (0, 0)
    local_before = run(LocalVectorStore(index).keys(cid))
    # Another computer pulls the namespace into its own collection: store sources made for the folders it lacks
    other, _, _ = make_index(tmp_path / "b")
    mine = other.create_collection("Shared", "bea")
    pulled = run(copy_namespace(fake, cid, LocalVectorStore(other), mine["id"], other._model))
    repeated = run(copy_namespace(fake, cid, LocalVectorStore(other), mine["id"], other._model))
    assert pulled["copied"] == first["source"] and (repeated["copied"], repeated["removed"]) == (0, 0)
    assert run(fake.keys(cid)) == local_before == run(LocalVectorStore(index).keys(cid))   # both sources unchanged
    sources = other.list_sources("bea")
    assert [(s["kind"], s["chunk_count"], s["sync_enabled"]) for s in sources] == [("store", first["source"], 0)]
    assert other.due_sources(default_hours=0) == []                           # never walked as a folder
    hits = run(other.search("when does the lease end", "bea", top_k=3, collection_id=mine["id"]))
    assert hits and "lease" in hits[0].text
    # The local store deletes only copied records, never what an indexed folder owns
    assert run(LocalVectorStore(index).delete(cid)) == 0 and run(LocalVectorStore(index).keys(cid)) == local_before
    assert run(LocalVectorStore(other).delete(mine["id"], list(run(fake.keys(cid)))[:2])) == 2


def test_a_copy_prunes_only_this_computers_stale_records(tmp_path):
    index, home, _, collection = corpus(tmp_path, pgvector=True)
    fake, cid = FakeVectorStore(), collection["id"]
    index.vector_store = fake
    set_collection_store(index, cid, store="pgvector")
    stranger = run(LocalVectorStore(index).fetch(cid, list(run(LocalVectorStore(index).keys(cid)))[:1]))[0]
    stranger.chunk_id, stranger.source_id = "from-another-computer", "their-folder"
    run(fake.add(cid, index._model, [stranger], origin="their-computer"))
    run(index.index_source(home["id"]))                                       # indexing copies the collection
    before = run(fake.keys(cid, origin_of(index)))
    assert before == run(LocalVectorStore(index).keys(cid))
    write(tmp_path / "home", "note0.txt", "The lease of the garage ends in June. " + FILLER)
    run(index.index_source(home["id"]))                                       # note0 re-indexed: new chunk ids
    after = run(fake.keys(cid, origin_of(index)))
    assert after == run(LocalVectorStore(index).keys(cid)) and after != before
    assert "from-another-computer" in run(fake.keys(cid))                     # another computer's record kept
    fake.down = "connection refused"
    write(tmp_path / "home", "note1.txt", "Water the basil every morning. " + FILLER)
    result = run(index.index_source(home["id"]))                              # the store down: indexing still done
    assert result["updated"] == 1


# --------------------------------------------------------------------------- #
# The PostgreSQL settings: never a password in clear
# --------------------------------------------------------------------------- #

def test_the_dsn_never_carries_a_password_and_the_password_file_is_private(tmp_path):
    from engine.core.settings import KnowledgeSettings
    from engine.knowledge.vector_stores.pgvector_store import (
        DEFAULT_DSN, PgHelper, connection, dsn_has_password, read_password
    )

    assert dsn_has_password("postgresql://carlegid:secret@db.example:5432/x")
    assert dsn_has_password("host=db.example user=carlegid password=secret")
    assert not dsn_has_password("postgresql://carlegid@127.0.0.1:8805/carlegid")
    assert not dsn_has_password("host=db.example user=carlegid dbname=x")
    options = KnowledgeSettings(pgvector=True)
    dsn, password_file, python = connection(options, tmp_path)
    assert dsn == DEFAULT_DSN and password_file == tmp_path / "pgvector" / "password"
    options.pgvector_dsn = "postgresql://carlegid:secret@127.0.0.1:8805/carlegid"
    with pytest.raises(StoreUnavailable):
        connection(options, tmp_path)
    secret = tmp_path / "password"
    assert read_password(secret) == ""
    secret.write_text("s3cret-value\n")
    os.chmod(secret, 0o644)
    with pytest.raises(StoreUnavailable):
        read_password(secret)                                                  # others may read it: refused
    os.chmod(secret, 0o600)
    assert read_password(secret) == "s3cret-value"
    secret.write_text("# the shared server\nPGPASSWORD='other-value'\n")
    assert read_password(secret) == "other-value"
    helper = PgHelper(tmp_path / "no-venv" / "python", DEFAULT_DSN, secret)
    with pytest.raises(StoreUnavailable, match="venv is missing"):
        helper.call({"op": "health"})
    assert not helper.running
