"""
Offline evaluation of the per-turn tool choice end to end (TODO 8d (a), I219-16): for each user request the selector
offers a list (engine/agents/tool_choice/tool_selector/ ToolSelector.select: base set, keywords, semantic extras);
when the tool the request needs is not in it, the model can still reach it with find_tools (tool_search.py). Measured
on the same requests as tool_search_eval.py, written before any run (bench/embeddings/tool_queries.json):

  offered     the request's tool is in the list the turn starts with (no model needed: the selection itself)
  reachable   offered, or in find_tools' first 5 results for the request's own words (the fallback)
  size        tools offered (each one is a definition the model carries in its prompt)
  ms          milliseconds of the selection

The semantic extras need the embedding model through Ollama, on the CPU here (embedding_device = cpu), with the
selector's cached description embeddings copied (nothing of the engine's data changes). --no-dense: base and keywords
only, no Ollama.

    python scripts/eval/tool_selector_eval.py [--no-dense] [--json out.json]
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

REQUESTS = ROOT / "bench" / "embeddings" / "tool_queries.json"


class _NoEmbeddings:
    async def embed(self, model, texts):
        raise RuntimeError("no embeddings (--no-dense)")


async def run(dense: bool) -> dict:
    from engine.agents.tool_choice import tool_search
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.core.settings.loading import get_settings
    from engine.tools.framework.registry import ToolRegistry

    settings = get_settings()
    registry = ToolRegistry()
    tools = registry.select(computer_access=True)
    index = tool_search.LexicalIndex((d.name, d.description) for d in (t.definition() for t in tools))
    queries = json.loads(REQUESTS.read_text(encoding="utf-8"))["queries"]
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        cache = Path(folder) / "tool_embeddings.npz"
        source = ROOT / "data" / "cache" / "tool_embeddings.npz"
        if dense and source.exists():
            shutil.copy(source, cache)
        if dense:
            from engine.llm.backends.ollama_client import OllamaClient
            client = OllamaClient(settings.ollama.base_url)
            client.embedding_device = "cpu"
        else:
            client = _NoEmbeddings()
        selector = ToolSelector(registry, client, settings.memory.embedding_model, cache_path=cache)
        for item in queries:
            started = time.perf_counter()
            offered = [tool.name for tool in await selector.select(item["query"], computer_access=True)]
            ms = (time.perf_counter() - started) * 1000
            found = tool_search.ranked(index.scores(item["query"]))[:tool_search.MAX_RESULTS]
            hit = any(target in offered for target in item["targets"])
            rows.append({"id": item["id"], "lang": item["lang"], "offered": hit,
                         "reachable": hit or any(target in found for target in item["targets"]),
                         "size": len(offered), "ms": round(ms, 1)})
    total = len(rows)
    summary = {name: round(sum(row[name] for row in rows) / total, 3) for name in ("offered", "reachable")}
    summary.update(size_mean=round(sum(row["size"] for row in rows) / total, 1),
                   ms_median=sorted(row["ms"] for row in rows)[total // 2], requests=total, dense=dense,
                   misses=[row["id"] for row in rows if not row["reachable"]],
                   not_offered=[row["id"] for row in rows if not row["offered"]])
    return {"summary": summary, "rows": rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--no-dense", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    found = asyncio.run(run(not args.no_dense))
    print(json.dumps(found["summary"], indent=1))
    if args.json:
        args.json.write_text(json.dumps(found, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
