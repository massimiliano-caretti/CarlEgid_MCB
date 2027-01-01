"""
FEAT-22 against a real PostgreSQL + pgvector server: a throwaway container of the pgvector/pgvector:pg17 image already
on this computer (scripts/launch/pgvector_local.py, its own name, a free loopback port, data in the test's folder),
reached through CarlEgid's helper in its venv (~/.local/opt/carlegid-pg). Skipped cleanly when Docker, the image or the
venv is missing; the container is stopped and removed at the end.

The same contract as the local index: the same rankings and scores (exact scan), HNSW recall on a larger set, the
same search hits through the index, copies both ways idempotent, another model refused, a wrong password refused.
"""

from __future__ import annotations

import os
import shutil
import subprocess

import numpy as np
import pytest

from engine.knowledge.vector_stores.contract import StoreUnavailable, VectorRecord, normalised
from engine.knowledge.vector_stores.local_store import LocalVectorStore
from engine.knowledge.vector_stores.migration import copy_namespace, push_collection
from engine.knowledge.vector_stores.pgvector_store import DEFAULT_PYTHON, PgHelper, PgVectorStore
from engine.knowledge.vector_stores.selection import set_collection_store
from tests.support import network_guard
from tests.support.fake_vector_store import FakeVectorStore
from tests.support.script_folders import add_script_folders
from tests.unit.knowledge.test_document_rag import make_index, run
from tests.unit.knowledge.test_vector_store_search import hits_of
from tests.unit.knowledge.test_vector_stores import corpus, query_vectors

add_script_folders("launch")
import pgvector_local  # noqa: E402

NAME = f"carlegid-pgvector-pytest-{os.getpid()}"


def _missing() -> str:
    if shutil.which("docker") is None:
        return "Docker is not installed"
    if subprocess.run(["docker", "image", "inspect", pgvector_local.IMAGE], capture_output=True).returncode != 0:
        return f"the image {pgvector_local.IMAGE} is not on this computer"
    if not DEFAULT_PYTHON.exists():
        return f"the PostgreSQL venv is missing ({DEFAULT_PYTHON})"
    return ""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    reason = _missing()
    if reason:
        pytest.skip(reason)
    port = next(p for p in range(8806, 8830) if pgvector_local.port_free(p))
    network_guard.allow_port(port)                                    # the container's port, opened by Docker
    folder = tmp_path_factory.mktemp("pgvector")
    try:
        assert pgvector_local.start(NAME, port, folder) == 0
        yield port, folder
    finally:
        pgvector_local.stop(NAME, remove=True)


@pytest.fixture()
def store(server):
    port, folder = server
    store = PgVectorStore(PgHelper(DEFAULT_PYTHON, pgvector_local.dsn(port), pgvector_local.password_file(folder)),
                          pgvector_local.dsn(port), ef_search=100, exact_below=10**9)
    yield store
    store.helper.kill()


def test_the_server_answers_the_contract_as_the_local_index(store, tmp_path):
    assert run(store.health())["ok"] and run(store.health())["vector_version"] >= "0.8"
    index, home, _, collection = corpus(tmp_path, distinct=True)
    local, cid = LocalVectorStore(index), collection["id"]
    first = run(copy_namespace(local, cid, store, cid, index._model, origin="here", prune_origin="here"))
    again = run(copy_namespace(local, cid, store, cid, index._model, origin="here", prune_origin="here"))
    assert first["copied"] == first["source"] > 10 and (again["copied"], again["removed"]) == (0, 0)
    assert run(store.keys(cid)) == run(local.keys(cid)) and run(store.count(cid)) == first["source"]
    assert run(store.keys(cid, "here")) == run(local.keys(cid)) and run(store.keys(cid, "elsewhere")) == {}
    vectors = query_vectors(index, "when does the lease end", "is the boiler serviced")
    some = list(run(local.keys(cid)))[:4]
    mine, theirs = (run(s.search(cid, index._model, vectors, 8, score_ids=some)) for s in (local, store))
    assert store.last_exact
    for a, b in zip(mine.rankings, theirs.rankings):                         # same order, same cosines
        assert [cid_ for cid_, _ in a] == [cid_ for cid_, _ in b]
        assert np.allclose([s for _, s in a], [s for _, s in b], atol=1e-5)
    assert set(mine.scores) == set(theirs.scores)
    assert max(abs(mine.scores[k] - theirs.scores[k]) for k in mine.scores) < 1e-5
    assert mine.rows == theirs.rows
    back = run(store.fetch(cid, some))
    expected = {r.chunk_id: r for r in run(local.fetch(cid, some))}
    assert all(np.array_equal(r.embedding, expected[r.chunk_id].embedding) for r in back)   # float32 exact
    with pytest.raises(StoreUnavailable):
        run(store.search(cid, "another-model", vectors, 5))
    assert run(store.delete(cid, some[:2])) == 2 and run(store.count(cid)) == first["source"] - 2
    assert run(store.delete(cid)) == first["source"] - 2 and run(store.count(cid)) == 0


def test_the_search_through_the_server_gives_the_local_hits(store, tmp_path):
    index, _, _, collection = corpus(tmp_path, distinct=True)
    cid = collection["id"]
    local = hits_of(index, cid)
    index.options.pgvector = True
    index.vector_store = store
    set_collection_store(index, cid, store="pgvector")
    run(push_collection(index, index.collection_row(cid)))
    assert hits_of(index, cid) == local
    # ...and a second computer pulls it back into a collection of its own
    other, _, _ = make_index(tmp_path / "other")
    mine = other.create_collection("Copy", "bea")
    pulled = run(copy_namespace(store, cid, LocalVectorStore(other), mine["id"], other._model))
    assert pulled["copied"] == run(store.count(cid)) and run(LocalVectorStore(other).keys(mine["id"])) == \
        run(store.keys(cid))
    run(store.delete(cid))


def test_hnsw_recall_on_a_larger_set(store):
    rng = np.random.default_rng(7)
    centres = rng.normal(size=(64, 128)).astype(np.float32)
    vectors = np.vstack([centres[i % 64] + 0.6 * rng.normal(size=128).astype(np.float32) for i in range(4000)])
    records = [VectorRecord(f"c{i}", f"s{i % 5}", f"f{i}", 0, f"/doc{i}.txt", "", "", f"chunk {i}",
                            embedding=normalised(vectors[i])) for i in range(len(vectors))]
    fake = FakeVectorStore()
    run(fake.add("recall", "m", records))
    assert run(store.add("recall", "m", records, origin="here")) == len(records)
    store.exact_below = 0                                                    # the HNSW index, not a scan
    queries = [normalised(centres[i] + 0.6 * rng.normal(size=128)) for i in range(20)]
    found = run(store.search("recall", "m", queries, 40))
    truth = run(fake.search("recall", "m", queries, 40))
    assert store.last_exact is False
    recall = np.mean([len({c for c, _ in a} & {c for c, _ in b}) / 40 for a, b in zip(found.rankings, truth.rankings)])
    assert recall >= 0.95
    run(store.delete("recall"))


def test_a_wrong_password_is_refused(server, tmp_path):
    port, _ = server
    wrong = tmp_path / "password"
    wrong.write_text("not-the-password\n")
    os.chmod(wrong, 0o600)
    helper = PgHelper(DEFAULT_PYTHON, pgvector_local.dsn(port), wrong)
    with pytest.raises(StoreUnavailable, match="password"):
        helper.call({"op": "health"})
    assert not helper.running
