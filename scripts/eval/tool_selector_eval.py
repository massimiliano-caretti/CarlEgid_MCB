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

--mcp (item 20, TODO 8d (a)(c)): the same measures with MCP tools. CarlEgid's own test connector
(tests/support/duplicate_tools_mcp_server.py: stdio, offline, nothing downloaded) is started through the real bridge;
its tools duplicate read_file, list_directory, git_log, file_outline, fetch_webpage and web_search, and word_count
duplicates nothing. The requests are tool_queries.json plus tool_queries_mcp.json (the duplicated jobs, written
before any run); a request is served when its tool OR an MCP tool doing the same job is offered. Arms:

  none                   no connector (the reference)
  both | builtin | mcp   integrations.mcp_bridge.builtin_duplicates (engine/integrations/mcp_duplicates.py)
  ranking                three copies of the connector in one duplicate_group: fast, slow (--delay) and failing
                         (--fail), each called CALLS times first (mcp_stats in a temporary folder); for every
                         duplicated request, the connectors offered and the latency / failures of their calls,
                         duplicate_ranking latency vs off

Measured per arm: offered, reachable, size, chars (the offered definitions' JSON: what the model carries), both_offered
(a built-in and its MCP duplicate offered together), via_mcp (requests served by an MCP tool), ms; and resolve_us, what
the duplicate switches cost a turn.

    python scripts/eval/tool_selector_eval.py [--no-dense] [--mcp] [--json out.json]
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
MCP_REQUESTS = ROOT / "bench" / "embeddings" / "tool_queries_mcp.json"
TEST_SERVER = ROOT / "tests" / "support" / "duplicate_tools_mcp_server.py"
SLOW_S = 0.25           # the slow connector's delay per call
CALLS = 4               # calls of each connector before the ranking is measured (mcp_duplicates.MIN_CALLS is 3)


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


def _client(dense: bool):
    if not dense:
        return _NoEmbeddings()
    from engine.core.settings.loading import get_settings
    from engine.llm.backends.ollama_client import OllamaClient
    client = OllamaClient(get_settings().ollama.base_url)
    client.embedding_device = "cpu"
    return client


def _builtins(registry) -> set[str]:
    return {tool.name for tool in registry.all() if tool.group != "mcp" or getattr(tool, "remote_name", None) is None}


def _job(tool, builtins: set[str]) -> str:
    """The job a tool does: its own name for a built-in, mcp_duplicates.job_of for an MCP connector's tool."""
    from engine.integrations.mcp_duplicates import job_of
    remote = getattr(tool, "remote_name", None)
    return job_of(remote, builtins) if remote is not None and tool.group == "mcp" else tool.name


async def _measure(selector, registry, queries: list[dict]) -> dict:
    """offered / reachable / size / chars / both_offered / via_mcp / ms over the requests (a job counts as served)."""
    builtins = _builtins(registry)
    rows = []
    for item in queries:
        started = time.perf_counter()
        offered = await selector.select(item["query"], computer_access=True)
        ms = (time.perf_counter() - started) * 1000
        found = await selector.search(item["query"], True, {tool.name for tool in offered})
        jobs: dict[str, list] = {}
        for tool in offered:
            jobs.setdefault(_job(tool, builtins), []).append(tool)
        found_jobs = {_job(tool, builtins) for tool in found[:5]}
        hit = [target for target in item["targets"] if target in jobs]
        rows.append({"id": item["id"], "offered": bool(hit),
                     "reachable": bool(hit) or any(target in found_jobs for target in item["targets"]),
                     "size": len(offered), "chars": sum(len(json.dumps(tool.schema())) for tool in offered),
                     "both_offered": any(len({tool.group == "mcp" for tool in group}) > 1 for group in jobs.values()),
                     "via_mcp": any(tool.group == "mcp" for target in hit for tool in jobs[target]),
                     "ms": round(ms, 1)})
    total = len(rows)
    duplicated = [row for row in rows if row["id"].startswith("m")]

    def share(name: str, subset: list[dict] = rows) -> float:
        return round(sum(row[name] for row in subset) / max(1, len(subset)), 3)

    return {"offered": share("offered"), "reachable": share("reachable"), "offered_dup_jobs": share("offered", duplicated),
            "size_mean": round(sum(row["size"] for row in rows) / total, 1),
            "chars_mean": round(sum(row["chars"] for row in rows) / total), "both_offered": share("both_offered"),
            "via_mcp": share("via_mcp"), "ms_median": sorted(row["ms"] for row in rows)[total // 2], "requests": total,
            "not_offered": [row["id"] for row in rows if not row["offered"]]}


def _resolve_cost(registry, repeat: int = 2000) -> float:
    """Microseconds of one mcp_duplicates.resolve over a turn-sized list (the selector calls it twice per turn)."""
    from engine.agents.tool_choice.tool_selector import core_tools
    from engine.integrations.mcp_duplicates import resolve
    names = [*core_tools(), *(tool.name for tool in registry.all() if tool.group == "mcp")][:30]
    started = time.perf_counter()
    for _ in range(repeat):
        resolve(names, registry, rank=True)
    return round((time.perf_counter() - started) / repeat * 1e6, 1)


def _server(*extra: str, group: str = "") -> dict:
    entry = {"command": sys.executable, "args": [str(TEST_SERVER), *extra], "permission": "auto"}
    return {**entry, "duplicate_group": group} if group else entry


async def _bridge(config: dict, registry):
    from types import SimpleNamespace

    from engine.integrations.mcp_bridge import STATUS_CONNECTED, McpBridge
    bridge = McpBridge(config, options={"pin_tools": False, "discover_probe": False})
    await bridge.start(registry, SimpleNamespace(set_policy=lambda *_: None))
    down = [connection.name for connection in bridge.connections if connection.status != STATUS_CONNECTED]
    if down:
        await bridge.stop()
        raise RuntimeError(f"test connector not connected: {down}")
    return bridge


def _set(bridge, **options) -> None:
    for connection in bridge.connections:
        connection.options.update(options)


async def _ranking(selector, registry, bridge, queries: list[dict]) -> dict:
    """The ranking arm (module docstring): which connectors each duplicated request offers, and their calls."""
    from types import SimpleNamespace

    from engine.integrations import mcp_stats
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        max_tool_output_chars=20000))), project_root=None, conversation_id=None, workspace=Path(tempfile.gettempdir()))
    for connection in bridge.connections:                  # the history the ranking reads
        for _ in range(CALLS):
            await registry.get(f"mcp__{connection.name}__word_count").run({"text": "one two"}, context)
    builtins = _builtins(registry)
    arguments = {"read_file": {"path": str(ROOT / "README.md")}, "list_directory": {"path": str(ROOT / "docs")},
                 "git_log": {"repo_path": str(ROOT), "max_count": 3}, "file_outline": {"path": str(TEST_SERVER)},
                 "fetch": {"url": "https://example.org"}, "brave_web_search": {"query": "test"}}
    arms: dict = {}
    for mode in ("off", "latency"):
        _set(bridge, duplicate_ranking=mode)
        rows = []
        for item in (query for query in queries if query["targets"] != ["word_count"]):
            offered = await selector.select(item["query"], computer_access=True)
            # offered with the turn's list, or through find_tools (the route without embeddings, --no-dense)
            found = await selector.search(item["query"], True, {tool.name for tool in offered})
            mine = [tool for tool in [*offered, *found[:5]]
                    if tool.group == "mcp" and _job(tool, builtins) in item["targets"]]
            calls = []
            for tool in mine:
                started = time.perf_counter()
                result = await tool.run(arguments[tool.remote_name], context)
                calls.append(((time.perf_counter() - started) * 1000, result.ok))
            rows.append({"id": item["id"], "servers": sorted(tool.server_name for tool in mine),
                         "ms_mean": round(sum(ms for ms, _ in calls) / len(calls), 1) if calls else None,
                         "failing": sum(not ok for _, ok in calls), "size": len(offered)})
        served = [row for row in rows if row["servers"]]
        offers = sum(len(row["servers"]) for row in served)
        arms[mode] = {"requests": len(rows), "with_mcp_tool": len(served),
                      "connectors_per_request": round(offers / max(1, len(served)), 2),
                      "expected_call_ms": round(sum(row["ms_mean"] for row in served) / max(1, len(served)), 1),
                      "failing_share": round(sum(row["failing"] for row in served) / max(1, offers), 3),
                      "size_mean": round(sum(row["size"] for row in rows) / max(1, len(rows)), 1),
                      "chosen": sorted({server for row in served for server in row["servers"]})}
    arms["measured"] = {name: mcp_stats.summary(name) for name in ("fast", "slow", "flaky")}
    return arms


