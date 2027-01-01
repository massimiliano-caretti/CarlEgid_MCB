"""
The tasks of the embedding A/B (scripts/dev/embedding_ab.py): each runs CarlEgid's own retrieval code with one
Embedder and returns {"summary": ..., "rows": [per query: id, ranks, scores]}. Documents are embedded with
role "document", queries with role "query" (the prompts of a prompted model follow the role). Nothing here writes
outside the temporary folders it creates; the owner's database copy is opened read-only.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from scripts.dev.embedding_ab import ROOT, Embedder, mean, rank_metrics, summarize_rows

BENCH = ROOT / "bench" / "embeddings"
RANK_METRICS = ("hit@1", "hit@5", "hit@10", "recall@5", "recall@10", "rr", "ndcg@10")
CODE_HITS = 400                       # chunk hits read to rank the files


def _matrix(vectors: list[list[float]]) -> np.ndarray:
    matrix = np.asarray(vectors, dtype=np.float32)
    return matrix / (np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-12)


def _load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _summary(rows: list[dict], **extra) -> dict:
    return {"queries": len(rows), **summarize_rows(rows, RANK_METRICS), **extra}


# --------------------------------------------------------------------------- #
# Code: semantic code search over a copy of CarlEgid's own folders
# --------------------------------------------------------------------------- #

async def code(embedder: Embedder, spec_path: Path = BENCH / "code_queries.json", source: Path = ROOT) -> dict:
    from engine.coding.repo_index import semantic
    from engine.coding.repo_index.index import RepoIndex

    spec = _load(spec_path)
    with tempfile.TemporaryDirectory(prefix="carlegid-embed-ab-code-") as tmp:
        root = Path(tmp) / "repo"
        for folder in spec["corpus"]:
            shutil.copytree(source / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        index = RepoIndex(root, Path(tmp) / "index.db")
        try:
            index.refresh()
            embedder.role = "document"
            started = time.perf_counter()
            stats = await semantic.build(index, lambda texts: embedder.embed(embedder.label, texts), embedder.label)
            build_s = time.perf_counter() - started
            rows = []
            embedder.role, embedder.task = "query", "code retrieval"
            for item in spec["queries"]:
                vector = (await embedder.embed(embedder.label, [item["query"]]))[0]
                hits = semantic.search(index, vector, embedder.label, limit=CODE_HITS)
                files = list(dict.fromkeys(hit.path for hit in hits))
                rows.append({"id": item["id"], "lang": item["lang"], **rank_metrics(files, item["targets"]),
                             "top_score": round(hits[0].score, 4) if hits else None})
            dim = len(vector)
        finally:
            index.close()
    by_lang = {lang: mean([r["rr"] for r in rows if r["lang"] == lang]) for lang in ("en", "it")}
    return {"summary": _summary(rows, mrr_by_lang=by_lang, chunks=stats["chunks"], files=stats["files"],
                                index_mb=round(stats["chunks"] * dim * 4 / 2**20, 2), build_s=round(build_s, 1)),
            "rows": rows}


# --------------------------------------------------------------------------- #
# Owner: memories and skills of a read-only COPY of the owner's database
# --------------------------------------------------------------------------- #

def _owner_rows(db: Path) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(id, embedded text) of the memories and of the skills, as CarlEgid embeds them."""
    from engine.memory.long_term_memory import embedding_text
    connection = sqlite3.connect(f"file:{Path(db).resolve()}?mode=ro", uri=True)
    try:
        memories = [(row[0], embedding_text(row[1], row[2], row[3])) for row in
                    connection.execute("SELECT id, name, description, content FROM memories ORDER BY id")]
        skills = [(row[0], f"{row[1]}. {row[2]}") for row in
                  connection.execute("SELECT id, name, description FROM skills ORDER BY id")]
    finally:
        connection.close()
    return memories, skills


