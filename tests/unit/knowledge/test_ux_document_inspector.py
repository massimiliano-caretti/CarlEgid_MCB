"""
I26: document inspector (engine/knowledge/inspector.py, routes /api/knowledge/inspect and /query-test, Documents panel).

  - per file: extractor, quality, OCR status, index format, report line, chunks with contextual header, location
    and boundaries, paged;
  - a query test: the rank of every hit in the dense, BM25, exact and fused rankings, and the top of each ranking;
  - per-user access: another user's folder or collection is neither inspectable nor searchable; a member of a shared
    collection can inspect and test it; the routes answer 404;
  - interface: the query-test box shows the ranks.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit.knowledge.test_document_rag import build_corpus, make_index, run, write  # noqa: E402
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

from engine.knowledge import inspector  # noqa: E402

ALICE, BOB, CAROL = "alice-id", "bob-id", "carol-id"


@pytest.fixture()
def corpus(tmp_path):
    index, client, database = make_index(tmp_path)
    build_corpus(tmp_path / "alice")
    write(tmp_path / "alice", "notes/long.md", "# Manual\n\n" + "\n\n".join(
        f"## Section {n}\n\nParagraph {n} explains the valve number {n} of the boiler in detail. " * 3 for n in range(12)))
    write(tmp_path / "alice", "secrets/credentials.json", "{\"token\": \"abc\"}")
    write(tmp_path / "bob", "diary.txt", "Bob's private diary: the boiler code is BOB-7781.")
    alice = index.add_source(str(tmp_path / "alice"), ALICE)
    bob = index.add_source(str(tmp_path / "bob"), BOB)
    for source in (alice, bob):
        run(index.index_source(source["id"]))
    return index, alice, bob, tmp_path


def test_inspect_own_file_shows_extractor_quality_ocr_and_chunks(corpus):
    index, alice, _, root = corpus
    path = str((root / "alice" / "notes" / "long.md").resolve())
    data = inspector.inspect_file(index, alice["id"], path, ALICE)
    assert data["indexed"] and data["extractor"] and data["quality"] == "ok" and data["ocr_status"] == ""
    assert data["report"]["status"] == "indexed" and not data["outdated"] and data["contextual_headers"]
    assert data["chunk_count"] >= 2 and len(data["chunks"]) == data["chunk_count"]
    first = data["chunks"][0]
    assert first["index"] == 0 and "Manual" in first["header"] and first["location"]
    assert first["starts"] and first["ends"] and first["chars"] > 0 and first["embedded"]
    page = inspector.inspect_file(index, alice["id"], path, ALICE, offset=1, limit=1)
    assert [c["index"] for c in page["chunks"]] == [1] and page["chunk_count"] == data["chunk_count"]


def test_a_citation_opens_its_passage_with_its_neighbours_and_only_for_who_may_read_it(corpus):
    index, alice, _, root = corpus
    path = str((root / "alice" / "notes" / "long.md").resolve())
    rows = index._db.query("SELECT c.id, c.chunk_index, c.location FROM knowledge_chunks c JOIN knowledge_files f "
                           "ON f.id = c.file_id WHERE f.path = ? ORDER BY c.chunk_index", (path,))
    assert len(rows) >= 2
    data = inspector.inspect_passage(index, rows[1]["id"], ALICE)
    assert data["passage"] == 1 and [chunk["index"] for chunk in data["chunks"]][:2] == [0, 1]
    assert data["path"] == path and data["chunks"][1]["location"] == rows[1]["location"]
    assert inspector.inspect_passage(index, rows[0]["id"], ALICE)["chunks"][0]["index"] == 0
    assert inspector.inspect_passage(index, rows[1]["id"], BOB) is None
    assert inspector.inspect_passage(index, "gone", ALICE) is None


def test_skipped_file_shows_its_report_line_only(corpus):
    index, alice, _, root = corpus
    path = str((root / "alice" / "secrets" / "credentials.json").resolve())
    data = inspector.inspect_file(index, alice["id"], path, ALICE)
    assert data is not None and not data["indexed"] and data["chunks"] == []
    assert data["report"]["status"] == "skipped_sensitive"


def test_another_users_folder_is_not_inspectable(corpus):
    index, alice, bob, root = corpus
    bob_file = str((root / "bob" / "diary.txt").resolve())
    assert inspector.inspect_file(index, bob["id"], bob_file, ALICE) is None
    assert inspector.inspect_file(index, bob["id"], bob_file, None) is None              # the guest / owner neither
    assert inspector.inspect_file(index, alice["id"], bob_file, ALICE) is None           # Bob's file via Alice's folder


def test_query_test_reports_dense_bm25_and_fused_ranks(corpus):
    index, _, _, _ = corpus
    data = run(inspector.query_test(index, "status of invoice INV-2024-0042", ALICE, top_k=3))
    assert data["hits"] and data["hits"][0]["path"].endswith("ledger.txt")
    ranks = data["hits"][0]["ranks"]
    assert ranks.get("fused") == 1 and "bm25" in ranks and "exact" in ranks and "dense" in ranks
    assert {"dense", "bm25", "fused"} <= set(data["rankings"])
    assert all(len(entries) <= inspector.RANKING_TOP for entries in data["rankings"].values())
    assert not any("diary" in entry["path"] for entries in data["rankings"].values() for entry in entries)


def test_collections_follow_the_access_rules(corpus):
    index, alice, bob, root = corpus
    private = index.create_collection("Bob private", BOB)
    index.set_collection_sources(private["id"], [bob["id"]], BOB)
    # Another user's collection: not searchable, not inspectable
    assert run(inspector.query_test(index, "boiler code", ALICE, collection_id=private["id"])) is None
    assert run(inspector.query_test(index, "boiler code", ALICE, source_id=bob["id"])) is None
    # Shared with Carol: she can test it and inspect its files (read-only), Alice still cannot
    index.add_collection_member(private["id"], CAROL, BOB)
    shared = run(inspector.query_test(index, "boiler code BOB-7781", CAROL, collection_id=private["id"]))
    assert shared and shared["hits"][0]["path"].endswith("diary.txt")
    assert inspector.inspect_file(index, bob["id"], str((root / "bob" / "diary.txt").resolve()), CAROL)["indexed"]
    assert run(inspector.query_test(index, "boiler code", ALICE, collection_id=private["id"])) is None
    # Without a scope a user searches only their own documents
    own = run(inspector.query_test(index, "boiler code BOB-7781", ALICE))
    assert not any(hit["path"].endswith("diary.txt") for hit in own["hits"])


def test_routes_answer_404_for_another_users_data(corpus):
    from engine.api.routes.knowledge import knowledge as rk

    index, alice, bob, root = corpus
    services = SimpleNamespace(knowledge=index)
    private = index.create_collection("Bob only", BOB)
    index.set_collection_sources(private["id"], [bob["id"]], BOB)
    with pytest.raises(HTTPException) as error:
        asyncio.run(rk.inspect_document(bob["id"], str((root / "bob" / "diary.txt").resolve()), 0, 200, ALICE, services))
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        asyncio.run(rk.query_test(rk.QueryTestBody(query="boiler", collection_id=private["id"]), ALICE, services))
    assert error.value.status_code == 404
    own = asyncio.run(rk.inspect_document(alice["id"], str((root / "alice" / "admin" / "ledger.txt").resolve()), 0, 200,
                                          ALICE, services))
    assert own["indexed"] and own["chunks"]
    result = asyncio.run(rk.query_test(rk.QueryTestBody(query="water the tomatoes"), ALICE, services))
    assert result["hits"][0]["path"].endswith("garden.md")


def test_search_without_trace_is_unchanged(corpus):
    index, _, _, _ = corpus
    plain = run(index.search("status of invoice INV-2024-0042", ALICE, top_k=3))
    trace: dict = {}
    traced = run(index.search("status of invoice INV-2024-0042", ALICE, top_k=3, trace=trace))
    assert [h.chunk_id for h in plain] == [h.chunk_id for h in traced]
    assert set(trace["ranks"]) == {h.chunk_id for h in traced} and set(trace["all_ranks"]) >= set(trace["ranks"])


# --------------------------------------------------------------------------- #
# Interface
# --------------------------------------------------------------------------- #

@needs_node
def test_query_test_box_shows_the_ranks():
    out = run_node("""
