"""
MCP tools doing the same job as a built-in or as another connector's (engine/integrations/mcp_duplicates.py, TODO 8d,
item 20; the owner's decisions of 2026-12-01):

  - nothing to choose (no MCP tool, one connector with the default switches): the list exactly as given;
  - builtin_duplicates: both (default, as before) | builtin (the MCP duplicate is not offered) | mcp (the built-in is
    replaced while its connector is not failing); per connector in its own entry;
  - duplicate_ranking latency: of the connectors offering the same job only the best measured one (mcp_stats), one
    that fails often last; only for stateless jobs or connectors sharing a duplicate_group; off = as before;
  - the selector: the request's list ranked, the chat's sticky list stable when the measurements change;
  - mcp_stats keeps the recent outcomes (a file written before them still loads);
  - live: CarlEgid's own test connector (tests/support/duplicate_tools_mcp_server.py) over stdio, two copies, the
    slower one measured and left out.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice.tool_selector import ToolSelector
from engine.integrations import mcp_breaker, mcp_stats
from engine.integrations.mcp_duplicates import job_of, quality, resolve
from engine.integrations.mcp_remote_tool import McpTool
from engine.tools.framework.base import Tool, ToolResult
from engine.tools.framework.registry import ToolRegistry

TEST_SERVER = Path(__file__).resolve().parents[2] / "support" / "duplicate_tools_mcp_server.py"
CONTEXT = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
    max_tool_output_chars=20000))))


class Builtin(Tool):
    group = "files"

    def __init__(self, name: str):
        self.name, self.description = name, f"The built-in {name}."

    async def run(self, arguments, context):
        return ToolResult("ok")


def connection(name: str, **config) -> SimpleNamespace:
    return SimpleNamespace(name=name, config=config, options={})


def remote(conn, tool: str) -> McpTool:
    return McpTool(conn, {"name": tool, "description": f"{tool} of {conn.name}", "inputSchema": {"type": "object"}})


def registry(*connections_tools) -> ToolRegistry:
    tools = [Builtin(name) for name in ("read_file", "fetch_webpage", "web_search", "git_log")]
    for conn, names in connections_tools:
        tools += [remote(conn, name) for name in names]
    return ToolRegistry(tools)


@pytest.fixture(autouse=True)
def clean(tmp_path):
    mcp_stats.configure(tmp_path)
    mcp_stats.forget()
    mcp_breaker.forget()
    yield
    mcp_stats.forget()
    mcp_breaker.forget()


def measured(table: dict):
    return lambda server: table.get(server, (1, 0.0))


def test_nothing_to_choose_gives_the_list_unchanged():
    names = ["read_file", "fetch_webpage", "mcp__a__fetch", "mcp__a__word_count"]
    assert resolve(names, registry()) == names                                     # no MCP tool
    one = registry((connection("a"), ["fetch", "read_file", "word_count"]))
    assert resolve(names, one) == names                                            # defaults, one connector
    assert resolve(names, one, computer_access=False) is names                     # no MCP tool can be offered


def test_jobs_by_name_and_alias():
    builtins = {"read_file", "fetch_webpage", "web_search", "find_files"}
    assert job_of("read_file", builtins) == "read_file"
    assert job_of("fetch", builtins) == "fetch_webpage" and job_of("brave_web_search", builtins) == "web_search"
    assert job_of("tavily-search", builtins) == "web_search" and job_of("search_files", builtins) == "find_files"
    assert job_of("word_count", builtins) == "word_count"


def test_builtin_mode_hides_the_mcp_duplicates_only():
    conn = connection("a")
    conn.options["builtin_duplicates"] = "builtin"
    tools = registry((conn, ["fetch", "read_file", "word_count"]))
    names = ["read_file", "mcp__a__read_file", "mcp__a__fetch", "mcp__a__word_count"]
    assert resolve(names, tools) == ["read_file", "fetch_webpage", "mcp__a__word_count"]
    # the list picked only the MCP copy: the built-in takes its place (the job stays offered), unless refused
    replaced: dict = {}
    assert resolve(["mcp__a__fetch"], tools, replaced=replaced) == ["fetch_webpage"]
    assert replaced == {"fetch_webpage": "mcp__a__fetch"}
    assert resolve(["mcp__a__fetch"], tools, permits=lambda tool: tool.name != "fetch_webpage") == []


def test_mcp_mode_replaces_the_builtin_while_its_connector_is_healthy():
    conn = connection("a", builtin_duplicates="mcp")                 # the connector's own entry
    tools = registry((conn, ["read_file", "fetch"]))
    replaced: dict = {}
    assert resolve(["read_file", "fetch_webpage", "web_search"], tools, replaced=replaced) == \
        ["mcp__a__read_file", "mcp__a__fetch", "web_search"]
    assert replaced == {"mcp__a__read_file": "read_file", "mcp__a__fetch": "fetch_webpage"}
    failing = measured({"a": (2, 0.0)})
    assert resolve(["read_file", "fetch_webpage"], tools, measured=failing) == ["read_file", "fetch_webpage"]
    # a list already holding the MCP copy (a chat's sticky list) gets the built-in back while the connector fails
    assert resolve(["mcp__a__read_file"], tools, rank=False, measured=failing) == ["read_file"]
    assert resolve(["mcp__a__read_file"], tools, rank=False) == ["mcp__a__read_file"]
    conn.config["builtin_duplicates"] = "both"                       # the entry wins over integrations.mcp_bridge
    conn.options["builtin_duplicates"] = "mcp"
    assert resolve(["read_file"], tools) == ["read_file"]


def test_ranking_prefers_the_lower_latency_and_drops_a_failing_connector():
    fast, slow, flaky = connection("fast"), connection("slow"), connection("flaky")
    tools = registry((slow, ["fetch"]), (flaky, ["fetch"]), (fast, ["fetch"]))
    names = ["web_search", "mcp__slow__fetch", "mcp__flaky__fetch", "mcp__fast__fetch"]
    table = {"fast": (0, 40.0), "slow": (0, 250.0), "flaky": (2, 0.0)}
    replaced: dict = {}
    assert resolve(names, tools, measured=measured(table), replaced=replaced) == ["web_search", "mcp__fast__fetch"]
    assert replaced == {"mcp__fast__fetch": "mcp__slow__fetch"}
    # a connector not measured yet comes after the measured healthy ones, before a failing one
    assert resolve(names, tools, measured=measured({"slow": (0, 900.0), "flaky": (2, 0.0)})) == \
        ["web_search", "mcp__slow__fetch"]
    assert resolve(names, tools, measured=measured({"flaky": (2, 0.0)})) == ["web_search", "mcp__fast__fetch"]
    for conn in (fast, slow, flaky):
        conn.options["duplicate_ranking"] = "off"
    assert resolve(names, tools, measured=measured(table)) == names                # off: as before


def test_same_name_is_not_the_same_tool_without_a_duplicate_group():
    """Two filesystem servers on different folders: read_file of each is a different tool."""
    home, work = connection("home"), connection("work")
    tools = registry((home, ["read_text_file"]), (work, ["read_text_file"]))
    names = ["mcp__home__read_text_file", "mcp__work__read_text_file"]
    assert resolve(names, tools, measured=measured({"work": (0, 5.0), "home": (0, 50.0)})) == names
    home.config["duplicate_group"] = work.config["duplicate_group"] = "mirror"
    assert resolve(names, tools, measured=measured({"work": (0, 5.0), "home": (0, 50.0)})) == \
        ["mcp__work__read_text_file"]


def test_a_sticky_list_keeps_its_first_duplicate():
    tools = registry((connection("a"), ["fetch"]), (connection("b"), ["fetch"]))
    names = ["mcp__a__fetch", "mcp__b__fetch"]
    b_faster = measured({"a": (0, 300.0), "b": (0, 10.0)})
    assert resolve(names, tools, measured=b_faster) == ["mcp__b__fetch"]
    assert resolve(names, tools, rank=False, measured=b_faster) == ["mcp__a__fetch"]
    assert resolve(["mcp__a__fetch"], tools, present={"mcp__b__fetch"}, measured=b_faster) == []
    # ...unless that duplicate's connector fails now: then the best one takes its place
    a_failing = measured({"a": (2, 0.0), "b": (0, 10.0)})
    assert resolve(names, tools, rank=False, measured=a_failing) == ["mcp__b__fetch"]
    assert resolve(["mcp__a__fetch"], tools, rank=False, measured=a_failing) == ["mcp__b__fetch"]


def test_quality_reads_mcp_stats_and_the_breaker():
    assert quality("new") == (1, 0.0)
    for seconds in (0.1, 0.2, 0.3):
        mcp_stats.record("good", seconds, True)
    assert quality("good") == (0, 200.0)
    for _ in range(3):
        mcp_stats.record("bad", 0.01, False)
    assert quality("bad")[0] == 2
    for _ in range(2):
        mcp_breaker.record("down", True)                           # two failures in a row open its circuit
    assert quality("down")[0] == 2
    # the recent outcomes decide: an old bad history no longer drops a connector that answers well now
    item = {"calls": 300, "failures": 200, "timeouts": 0, "durations": [0.05] * 100, "outcomes": [1] * 100,
            "last_error_at": None}
    mcp_stats._stats["healed"] = item
    assert quality("healed") == (0, 50.0)


def test_mcp_stats_keeps_recent_outcomes_and_reads_an_older_file(tmp_path):
    (tmp_path / "mcp").mkdir()
    (tmp_path / "mcp" / "stats.json").write_text(json.dumps({"old": {"calls": 5, "failures": 1, "timeouts": 0,
                                                                     "durations": [0.1] * 5, "last_error_at": None}}))
    mcp_stats.configure(tmp_path)
    mcp_stats._stats.clear()
    view = mcp_stats.summary("old")
    assert view["calls"] == 5 and view["recent_calls"] == 0 and view["recent_failure_rate"] is None
    mcp_stats.record("old", 0.1, False)
    mcp_stats._save()
    saved = json.loads((tmp_path / "mcp" / "stats.json").read_text())
    assert saved["old"]["outcomes"] == [0] and mcp_stats.summary("old")["recent_failure_rate"] == 1.0


class _NoEmbeddings:
    async def embed(self, model, texts):
        raise RuntimeError("no embeddings")


def test_the_selector_replaces_ranks_and_keeps_a_chat_stable(monkeypatch):
    fast, slow = connection("fast"), connection("slow")
    tools = registry((fast, ["fetch", "read_file"]), (slow, ["fetch"]))
    selector = ToolSelector(tools, _NoEmbeddings(), "embed")
    monkeypatch.setattr("engine.agents.tool_choice.tool_selector.selector.core_tools",
                        lambda: ("read_file", "fetch_webpage", "web_search"))
    fast.options["builtin_duplicates"] = slow.options["builtin_duplicates"] = "mcp"
    for _ in range(3):
        mcp_stats.record("fast", 0.30, True)
        mcp_stats.record("slow", 0.02, True)
    offered = [tool.name for tool in asyncio.run(selector.select("hello", True, conversation_id="c"))]
    assert offered == ["mcp__fast__read_file", "mcp__slow__fetch", "web_search"]
    assert selector.provenance("c")["mcp__slow__fetch"] == "base"
    for _ in range(100):                                          # the measurements turn round
        mcp_stats.record("fast", 0.01, True)
        mcp_stats.record("slow", 0.50, True)
    again = [tool.name for tool in asyncio.run(selector.select("hello", True, conversation_id="c"))]
    assert again == offered                                       # the chat's list (the cached prefix) is kept
    fresh = [tool.name for tool in asyncio.run(selector.select("hello", True, conversation_id="new"))]
    assert fresh == ["mcp__fast__read_file", "mcp__fast__fetch", "web_search"]
    found = asyncio.run(selector.search("fetch a page", True, set()))
    assert not {"mcp__fast__fetch", "mcp__slow__fetch"} <= {tool.name for tool in found}


def test_find_tools_never_adds_a_second_copy_of_an_active_job():
    """The fast connector's fetch is already offered in the turn: find_tools must not add the slow one's copy (found by
    the dense eval of 2026-12-01: ranked among find_tools' results alone, the slow copy came first)."""
    fast, slow = connection("fast"), connection("slow")
    tools = registry((fast, ["fetch"]), (slow, ["fetch"]))
    selector = ToolSelector(tools, _NoEmbeddings(), "embed")
    for _ in range(3):
        mcp_stats.record("fast", 0.01, True)
        mcp_stats.record("slow", 0.50, True)
    found = {tool.name for tool in asyncio.run(selector.search("fetch a page", True, {"mcp__fast__fetch"}))}
    assert "mcp__slow__fetch" not in found and "mcp__fast__fetch" not in found
    found = {tool.name for tool in asyncio.run(selector.search("fetch a page", True, set()))}
    assert "mcp__fast__fetch" in found and "mcp__slow__fetch" not in found


def test_live_test_connector_two_copies_the_slower_left_out():
    pytest.importorskip("mcp.types")
    from engine.integrations.mcp_bridge import STATUS_CONNECTED, McpBridge

    config = {name: {"command": sys.executable, "args": [str(TEST_SERVER), *extra], "permission": "auto",
                     "duplicate_group": "copies"}
              for name, extra in (("quick", []), ("late", ["--delay", "0.15"]))}
    bridge, tools = McpBridge(config, options={"pin_tools": False, "discover_probe": False}), ToolRegistry([
        Builtin("read_file"), Builtin("git_log"), Builtin("fetch_webpage")])

    async def scenario():
        await bridge.start(tools, SimpleNamespace(set_policy=lambda *_: None))
        try:
            assert all(c.status == STATUS_CONNECTED for c in bridge.connections), [c.error for c in bridge.connections]
            assert {"mcp__quick__git_log", "mcp__late__read_file", "mcp__quick__word_count"} <= {t.name for t in tools.all()}
            log = await tools.get("mcp__quick__git_log").run({"repo_path": str(TEST_SERVER.parents[2]), "max_count": 1}, CONTEXT)
            assert log.ok and log.output.strip()
            for name in ("quick", "late"):
                for _ in range(3):
                    assert (await tools.get(f"mcp__{name}__word_count").run({"text": "a b"}, CONTEXT)).output.startswith("2 words")
            names = ["mcp__late__fetch", "mcp__quick__fetch", "mcp__late__git_log", "mcp__quick__git_log"]
            assert resolve(names, tools) == ["mcp__quick__fetch", "mcp__quick__git_log"]
        finally:
            await bridge.stop()

    asyncio.run(scenario())
    assert mcp_stats.summary("late")["median_ms"] > mcp_stats.summary("quick")["median_ms"]
