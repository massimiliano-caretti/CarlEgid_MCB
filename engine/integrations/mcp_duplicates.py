"""
MCP tools that do the same job as another tool (TODO 8d (b)(c), item 20; the owner's decision of 2026-12-01): which one
a turn offers. Called by the tool selector (engine/agents/tool_choice/tool_selector/selector.py) on the list a turn
starts with and on find_tools' results; with no MCP tool registered it returns the list unchanged at once.

The job of an MCP tool (job_of): the built-in tool it duplicates when its remote name is a built-in's name or a known
alias of one (ALIASES: the names the common public servers use), else its own remote name (lower case, "-" as "_").

Two switches (integrations.mcp_bridge; builtin_duplicates also per connector in its mcp_servers.json entry):

  builtin_duplicates   both (default: as before, the built-in and its MCP duplicate are both offered)
                       | builtin (an MCP tool that duplicates a registered built-in is not offered: the built-in does it,
                         offered in its place)
                       | mcp (the built-in is replaced by its MCP duplicate, while that connector is not failing; once
                         it fails, the built-in comes back in its place)
  duplicate_ranking    latency (default) | off
                       Of the connectors offering the same job only ONE is offered: the best measured (mcp_stats.py):
                         1. a connector that fails often comes last: its circuit is open (mcp_breaker.py), or at least
                            FAILING_RATE of its last calls failed (at least MIN_CALLS calls; the whole history when the
                            recent one was not kept yet);
                         2. then the lower median latency (at least MIN_CALLS calls); a connector not measured yet
                            comes after the measured healthy ones;
                         3. then the connector's name (the same answer at every turn).
                       The same job means interchangeable connectors, so ONLY: a job whose answer depends on its
                       arguments alone (STATELESS_JOBS: a web search, a page fetch), or connectors the owner declares
                       interchangeable with the same `duplicate_group` in their mcp_servers.json entries. Two
                       filesystem servers on different folders offer tools of the same name that are NOT the same
                       tool: without a duplicate_group both stay offered.

Stability: the turn's tool definitions are the cached prompt prefix. The selector ranks the list it builds for a
request (rank=True), then keeps the chat's sticky list and resolves it with rank=False: a duplicate already in the
list stays (the first one present wins), so a change of the measured latencies never reshuffles a chat's tools; only
a duplicate whose connector fails (open circuit, or too many failed calls) is replaced there by the best one.
"""

from __future__ import annotations

import sys
import weakref
from typing import Any, Callable, Iterable

MODES = ("both", "builtin", "mcp")
RANKINGS = ("latency", "off")
FAILING_RATE = 0.5      # this share of failed calls (recent ones when kept) drops a connector to the end
MIN_CALLS = 3           # fewer calls than this: the failure rate and the median do not count yet
# Remote names of the common public MCP servers -> the built-in tool doing the same job (an exact built-in name, e.g.
# the filesystem server's read_file or the git server's git_log, needs no entry)
ALIASES = {
    "fetch": "fetch_webpage",               # @modelcontextprotocol/server-fetch
    "search_files": "find_files",           # @modelcontextprotocol/server-filesystem
    "brave_web_search": "web_search",       # brave-search
    "tavily_search": "web_search",          # tavily-mcp ("tavily-search")
    "web_search_exa": "web_search",         # exa-mcp-server
    "duckduckgo_web_search": "web_search",
}
STATELESS_JOBS = frozenset({"web_search", "fetch_webpage"})


def normalised(name: str) -> str:
    return str(name or "").strip().lower().replace("-", "_")


def job_of(remote_name: str, builtins: Iterable[str]) -> str:
    """The job of a remote tool: the built-in it duplicates, else its own normalised name."""
    name = normalised(remote_name)
    alias = ALIASES.get(name, name)
    return alias if alias in builtins else name


def _option(tool: Any, key: str, default: str, config: dict | None = None, options: dict | None = None) -> str:
    """A connector's own value (its mcp_servers.json entry), else integrations.mcp_bridge's (connector_option)."""
    connection = tool.connection
    config = (getattr(connection, "config", None) or {}) if config is None else config
    options = (getattr(connection, "options", None) or {}) if options is None else options
    value = config[key] if key in config else options.get(key, default)
    return str(value or default).strip().lower()


def builtin_mode(tool: Any, config: dict | None = None, options: dict | None = None) -> str:
    mode = _option(tool, "builtin_duplicates", "both", config, options)
    return mode if mode in MODES else "both"


def ranking(tool: Any, config: dict | None = None, options: dict | None = None) -> str:
    mode = _option(tool, "duplicate_ranking", "latency", config, options)
    return mode if mode in RANKINGS else "latency"


def quality(server: str) -> tuple[int, float]:
    """(0 measured healthy, 1 not measured, 2 failing; the median latency in ms): the lower, the better."""
    from engine.integrations import mcp_breaker, mcp_stats
    if mcp_breaker.blocked_for(server):
        return 2, 0.0
    view = mcp_stats.summary(server)
    if not view:
        return 1, 0.0
    recent = view.get("recent_calls") or 0
    rate, calls = ((view.get("recent_failure_rate"), recent) if recent >= MIN_CALLS
                   else (view.get("failure_rate"), view.get("calls") or 0))
    if calls >= MIN_CALLS and (rate or 0) >= FAILING_RATE:
        return 2, 0.0
    if (view.get("calls") or 0) >= MIN_CALLS and view.get("median_ms") is not None:
        return 0, float(view["median_ms"])
    return 1, 0.0