async def run_mcp(dense: bool) -> dict:
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.core.settings.loading import get_settings
    from engine.integrations import mcp_breaker, mcp_stats
    from engine.tools.framework.registry import ToolRegistry

    settings = get_settings()
    queries = (json.loads(REQUESTS.read_text(encoding="utf-8"))["queries"]
               + json.loads(MCP_REQUESTS.read_text(encoding="utf-8"))["queries"])
    found: dict = {"dense": dense}
    with tempfile.TemporaryDirectory() as folder:
        mcp_stats.configure(folder)                       # nothing of the engine's data changes
        mcp_stats.forget()
        mcp_breaker.forget()
        cache = Path(folder) / "tool_embeddings.npz"
        source = ROOT / "data" / "cache" / "tool_embeddings.npz"
        if dense and source.exists():
            shutil.copy(source, cache)
        registry = ToolRegistry()
        selector = ToolSelector(registry, _client(dense), settings.memory.embedding_model, cache_path=cache)
        found["none"] = await _measure(selector, registry, queries)
        found["resolve_us_no_mcp"] = _resolve_cost(registry)
        bridge = await _bridge({"testmcp": _server()}, registry)
        try:
            for mode in ("both", "builtin", "mcp"):
                _set(bridge, builtin_duplicates=mode)
                found[mode] = await _measure(selector, registry, queries)
            found["resolve_us"] = _resolve_cost(registry)
        finally:
            await bridge.stop()
        registry = ToolRegistry()
        selector = ToolSelector(registry, _client(dense), settings.memory.embedding_model, cache_path=cache)
        bridge = await _bridge({"fast": _server(group="dup-test"), "flaky": _server("--fail", group="dup-test"),
                                "slow": _server("--delay", str(SLOW_S), group="dup-test")}, registry)
        try:
            found["ranking"] = await _ranking(selector, registry, bridge, [q for q in queries if q["id"].startswith("m")])
        finally:
            await bridge.stop()
        mcp_stats.forget()
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--no-dense", action="store_true")
    parser.add_argument("--mcp", action="store_true", help="the arms with CarlEgid's test MCP connector")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    if args.mcp:
        found = asyncio.run(run_mcp(not args.no_dense))
        print(json.dumps(found, indent=1))
        if args.json:
            args.json.write_text(json.dumps(found, indent=1), encoding="utf-8")
        return 0
    found = asyncio.run(run(not args.no_dense))
    print(json.dumps(found["summary"], indent=1))
    if args.json:
        args.json.write_text(json.dumps(found, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