async def _ranked_task(embedder: Embedder, corpus: list[tuple[str, str]], queries: list[dict],
                       threshold: float | None) -> dict:
    embedder.role = "document"
    ids = [key for key, _ in corpus]
    matrix = _matrix(await embedder.embed(embedder.label, [text for _, text in corpus]))
    embedder.role, embedder.task = "query", "search result"
    rows = []
    for item in queries:
        vector = _matrix(await embedder.embed(embedder.label, [item["query"]]))[0]
        scores = matrix @ vector
        order = np.argsort(-scores)
        ranked = [ids[i] for i in order]
        row = {"id": item["id"], **rank_metrics(ranked, item["targets"]), "top_score": round(float(scores[order[0]]), 4)}
        if threshold is not None:            # CarlEgid's fixed cosine threshold (tuned on bge-m3)
            kept = [ids[i] for i in order[:6] if scores[i] >= threshold]
            row["recalled_at_threshold"] = float(any(key in item["targets"] for key in kept))
            row["kept_at_threshold"] = len(kept)
        rows.append(row)
    extra = {}
    if threshold is not None:
        extra = {"threshold": threshold, "recalled_at_threshold": mean([r["recalled_at_threshold"] for r in rows]),
                 "kept_at_threshold": mean([r["kept_at_threshold"] for r in rows])}
    return {"summary": _summary(rows, corpus=len(corpus), **extra), "rows": rows}


async def owner(embedder: Embedder, db: Path, queries_path: Path) -> dict[str, dict]:
    memories, skills = _owner_rows(db)
    spec = _load(queries_path)
    return {"memories": await _ranked_task(embedder, memories, spec["memories"], 0.45),
            "skills": await _ranked_task(embedder, skills, spec["skills"], 0.55)}


# --------------------------------------------------------------------------- #
# Documents: the private-document benchmark (bench/rag_qa) through the real knowledge index
# --------------------------------------------------------------------------- #

async def documents(embedder: Embedder) -> dict:
    import scripts.bench.run_rag_bench as rag

    spec = rag.load_questions()
    with tempfile.TemporaryDirectory(prefix="carlegid-embed-ab-rag-") as tmp:
        workdir = Path(tmp)
        documents_dir, generated = rag.prepare_documents(workdir)
        embedder.role = "document"
        index, database, collections, ingestion = await rag.build_index(workdir, documents_dir, embedder,
                                                                         embedder.label, spec, generated)
        embedder.role, embedder.task = "query", "search result"

        async def scored() -> list[dict]:
            rows = []
            for item in spec["questions"]:
                hits, seconds = await rag.retrieve(index, item, collections, rag.TOP_K)
                rows.append(rag.score_retrieval(item, hits, documents_dir, spec["collections"], rag.TOP_K, seconds))
            return rows

        hybrid = await scored()
        index._fts_ranked = lambda *args, **kwargs: []          # dense only (as run_rag_bench --compare-dense)
        dense = await scored()
        database.close()
    keep = ("id", "kind", "lang", "source_hit", "reciprocal_rank", "ndcg", "answer_recall")
    rows = [{key: row[key] for key in keep if key in row} for row in dense if "source_hit" in row]
    for row, both in zip(rows, [r for r in hybrid if "source_hit" in r]):
        row["hybrid_ndcg"], row["hybrid_answer_recall"] = both["ndcg"], both["answer_recall"]
    chunks = sum(detail["chunks"] for detail in ingestion["details"].values())
    summary = {"dense": _rag_summary(rag, dense), "hybrid": _rag_summary(rag, hybrid), "chunks": chunks}
    return {"summary": summary, "rows": rows}


def _rag_summary(rag, rows: list[dict]) -> dict:
    full = rag.summarize(rows)
    return {key: full[key] for key in ("scored", "source_hit_at_k", "answer_recall_at_k", "mrr", "ndcg_at_k", "by_lang")}


# --------------------------------------------------------------------------- #
# Routing: the Agent Gate's similarity offers (routing corpus) and the top-1 agent
# --------------------------------------------------------------------------- #

