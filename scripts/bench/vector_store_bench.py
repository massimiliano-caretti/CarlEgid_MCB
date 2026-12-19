"""
The vector stores of the document collections compared (FEAT-22): the local index against PostgreSQL + pgvector, on
a collection-sized synthetic set (no Ollama, no GPU).

For each size (default 10,000 and 50,000 chunks of 768 dimensions, clustered like real embeddings: 300 topics, a
chunk = its topic + noise; the texts are random words of a 2,000-word vocabulary so the full-text index works too):
  1. the chunks go into a collection of a fresh index (a temporary SQLite file), then are copied to a throwaway
     pgvector container (scripts/launch/pgvector_local.py, its own name and port, removed at the end): copy time;
  2. the dense step alone, per query (200 queries near random chunks, top 40 as the search asks): the local search's
     own step on its cached matrix (matrix x query, dense_order), the server's exact scan and its HNSW index at
     several ef_search; latency p50 / p95, recall@10 / @40 against the local exact top 40, and for the exact scan
     whether the order and the scores are the local ones (same embeddings, same similarity);
  3. the whole hybrid search (KnowledgeIndex.search: BM25 + exact + dense, RRF, no reranker) of the collection, local
     against the server (HNSW, the default ef_search): latency p50 / p95, the local index's first search (its matrix
     built from SQLite) and the overlap of the top 6 hits.

    python scripts/bench/vector_store_bench.py [--sizes 10000 50000] [--queries 200] [--port 8807] [--out r.json]

Needs Docker, the pgvector/pgvector:pg17 image and the venv ~/.local/opt/carlegid-pg (see pgvector_local.py).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "launch"))

import pgvector_local  # noqa: E402
from engine.core.settings import KnowledgeSettings  # noqa: E402
from engine.knowledge.index_search import DENSE_CANDIDATES, dense_order  # noqa: E402
from engine.knowledge.knowledge_index import KnowledgeIndex  # noqa: E402
from engine.knowledge.vector_stores.contract import VectorRecord, normalised  # noqa: E402
from engine.knowledge.vector_stores.local_store import LocalVectorStore  # noqa: E402
from engine.knowledge.vector_stores.migration import push_collection  # noqa: E402
from engine.knowledge.vector_stores.pgvector_store import DEFAULT_PYTHON, PgHelper, PgVectorStore  # noqa: E402
from engine.knowledge.vector_stores.selection import set_collection_store  # noqa: E402
from engine.storage.database import Database  # noqa: E402

DIMS, TOPICS, VOCABULARY = 768, 300, 2000
MODEL = "bench-embed"
NAME = "carlegid-pgvector-bench"
EF_SEARCHES = (40, 100, 200)


# --------------------------------------------------------------------------- #
# The synthetic collection
# --------------------------------------------------------------------------- #

class PresetEmbedder:
    """The query embeddings, preset by text (the index embeds a query through its client)."""

    def __init__(self):
        self.vectors: dict[str, list[float]] = {}

    async def embed(self, model, texts):
        return [self.vectors[text] for text in texts]


def synthetic(size: int, rng: np.random.Generator) -> tuple[np.ndarray, list[str], np.ndarray]:
    """(unit vectors, texts, topic of each chunk)."""
    centres = rng.normal(size=(TOPICS, DIMS)).astype(np.float32)
    topics = rng.integers(0, TOPICS, size)
    vectors = centres[topics] + 0.9 * rng.normal(size=(size, DIMS)).astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9
    words = [f"w{n:04d}" for n in range(VOCABULARY)]
    texts = [" ".join(words[w] for w in rng.integers(0, VOCABULARY, 40)) for _ in range(size)]
    return vectors, texts, topics


async def build_index(folder: Path, vectors: np.ndarray, texts: list[str]) -> tuple[KnowledgeIndex, dict]:
    index = KnowledgeIndex(Database(folder / "bench.sqlite"), PresetEmbedder(), MODEL, [],
                           options=KnowledgeSettings(reranker="off", ocr="off", pgvector=True))
    collection = index.create_collection("Bench", None)
    records = [VectorRecord(f"c{n:06d}", f"s{n % 8}", f"f{n // 20}", n % 20, f"/bench/doc{n // 20}.txt",
                            f"chunk {n % 20}", f"doc{n // 20}", texts[n], embedding=vectors[n])
               for n in range(len(texts))]
    for start in range(0, len(records), 5000):
        await LocalVectorStore(index).add(collection["id"], MODEL, records[start:start + 5000])
    return index, index.collection_row(collection["id"])


# --------------------------------------------------------------------------- #
# Measures
# --------------------------------------------------------------------------- #

def percentiles(seconds: list[float]) -> dict:
    ms = np.asarray(seconds) * 1000
    return {"p50_ms": round(float(np.percentile(ms, 50)), 3), "p95_ms": round(float(np.percentile(ms, 95)), 3)}


def recall(found: list[str], truth: list[str], k: int) -> float:
    return len(set(found[:k]) & set(truth[:k])) / max(1, min(k, len(truth)))


async def dense_step(index, store, namespace: str, queries: np.ndarray) -> dict:
    matrix, ids, _ = await index._matrix_async(None)               # the local search's cached matrix
    local_times, truth = [], []
    for query in queries:
        started = time.perf_counter()
        scores = matrix @ query
        order = dense_order(scores, DENSE_CANDIDATES)
        local_times.append(time.perf_counter() - started)
        truth.append(([ids[i] for i in order], [float(scores[i]) for i in order]))
    report = {"local_matrix": percentiles(local_times)}
    for mode, exact_below, ef in [("pg_exact", 10**9, 100)] + [(f"pg_hnsw_ef{ef}", 0, ef) for ef in EF_SEARCHES]:
        store.exact_below, store.ef_search = exact_below, ef
        times, recalls10, recalls40, same_order, score_diff = [], [], [], 0, 0.0
        await store.search(namespace, MODEL, [queries[0]], DENSE_CANDIDATES)          # warm the connection
        for query, (ids_, scores_) in zip(queries, truth):
            started = time.perf_counter()
            result = await store.search(namespace, MODEL, [query], DENSE_CANDIDATES)
            times.append(time.perf_counter() - started)
            found = [cid for cid, _ in result.rankings[0]]
            recalls10.append(recall(found, ids_, 10))
            recalls40.append(recall(found, ids_, 40))
            same_order += found == ids_
            if found == ids_:
                score_diff = max(score_diff, max(abs(a - b) for (_, a), b in zip(result.rankings[0], scores_)))
        report[mode] = {**percentiles(times), "recall@10": round(float(np.mean(recalls10)), 4),
                        "recall@40": round(float(np.mean(recalls40)), 4),
                        "same_order": f"{same_order}/{len(queries)}", "max_score_diff": float(f"{score_diff:.2e}")}
    defaults = KnowledgeSettings()
    store.exact_below, store.ef_search = defaults.pgvector_exact_below, defaults.pgvector_ef_search
    return report


async def whole_search(index, collection: dict, store, queries: np.ndarray, texts: list[str],
                       rng: np.random.Generator) -> dict:
    questions = []
    for n, query in enumerate(queries):
        words = texts[int(rng.integers(0, len(texts)))].split()[:3]
        question = f"q{n} " + " ".join(words)                       # some words of a chunk: BM25 has candidates
        index._client.vectors[index._query_prefix + question] = query.tolist()
        questions.append(question)
    cid = collection["id"]
    index.options.pgvector = False
    index.invalidate_cache()
    started = time.perf_counter()
    await index.search(questions[0], None, top_k=6, collection_id=cid, rerank=False)
    cold = time.perf_counter() - started
    runs = {}
    for label, switch in (("local", False), ("pgvector", True)):
        index.options.pgvector = switch
        await index.search(questions[0], None, top_k=6, collection_id=cid, rerank=False)    # warm
        times, hits = [], []
        for question in questions:
            started = time.perf_counter()
            found = await index.search(question, None, top_k=6, collection_id=cid, rerank=False)
            times.append(time.perf_counter() - started)
            hits.append([h.chunk_id for h in found])
        runs[label] = (percentiles(times), hits)
    overlap = np.mean([len(set(a) & set(b)) / max(1, len(a)) for a, b in zip(runs["local"][1], runs["pgvector"][1])])
    identical = sum(a == b for a, b in zip(runs["local"][1], runs["pgvector"][1]))
    return {"local": runs["local"][0], "pgvector_hnsw": runs["pgvector"][0], "local_first_search_ms":
            round(cold * 1000, 1), "top6_overlap": round(float(overlap), 4),
            "identical_top6": f"{identical}/{len(questions)}"}


async def one_size(size: int, queries_n: int, store, folder: Path) -> dict:
    rng = np.random.default_rng(size)
    vectors, texts, _ = synthetic(size, rng)
    started = time.perf_counter()
    index, collection = await build_index(folder / f"n{size}", vectors, texts)
    built = time.perf_counter() - started
    index.vector_store = store
    set_collection_store(index, collection["id"], store="pgvector")
    started = time.perf_counter()
    copied = await push_collection(index, collection)
    copy_s = time.perf_counter() - started
    picks = rng.integers(0, size, queries_n)
    queries = vectors[picks] + 0.03 * rng.normal(size=(queries_n, DIMS)).astype(np.float32)   # near a chunk
    queries = np.vstack([normalised(q) for q in queries])
    report = {"chunks": size, "dims": DIMS, "local_build_s": round(built, 1), "copy_to_pgvector_s": round(copy_s, 1),
              "copied": copied["copied"], "dense_step": await dense_step(index, store, collection["id"], queries),
              "hybrid_search": await whole_search(index, collection, store, queries, texts, rng)}
    await store.delete(collection["id"])
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="local index vs pgvector (FEAT-22)")
    parser.add_argument("--sizes", type=int, nargs="+", default=[10000, 50000])
    parser.add_argument("--queries", type=int, default=200)
    parser.add_argument("--port", type=int, default=8807)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    folder = Path(tempfile.mkdtemp(prefix="carlegid-vector-bench-"))
    assert pgvector_local.start(NAME, args.port, folder) == 0
    store = PgVectorStore(PgHelper(DEFAULT_PYTHON, pgvector_local.dsn(args.port), pgvector_local.password_file(folder)),
                          pgvector_local.dsn(args.port))
    try:
        health = asyncio.run(store.health())
        results = {"server": {k: health.get(k) for k in ("server_version", "vector_version")},
                   "sizes": [asyncio.run(one_size(size, args.queries, store, folder)) for size in args.sizes]}
    finally:
        store.helper.kill()
        pgvector_local.stop(NAME, remove=True)
        shutil.rmtree(folder, ignore_errors=True)
    text = json.dumps(results, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
