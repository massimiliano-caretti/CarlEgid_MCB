#!/usr/bin/env python3
"""
LIVE check of the RAG reranker on llama-server --reranking (engine/knowledge/reranker_server.py), on the CPU.

Starts the real server exactly as the engine does (the llama.cpp backend's build, the GPUs hidden, --device none,
-ngl 0), reranks Italian and English passages, prints the timings and stops it. Not run by the tests.

  load        start until /health answers (model loaded)
  first call  the first /v1/rerank (5 passages)
  warm call   20 passages of 900 characters in one request (the engine sends at most 16 on the CPU), twice;
              the better time is the headline

    python scripts/bench/reranker_live_check.py                      # GGUF and llama-server found like the engine
    python scripts/bench/reranker_live_check.py --gguf ~/00_MODELLI_LLM/Qwen3-Reranker-0.6B/qwen3-reranker-0.6b-q8_0.gguf \\
        --port 8787 --threads 8 --json
Exit code 0 when the relevant passage ranks first in both languages, 1 otherwise, 2 when nothing can run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))

ITALIAN = ("Qual è la capitale d'Italia?", [
    "Il pomodoro si semina in primavera, in un terreno ben drenato e al sole.",
    "Roma è la capitale della Repubblica Italiana e il comune più popoloso del paese.",
    "La fattura n. 2024-118 è stata pagata con bonifico il 12 marzo.",
    "Milano è il principale centro finanziario italiano, sede della Borsa.",
    "La caldaia va revisionata ogni due anni da un tecnico abilitato.",
])
ENGLISH_QUERY = "How often must the boiler be serviced?"
ENGLISH = [
    "The boiler must be serviced every two years by a certified technician; keep the report.",
    "Tomatoes need full sun and regular watering in summer.",
    "The quarterly report shows revenue up 4 percent on the previous year.",
    "Rome was founded, according to legend, in 753 BC by Romulus.",
    "Back up the documents folder before upgrading the operating system.",
    "Il contratto di affitto si rinnova automaticamente ogni quattro anni salvo disdetta.",
    "Python lists are mutable; tuples are not.",
    "The invoice 2024-118 was paid by bank transfer on 12 March.",
    "Il medico consiglia di bere almeno un litro e mezzo d'acqua al giorno.",
    "Garden tools should be cleaned and oiled before winter storage.",
]


def warm_passages(count: int) -> list[str]:
    """count passages of realistic length (a search excerpt): the English ones grown to about 900 characters."""
    passages = []
    for index in range(count):
        base = ENGLISH[index % len(ENGLISH)]
        passages.append((base + " ") * max(1, 900 // (len(base) + 1)))
    return passages


async def run(args) -> dict:
    from engine.core.settings import get_settings
    from engine.knowledge.reranker import LLAMACPP_CPU_PASSAGE_CHARS, hub_cache_dirs
    from engine.knowledge.reranker_server import (LlamaRerankConfig, RerankerServer, find_reranker_gguf,
                                                  llama_server_binary, passage_limit)

    settings = get_settings()
    gguf = str(Path(args.gguf).expanduser()) if args.gguf else find_reranker_gguf(
        "", [Path(settings.paths.models_dir), *hub_cache_dirs()])
    binary = args.binary or llama_server_binary(settings.llamacpp)
    if not gguf or not binary:
        return {"error": f"nothing to run: gguf={gguf} llama-server={binary}"}
    log_file = Path(args.log) if args.log else Path(settings.paths.data_dir) / "llamacpp-reranker.log"
    config = LlamaRerankConfig(binary=lambda: binary, log_file=log_file, context=args.context, threads=args.threads,
                               gpu_layers=0, idle_s=0)
    server = RerankerServer(gguf, config, port_finder=(lambda: args.port) if args.port else None)
    report = {"gguf": gguf, "binary": binary, "threads": args.threads or "default", "context": args.context}
    try:
        started = time.monotonic()
        await server._ensure()
        report["load_s"] = round(time.monotonic() - started, 2)
        query, passages = ITALIAN
        started = time.monotonic()
        scores = await server.rerank(query, passages)
        report["first_call_s"] = round(time.monotonic() - started, 2)
        report["italian_top"] = passages[max(range(len(scores)), key=scores.__getitem__)]
        report["italian_scores"] = [round(score, 4) for score in scores]
        limit = passage_limit(args.context, ENGLISH_QUERY, LLAMACPP_CPU_PASSAGE_CHARS)
        warm = [passage[:limit] for passage in warm_passages(args.passages)]
        timings = []
        for _ in range(2):
            started = time.monotonic()
            scores = await server.rerank(ENGLISH_QUERY, warm)
            timings.append(round(time.monotonic() - started, 2))
        report["warm_passages"], report["warm_passage_chars"] = len(warm), limit
        report["warm_call_s"], report["warm_calls_s"] = min(timings), timings
        best = max(range(len(scores)), key=scores.__getitem__)
        report["english_top_ok"] = best % len(ENGLISH) == 0
        report["italian_top_ok"] = report["italian_top"].startswith("Roma")
    finally:
        await server.shutdown()
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gguf", help="the reranker GGUF (default: found like the engine does)")
    parser.add_argument("--binary", help="llama-server (default: the llama.cpp backend's choice)")
    parser.add_argument("--port", type=int, default=0, help="0 = a free port")
    parser.add_argument("--threads", type=int, default=0, help="0 = the engine's default")
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--passages", type=int, default=20)
    parser.add_argument("--log", help="the server log (default: data/llamacpp-reranker.log, as the engine)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(run(args))
    print(json.dumps(report, indent=1, ensure_ascii=False) if args.json else
          "\n".join(f"{key}: {value}" for key, value in report.items()))
    if "error" in report:
        return 2
    return 0 if report.get("italian_top_ok") and report.get("english_top_ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