async def routing(embedder: Embedder) -> dict:
    from engine.domains.framework import on_demand, registry
    from scripts.dev import similarity_calibration as calibration

    candidates = registry.candidates(calibration._settings(), restricted=False)
    references = registry.reference_texts()
    sentences = calibration.sentences()
    agent_texts = list(dict.fromkeys([t for c in candidates for t in on_demand._texts_of(c)] + references))
    embedder.role = "document"
    vector = dict(zip(agent_texts, _matrix(await embedder.embed(embedder.label, agent_texts))))
    embedder.role, embedder.task = "query", "search result"
    queries = list(dict.fromkeys(text[:on_demand.QUERY_CHARS] for text, _, _ in sentences))
    query_vector = dict(zip(queries, _matrix(await embedder.embed(embedder.label, queries))))
    agents = [np.stack([vector[t] for t in on_demand._texts_of(c)]) for c in candidates]
    reference = np.stack([vector[t] for t in references])
    names = [c.name for c in candidates]
    fixture_rows, rows = [], []
    for number, (text, kind, expected) in enumerate(sentences):
        query = query_vector[text[:on_demand.QUERY_CHARS]]
        scores = [float(np.max(a @ query)) for a in agents]
        fixture_rows.append({"text": text, "kind": kind, "expected": expected,
                             "scores": [round(s * calibration.SCALE) for s in scores],
                             "reference": [round(float(s) * calibration.SCALE) for s in reference @ query]})
        if kind == "positive":
            rows.append({"id": f"r{number:03d}", "top1": float(names[int(np.argmax(scores))] in expected)})
    fixture = {"model": embedder.label, "scale": calibration.SCALE, "agents": names, "rows": fixture_rows}
    gate = {}
    for rule in ("legacy", "calibrated"):
        # evaluate() runs the gate with asyncio.run: in a worker thread, outside this event loop
        result = await asyncio.to_thread(calibration.evaluate, fixture, calibration._settings(similarity_offers=rule))
        gate[rule] = {"offer_rate": {k: round(v, 4) for k, v in result["offer_rate"].items()},
                      "recall": round(result["recall"], 4), "precision": round(result["precision"], 4),
                      "offers": result["offers"], "wrong_confident": len(result["wrong_confident"])}
    return {"summary": {"positives": len(rows), "top1": mean([r["top1"] for r in rows]), "gate": gate}, "rows": rows}


# --------------------------------------------------------------------------- #
# Tools: the semantic stage of the tool selector
# --------------------------------------------------------------------------- #

async def tools(embedder: Embedder, spec_path: Path = BENCH / "tool_queries.json") -> dict:
    from engine.agents.tool_choice import tool_selector as selection
    from engine.tools.framework.registry import ToolRegistry

    registry = ToolRegistry()
    selector = selection.ToolSelector(registry, embedder, embedder.label, cache_path=None)
    embedder.role = "document"
    names, matrix = await selector._tool_embeddings()
    if matrix is None:
        raise RuntimeError("tool embeddings not available")
    eligible = [i for i, name in enumerate(names) if name not in selection.CORE_TOOLS
                and name not in selection.KEYWORD_ONLY_TOOLS and not selector._keyword_only(name)]
    embedder.role, embedder.task = "query", "search result"
    rows = []
    for item in _load(spec_path)["queries"]:
        vector = _matrix(await embedder.embed(embedder.label, [selector.query_text(item["query"])]))[0]
        scores = {names[i]: float(matrix[i] @ vector) for i in eligible}
        ranked = sorted(scores, key=lambda name: -scores[name])
        row = {"id": item["id"], "lang": item["lang"], **rank_metrics(ranked, item["targets"], ks=(1, 6, 10))}
        top = [n for n in ranked[:selection.MAX_EXTRA_TOOLS] if scores[n] >= selection.MIN_SIMILARITY]
        row["offered_semantic"] = float(any(t in top for t in item["targets"]))
        offered = [tool.name for tool in await selector.select(item["query"], computer_access=True)]
        row["offered_end_to_end"] = float(any(t in offered for t in item["targets"]))
        row["offered_count"] = len(offered)
        rows.append(row)
    metrics = ("hit@1", "hit@6", "hit@10", "rr", "offered_semantic", "offered_end_to_end", "offered_count")
    return {"summary": {"queries": len(rows), "tools": len(eligible), **summarize_rows(rows, metrics),
                        "min_similarity": selection.MIN_SIMILARITY}, "rows": rows}


# --------------------------------------------------------------------------- #

async def run_all(embedder: Embedder, selected: list[str], args: Any = None) -> dict:
    args = args or SimpleNamespace(owner_db=None, owner_queries=None)
    out: dict[str, Any] = {}
    if "code" in selected:
        out["code"] = await code(embedder, source=getattr(args, "code_source", None) or ROOT)
    if "owner" in selected and args.owner_db and args.owner_queries:
        out.update(await owner(embedder, args.owner_db, args.owner_queries))
    if "documents" in selected:
        out["documents"] = await documents(embedder)
    if "routing" in selected:
        out["routing"] = await routing(embedder)
    if "tools" in selected:
        out["tools"] = await tools(embedder)
    out["health"] = embedder.health.as_dict()
    out["timing"] = embedder.timing()
    for task, value in out.items():
        if isinstance(value, dict) and "summary" in value:
            print(f"  {task}: {json.dumps(value['summary'], ensure_ascii=False)[:400]}", flush=True)
    return out
