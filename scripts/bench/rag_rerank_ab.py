#!/usr/bin/env python3
"""
A/B of the RAG reranker on the private-document benchmark (bench/rag_qa/, scripts/bench/run_rag_bench.py): the same
index, every question searched twice, without and with the reranker, scored with run_rag_bench's rules
(source_hit@k, answer_recall@k, MRR, nDCG@k; questions with a "gap" or an OCR need are reported apart).

Offline by default (no Ollama, no GPU): the deterministic bag-of-words embedder of run_rag_bench builds the index;
the reranker is the "llamacpp" backend (engine/knowledge/reranker_server.py) on the CPU, with NO time budget (the
quality is measured, not the engine's 5 s cap) and a long request timeout. `--embedding-model bge-m3` indexes with a
real Ollama embedding model instead (that one needs Ollama).

    python scripts/bench/rag_rerank_ab.py                                   # GGUF and llama-server found like the engine
    python scripts/bench/rag_rerank_ab.py --gguf ~/00_MODELLI_LLM/Qwen3-Reranker-0.6B/qwen3-reranker-0.6b-q8_0.gguf \\
        --port 8787 --out /tmp/rerank_ab.json
Exit code 0 when the reranked arm loses nothing on source_hit@k / answer_recall@k / MRR, 1 otherwise, 2 when the
reranker cannot run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))

import run_rag_bench as bench  # noqa: E402

HEADLINE = ("source_hit_at_k", "answer_recall_at_k", "mrr", "ndcg_at_k")


async def search(index, item: dict, collections: dict, top_k: int, rerank: bool, trace: dict | None = None):
    from engine.knowledge.retrieval import heuristic_subquestions, is_complex_question

    question = item["question"]
    subqueries = heuristic_subquestions(question) if is_complex_question(question) else []
    started = time.monotonic()
    hits = await index.search(question, None, top_k=top_k, collection_id=collections.get(item.get("collection") or ""),
                              subqueries=subqueries, rerank=rerank, trace=trace)
    return hits, time.monotonic() - started


def reranker_for(index, args):
    from engine.core.settings import get_settings
    from engine.knowledge.reranker import Reranker, hub_cache_dirs
    from engine.knowledge.reranker_server import LlamaRerankConfig, llama_server_binary

    settings = get_settings()
    binary = args.binary or llama_server_binary(settings.llamacpp)
    roots = [Path(settings.paths.models_dir), *hub_cache_dirs()]
    log_file = Path(args.log) if args.log else Path(settings.paths.data_dir) / "llamacpp-reranker.log"
    config = LlamaRerankConfig(binary=lambda: binary, models_dirs=roots, log_file=log_file, context=args.context,
                               threads=args.threads, gpu_layers=0, idle_s=0, budget_s=0, timeout_s=args.timeout)
    reranker = Reranker("llamacpp", args.gguf or "", index._client, None, None, args.candidates, llama=config)
    if args.port:
        from engine.knowledge.reranker_server import RerankerServer
        reranker._server_factory = lambda gguf, cfg, gpu: RerankerServer(gguf, cfg, gpu, port_finder=lambda: args.port)
    return reranker


async def run(args) -> dict:
    spec = bench.load_questions()
    if args.embedding_model:
        from engine.core.settings import get_settings
        from engine.llm.backends.ollama_client import OllamaClient
        settings = get_settings()
        embedder = OllamaClient(settings.ollama.base_url, settings.ollama.request_timeout_s, settings.ollama.keep_alive)
    else:
        embedder = bench.HashEmbedder()
    model = args.embedding_model or "hash-embedder"
    with tempfile.TemporaryDirectory(prefix="carlegid-rerank-ab-") as tmp:
        documents, generated = bench.prepare_documents(Path(tmp))
        index, database, collections, _ = await bench.build_index(Path(tmp), documents, embedder, model, spec, generated)
        reranker = index._reranker = reranker_for(index, args)
        index.options.reranker = "llamacpp"
        status = await reranker.status()
        if not status.available:
            database.close()
            return {"error": f"no reranker: {status.reason or 'no reranker GGUF / llama-server'}"}
        arms: dict[str, list[dict]] = {"off": [], "on": []}
        reranked = 0
        try:
            for item in spec["questions"]:
                for arm in ("off", "on"):
                    trace: dict = {}
                    hits, seconds = await search(index, item, collections, args.top_k, arm == "on", trace)
                    reranked += arm == "on" and bool(trace.get("reranker"))
                    arms[arm].append(bench.score_retrieval(item, hits, documents, spec["collections"], args.top_k,
                                                           seconds))
                if args.verbose:
                    print(item["id"], arms["on"][-1].get("retrieval_s"), file=sys.stderr)
        finally:
            await reranker.shutdown()
            database.close()
    summaries = {arm: bench.summarize(rows) for arm, rows in arms.items()}
    delta = {key: round((summaries["on"][key] or 0) - (summaries["off"][key] or 0), 3) for key in HEADLINE}
    changed = [{"id": off["id"], "off": off.get("reciprocal_rank"), "on": on.get("reciprocal_rank")}
               for off, on in zip(arms["off"], arms["on"]) if off.get("reciprocal_rank") != on.get("reciprocal_rank")]
    return {"embedder": model, "reranker": f"{status.backend}:{status.model}", "device": status.device,
            "top_k": args.top_k, "questions": len(spec["questions"]), "reranked_searches": reranked,
            "off": {key: summaries["off"][key] for key in (*HEADLINE, "retrieval_s")},
            "on": {key: summaries["on"][key] for key in (*HEADLINE, "retrieval_s")},
            "delta": delta, "changed_rank": changed, "rows": arms if args.rows else None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gguf", help="the reranker GGUF (default: found like the engine does)")
    parser.add_argument("--binary", help="llama-server (default: the llama.cpp backend's choice)")
    parser.add_argument("--port", type=int, default=0, help="0 = a free port")
    parser.add_argument("--threads", type=int, default=0, help="0 = the engine's default")
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--candidates", type=int, default=16, help="fused candidates reranked (the CPU limit is 16)")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds a rerank request may take")
    parser.add_argument("--top-k", type=int, default=bench.TOP_K)
    parser.add_argument("--embedding-model", help="LIVE: index with this Ollama embedding model (needs Ollama)")
    parser.add_argument("--log", help="the server log (default: data/llamacpp-reranker.log)")
    parser.add_argument("--out", type=Path, help="write the JSON report here")
    parser.add_argument("--rows", action="store_true", help="include every scored row in the report")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(run(args))
    text = json.dumps({key: value for key, value in report.items() if value is not None}, indent=1, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    if "error" in report:
        return 2
    return 0 if all(report["delta"][key] >= 0 for key in ("source_hit_at_k", "answer_recall_at_k", "mrr")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