class _Remote:
    """What resolve() needs of one MCP tool, read once per call."""
    __slots__ = ("tool", "name", "server", "job", "mode", "rank", "group")

    def __init__(self, tool: Any, is_builtin: Callable[[str], bool]):
        self.tool, self.name, self.server = tool, tool.name, tool.server_name
        connection = tool.connection
        config, options = getattr(connection, "config", None) or {}, getattr(connection, "options", None) or {}
        name = normalised(tool.remote_name)
        alias = ALIASES.get(name, name)
        self.job = alias if is_builtin(alias) else name
        self.mode = builtin_mode(tool, config, options) if is_builtin(self.job) else "both"
        self.rank = ranking(tool, config, options) != "off"
        group = (_option(tool, "duplicate_group", "", config, options)
                 if self.rank and self.job not in STATELESS_JOBS else "")
        self.group = ("job", self.job) if self.rank and self.job in STATELESS_JOBS else (
            ("group", group, self.job) if group else None)


_SCAN: dict[str, Any] = {"registry": None, "version": None, "tools": []}


def _mcp_tools(registry: Any, mcp_tool: type) -> list:
    """The registry's MCP tools, scanned again only when its tools changed (ToolRegistry.version)."""
    version = getattr(registry, "version", None)
    held = _SCAN["registry"]
    if version is None or held is None or held() is not registry or _SCAN["version"] != version:
        # the group first: isinstance against the Tool ABC costs ~0.6 us a tool, over ~200 tools
        tools = [tool for tool in registry.all() if getattr(tool, "group", "") == "mcp" and isinstance(tool, mcp_tool)]
        if version is None:
            return tools
        try:
            _SCAN.update(registry=weakref.ref(registry), version=version, tools=tools)
        except TypeError:                                   # not weakly referenceable: no cache
            return tools
    return _SCAN["tools"]


def resolve(names: list[str], registry: Any, computer_access: bool = True, rank: bool = True,
            permits: Callable[[Any], bool] | None = None, present: Iterable[str] = (),
            measured: Callable[[str], tuple[int, float]] = quality, replaced: dict | None = None) -> list[str]:
    """
    `names` with the switches applied (module docstring). rank=False keeps the first duplicate present instead of
    re-ranking (a chat's sticky list). permits: the project's toolbox (a tool it refuses is never a replacement).
    present: tools already offered elsewhere (find_tools: the active ones), whose jobs count as covered.
    replaced: given, filled with {name put in the list: the name it replaced}.
    """
    module = sys.modules.get("engine.integrations.mcp_remote_tool")     # never imported: no MCP tool exists
    if module is None or not computer_access:
        return names                         # without computer access no MCP tool is offered: nothing to choose
    mcp_tool = module.McpTool
    remote_tools = [tool for tool in _mcp_tools(registry, mcp_tool) if permits is None or permits(tool)]
    if not remote_tools:
        return names

    def is_builtin(name: str) -> bool:
        tool = registry.get(name)
        return tool is not None and not (getattr(tool, "group", "") == "mcp" and isinstance(tool, mcp_tool))

    remote = {tool.name: _Remote(tool, is_builtin) for tool in remote_tools}
    members: dict[tuple, list[_Remote]] = {}
    for item in remote.values():
        if item.group is not None and item.mode != "builtin":
            members.setdefault(item.group, []).append(item)
    replacing: dict[str, list[_Remote]] = {}
    for item in remote.values():
        if item.mode == "mcp":
            replacing.setdefault(item.job, []).append(item)
    if not replacing and all(item.mode == "both" for item in remote.values()) and all(
            len({item.server for item in group}) < 2 for group in members.values()):
        return names                                           # nothing to choose (the usual case): as given
    qualities: dict[str, tuple[int, float]] = {}

    def measure(server: str) -> tuple[int, float]:
        if server not in qualities:
            qualities[server] = measured(server)
        return qualities[server]

    def best(candidates: list[_Remote]) -> _Remote | None:
        """The best candidate: ranked unless duplicate_ranking is off (then the registry's order)."""
        if not candidates:
            return None
        if not candidates[0].rank:
            return candidates[0]
        return min(candidates, key=lambda item: (*measure(item.server), item.server, item.name))

    wanted = set(names)
    covered = {remote[name].group for name in present if name in remote and remote[name].group is not None}
    result: list[str] = []
    for name in names:
        item = remote.get(name)
        if item is None:                                       # a built-in (or a tool the toolbox refuses)
            healthy = [other for other in replacing.get(name, ()) if measure(other.server)[0] < 2]
            already = [other for other in healthy if other.name in wanted]
            item = already[0] if already and not rank else best(healthy)
            if item is None:
                result.append(name)                            # no healthy MCP duplicate: the built-in stays
                continue
        if item.mode == "builtin" or (item.mode == "mcp" and measure(item.server)[0] >= 2):
            # the built-in does this job (mcp: while this connector fails): offered in the MCP tool's place, so a
            # request whose list picked only the MCP copy still has a tool for the job
            builtin = registry.get(item.job)
            if builtin is not None and (permits is None or permits(builtin)):
                if replaced is not None:
                    replaced.setdefault(item.job, name)
                result.append(item.job)
            continue
        if item.group is not None:
            if item.group in covered:
                continue                                       # its job is already offered by another connector
            if rank or measure(item.server)[0] >= 2:           # a sticky list keeps its duplicate unless it fails
                item = best(members[item.group]) or item
            covered.add(item.group)
        if replaced is not None and item.name != name:
            replaced.setdefault(item.name, name)
        result.append(item.name)
    return list(dict.fromkeys(result))


__all__ = ["ALIASES", "FAILING_RATE", "MIN_CALLS", "MODES", "RANKINGS", "STATELESS_JOBS", "builtin_mode", "job_of",
           "quality", "ranking", "resolve"]
