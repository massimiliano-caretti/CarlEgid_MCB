"""
FEAT-22 the search of a collection kept in another vector store (engine/knowledge/vector_stores/search_path.py): the
same hits as the local index (same embeddings, same similarity, same fusion), the local index whenever the store is
empty or down, the sharing rules of the collections unchanged (members, groups, left-out files, nobody else), a
namespace another computer filled searchable through a link, and nothing imported while the switch is off.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from engine.knowledge.vector_stores.migration import push_collection
from engine.knowledge.vector_stores.selection import set_collection_store
from tests.support.fake_vector_store import FakeVectorStore
from tests.unit.knowledge.test_collection_groups import QUERY, _run_tool, shared  # noqa: F401 - the fixture
from tests.unit.knowledge.test_document_rag import make_index, run
from tests.unit.knowledge.test_vector_stores import corpus

ROOT = Path(__file__).resolve().parents[3]
QUESTIONS = [("when does the lease end", None), ("boiler serviced", ["is the cat fed", "car insurance renewal"]),
             ("invoices of the suppliers", None), ("nothing about this at all zebra", None)]


def hits_of(index, collection_id, **kwargs):
    found = []
    for question, subqueries in QUESTIONS:
        trace: dict = {}
        hits = run(index.search(question, None, top_k=6, collection_id=collection_id, subqueries=subqueries,
                                trace=trace, **kwargs))
        found.append(([(h.path, h.location, h.score, h.text, h.chunk_id) for h in hits], trace["all_ranks"]))
    return found


def test_a_collection_in_a_store_gives_the_hits_of_the_local_index(tmp_path):
    index, _, _, collection = corpus(tmp_path)
    cid = collection["id"]
    local = hits_of(index, cid)
    threshold = [h.chunk_id for h in run(index.search("the lease of the flat", None, min_score=0.5, collection_id=cid))]
    index.options.pgvector, fake = True, FakeVectorStore()
    index.vector_store = fake
    set_collection_store(index, cid, store="pgvector")
    run(push_collection(index, index.collection_row(cid)))
    fake.calls.clear()
    through = hits_of(index, cid)
    assert fake.calls.count("search") == len(QUESTIONS)                       # the dense step went to the store
    assert through == local                                                   # hits, scores and every rank
    assert any(hits for hits, _ in local)
    # min_score (the automatic context's threshold) judges the same cosines
    assert [h.chunk_id for h in run(index.search("the lease of the flat", None, min_score=0.5,
                                                 collection_id=cid))] == threshold != []


def test_an_empty_or_unreachable_store_leaves_the_search_to_the_local_index(tmp_path):
    index, _, _, collection = corpus(tmp_path)
    cid = collection["id"]
    local = hits_of(index, cid)
    index.options.pgvector, fake = True, FakeVectorStore()
    index.vector_store = fake
    set_collection_store(index, cid, store="pgvector")
    assert hits_of(index, cid) == local and "search" in fake.calls           # nothing copied yet: local answers
    run(push_collection(index, index.collection_row(cid)))
    fake.down = "connection refused"
    assert hits_of(index, cid) == local                                       # the server down: local answers
    index.options.vector_store = "pgvector"                                   # the global default, no own choice
    set_collection_store(index, cid, store="")
    fake.down, fake.calls = "", []
    assert hits_of(index, cid) == local and "search" in fake.calls
    index.options.pgvector = False                                            # the switch off: never asked
    fake.calls.clear()
    assert hits_of(index, cid) == local and fake.calls == []


def test_a_folder_taken_out_of_the_collection_is_not_searched_through_the_store(tmp_path):
    index, home, work, collection = corpus(tmp_path, pgvector=True)
    cid, fake = collection["id"], FakeVectorStore()
    index.vector_store = fake
    set_collection_store(index, cid, store="pgvector")
    index.set_collection_sources(cid, [home["id"], work["id"]], None)
    run(push_collection(index, index.collection_row(cid)))
    assert any("office" in h.path for h in run(index.search("office boiler contract", None, collection_id=cid)))
    index.set_collection_sources(cid, [home["id"]], None)                     # its records are still in the store
    assert not any("office" in h.path for h in run(index.search("office boiler contract", None, collection_id=cid)))
    index.remove_source(home["id"], None)
    assert run(index.search("when does the lease end", None, collection_id=cid)) == []


def test_the_sharing_rules_apply_through_the_store(shared):  # noqa: F811 - the fixture of test_collection_groups
    s = shared
    knowledge, cid = s.knowledge, s.collection["id"]
    knowledge.options.pgvector, fake = True, FakeVectorStore()
    knowledge.vector_store = fake
    set_collection_store(knowledge, cid, store="pgvector")
    run(push_collection(knowledge, knowledge.collection_row(cid)))
    fake.calls.clear()
    for reader in ("sara", "luca"):                                           # a read group, a write group
        found = _run_tool(s, "search_documents", reader, {"query": QUERY}).output
        assert "clean.md" in found and "personal.md" not in found              # the left-out file stays hidden
    marco = _run_tool(s, "search_documents", "marco", {"query": QUERY})
    assert "clean.md" not in marco.output and "anna_docs" not in marco.output
    assert "anna_docs" not in _run_tool(s, "search_documents", "marco", {"query": QUERY, "collection": "Handbook"}).output
    assert "search" in fake.calls
    owner = run(knowledge.search(QUERY, s.users["anna"], top_k=6, collection_id=cid, owner_view=True))
    assert {Path(h.path).name for h in owner} == {"clean.md", "personal.md"}  # the owner still sees both


def test_a_namespace_another_computer_filled_is_searched_through_a_link(tmp_path):
    index, _, _, collection = corpus(tmp_path / "a", pgvector=True)
    fake = FakeVectorStore()
    index.vector_store = fake
    run(push_collection(index, collection))
    other, _, _ = make_index(tmp_path / "b", pgvector=True)
    other.vector_store = fake
    linked = other.create_collection("Their notes", "bea")
    assert not other.has_sources("bea")
    set_collection_store(other, linked["id"], store="pgvector", namespace=collection["id"])
    assert other.has_sources("bea")
    hits = run(other.search("when does the lease end", "bea", top_k=6, collection_id=linked["id"], neighbours=1))
    theirs = {h.chunk_id: h.path for h in run(index.search("when does the lease end", None, top_k=50,
                                                            collection_id=collection["id"]))}
    assert hits and all(theirs.get(h.chunk_id) == h.path for h in hits)      # the rows came from the store
    assert any("lease" in h.text for h in hits)
    assert run(other.search("when does the lease end", "carl", top_k=3, collection_id=linked["id"])) == []
    # A link to a collection of this computer its owner may not read is never followed
    private = other.create_collection("Private", "bea")
    snoop = other.create_collection("Snoop", "carl")
    set_collection_store(other, snoop["id"], store="pgvector", namespace=private["id"])
    run(fake.add(private["id"], other._model, run(fake.fetch(collection["id"], list(run(fake.keys(collection["id"])))))))
    assert run(other.search("when does the lease end", "carl", top_k=3, collection_id=snoop["id"])) == []


CHILD = """
import asyncio, json, sys
from pathlib import Path
from tests.unit.knowledge.test_document_rag import FILLER, make_index, write
folder = Path(sys.argv[1])
index, _, _ = make_index(folder)
write(folder / "docs", "a.txt", "The lease of the flat ends in March. " + FILLER)
source = index.add_source(str(folder / "docs"), None)
asyncio.run(index.index_source(source["id"]))
collection = index.create_collection("Home", None)
index.set_collection_sources(collection["id"], [source["id"]], None)
hits = asyncio.run(index.search("lease", None, collection_id=collection["id"]))
print(json.dumps({"hits": len(hits), "loaded": sorted(n for n in sys.modules if "vector_stores" in n
                                                       or n.startswith("psycopg") or n.startswith("pgvector"))}))
"""


def test_the_switch_off_imports_nothing(tmp_path):
    done = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path / "child")], cwd=ROOT, capture_output=True,
                          text=True, timeout=300, env={**os.environ})
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result == {"hits": 1, "loaded": []}