const { renderQueryTest, ranksText } = await import("__JS__/components/documents_inspector.js");
const asked = [];
const client = { request: async (path, options) => { asked.push([path, options.body]); return {
  query: "q", queries: ["q"], reranker: "", hits: [{ chunk_id: "c1", path: "/d/ledger.txt", location: "lines 1-2",
  header: "ledger.txt", score: 0.4, text: "INV-2024-0042", ranks: { dense: 7, bm25: 1, exact: 1, fused: 1 } }],
  rankings: { dense: [{ chunk_id: "c2", path: "/d/report.txt", location: "lines 1-3", text: "x", ranks: { dense: 1, fused: 2 } }],
              bm25: [{ chunk_id: "c1", path: "/d/ledger.txt", location: "lines 1-2", text: "y", ranks: { bm25: 1, fused: 1 } }] } }; } };
const scope = { value: "col-1" };
const box = renderQueryTest(client, scope);
const input = walk(box).find((n) => n.tagName === "INPUT");
input.value = "status of INV-2024-0042";
const button = walk(box).find((n) => n.tagName === "BUTTON");
button.click();
await tick(); await tick();
console.log(JSON.stringify({ asked, text: box.textContent, plain: ranksText({ dense: 3, bm25: 1, fused: 1 }) }));
""")
    assert out["asked"] == [["/api/knowledge/query-test", {"query": "status of INV-2024-0042", "collection_id": "col-1"}]]
    assert "dense 7 · BM25 1 · fused 1 · exact terms 1" in out["text"] and "report.txt" in out["text"]
    assert out["plain"] == "dense 3 · BM25 1 · fused 1"


@needs_node
def test_changed_javascript_syntax():
    for name in ("components/documents_inspector.js", "components/documents_panel.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)
