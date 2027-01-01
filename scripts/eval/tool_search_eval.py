"""
Offline evaluation of find_tools' search (engine/agents/tool_choice/tool_search.py): every variant on the same
queries, ranked against the tools that answer them.

  sets     bench/tools/find_tools_queries.json   what models write in find_tools (words, guessed names, Italian)
           bench/embeddings/tool_queries.json     user requests (a model sometimes passes the request itself)
  variants previous (word counts, the search before tool_search.py), bm25, keywords, dense, and their RRF fusions
  metrics  hit@1/3/5/10, reciprocal rank, results returned (each one is a tool definition the model then carries),
           milliseconds per query
The dense variant needs the embedding model (memory.embedding_model) through Ollama: it runs on the CPU here
(embedding_device = cpu, never the GPU) and the descriptions' embeddings come from the selector's cache on disk,
copied, so nothing of the engine's data changes. --no-dense: the lexical variants only, no Ollama.

    python scripts/eval/tool_search_eval.py [--no-dense] [--json out.json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.dev.embedding_ab import rank_metrics, summarize_rows  # noqa: E402

SETS = {"find_tools": ROOT / "bench" / "tools" / "find_tools_queries.json",
        "requests": ROOT / "bench" / "embeddings" / "tool_queries.json"}
METRICS = ("hit@1", "hit@3", "hit@5", "hit@10", "rr", "returned", "ms")


def previous_search(tools: list, query: str) -> list[str]:
    """The search before tool_search.py (ToolSelector.search up to 2026-10-24), kept here as the baseline."""
    import re
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    scored = []
    for tool in tools:
        text = "{0.name} {0.description}".format(tool.definition()).lower()
        score = sum(text.count(word) for word in words)
        if score:
            scored.append((score, tool.name))
    return [name for _, name in sorted(scored, key=lambda item: item[0], reverse=True)[:10]]


async def dense_scorer(registry, cache_dir: Path):
    """query -> {name: cosine} with the selector's own embeddings (None when the embedding model is not there)."""
    import numpy as np

    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.core.settings.loading import get_settings
    from engine.llm.backends.ollama_client import OllamaClient

    settings = get_settings()
    source = ROOT / "data" / "cache" / "tool_embeddings.npz"
    cache = cache_dir / "tool_embeddings.npz"
    if source.exists():
        shutil.copy(source, cache)
    client = OllamaClient(settings.ollama.base_url)
    client.embedding_device = "cpu"
    selector = ToolSelector(registry, client, settings.memory.embedding_model, cache_path=cache)
    names, matrix = await selector._tool_embeddings()
    if matrix is None:
        return None

    async def score(query: str) -> dict[str, float]:
        vector = np.asarray((await client.embed(settings.memory.embedding_model, [selector.query_text(query)]))[0],
                            dtype=np.float32)
        vector /= np.linalg.norm(vector) + 1e-9
        return {name: float(value) for name, value in zip(names, matrix @ vector)}
    return score


async def run(dense: bool) -> dict:
    from engine.agents.tool_choice import tool_search
    from engine.agents.tool_choice.tool_selector import keyword_tool_names
    from engine.tools.framework.registry import ToolRegistry

    registry = ToolRegistry()
    tools = registry.select(computer_access=True)
    started = time.perf_counter()
    index = tool_search.LexicalIndex((d.name, d.description) for d in (t.definition() for t in tools))
    build_ms = (time.perf_counter() - started) * 1000
    known = set(index.names)
    with tempfile.TemporaryDirectory() as folder:
        scorer = await dense_scorer(registry, Path(folder)) if dense else None
        out = {"tools": len(tools), "index_build_ms": round(build_ms, 2), "dense": scorer is not None, "sets": {}}
        for set_name, path in SETS.items():
            queries = json.loads(path.read_text(encoding="utf-8"))["queries"]
            variants: dict[str, list[dict]] = {}

            def add(variant: str, item: dict, ranking: list[str], ms: float) -> None:
                ranking = ranking[:10 if variant == "previous" else tool_search.MAX_RESULTS]   # previous: its own 10
                row = {"id": item["id"], **rank_metrics(ranking, item["targets"], ks=(1, 3, 5, 10)),
                       "returned": len(ranking), "ms": ms}
                variants.setdefault(variant, []).append(row)

            for item in queries:
                query = item["query"]
                missing = [t for t in item["targets"] if t not in known]
                if missing:
                    raise SystemExit(f"{item['id']}: unknown target(s) {missing}")
                t0 = time.perf_counter()
                add("previous", item, previous_search(tools, query), (time.perf_counter() - t0) * 1000)
                t0 = time.perf_counter()
                lexical = tool_search.ranked(index.scores(query))
                lexical_ms = (time.perf_counter() - t0) * 1000
                add("bm25", item, lexical, lexical_ms)
                t0 = time.perf_counter()
                keywords = [n for n in keyword_tool_names(query.lower()) if n in known]
                keyword_ms = (time.perf_counter() - t0) * 1000
                add("keywords", item, keywords, keyword_ms)
                add("bm25+keywords", item, tool_search.fuse([lexical, keywords]), lexical_ms + keyword_ms)
                if scorer is not None:
                    t0 = time.perf_counter()
                    similarity = await scorer(query)
                    dense_ms = (time.perf_counter() - t0) * 1000
                    by_similarity = tool_search.ranked(similarity)
                    floor = [n for n in by_similarity if similarity[n] >= tool_search.DENSE_FLOOR]
                    add("dense", item, by_similarity, dense_ms)
                    add("bm25+dense", item, tool_search.fuse([lexical, floor]), lexical_ms + dense_ms)
                    add("bm25+keywords+dense", item, tool_search.fuse([lexical, keywords, floor]),
                        lexical_ms + keyword_ms + dense_ms)
            out["sets"][set_name] = {variant: summarize_rows(rows, METRICS) for variant, rows in variants.items()}
            out["sets"][set_name]["_misses"] = {variant: [r["id"] for r in rows if not r["hit@5"]]
                                                for variant, rows in variants.items()}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--no-dense", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    logging.disable(logging.WARNING)
    result = asyncio.run(run(dense=not args.no_dense))
    for set_name, variants in result["sets"].items():
        print(f"\n{set_name}")
        print(f"  {'variant':22}" + "".join(f"{m:>9}" for m in METRICS))
        for variant, summary in variants.items():
            if variant.startswith("_"):
                continue
            print(f"  {variant:22}" + "".join(f"{(summary.get(m) or 0):9.3f}" for m in METRICS))
    print(f"\ntools {result['tools']}, index built in {result['index_build_ms']} ms, dense: {result['dense']}")
    if args.json:
        args.json.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
