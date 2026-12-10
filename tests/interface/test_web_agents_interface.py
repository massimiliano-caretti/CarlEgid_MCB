"""
Agents-W in the top bar (interface/js/components/web_agents.js, wired by web_activity.js; the owner, 2026-11-26):
the MCP-W switch keeps switching (PUT /api/system/mcp-web) and colours the pill (grey enabled, green in use, red
off); its count of web agents (GET /api/system/mcp-web) opens on click the list of them with name, how each is
reached, when it was last used, its state and what it is doing now; an engine without the route: no count, the
switch as before. Node with the small fake DOM of the r11 review.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

TOUCHED_JS = ["components/web_agents.js", "components/web_activity.js", "components/modes_menu.js",
              "components/agents_badge.js"]

AGENTS = """[
  { id: "search", name: "Parallel Search", role: "search", reach: "search.parallel.ai · streamable-http",
    state: "in_use", doing: ["web_search_preview"], last_at: 990 },
  { id: "registry", name: "MCP registry", role: "registry", reach: "registry.modelcontextprotocol.io · https",
    state: "idle", doing: [], last_at: null },
  { id: "connector:weather", name: "weather", role: "connector", reach: "weather.example.com · sse",
    state: "off", doing: [], last_at: 400 },
]"""


@needs_node
@pytest.mark.parametrize("name", TOUCHED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_switch_count_and_list_of_the_web_agents():
    out = run_node("""
const { WebActivity } = await import("__JS__/components/web_activity.js");
const bar = mount("topbar");
const web = document.createElement("button"); const mcp = document.createElement("button");
bar.append(web, mcp);
const requests = [];
let enabled = true;
const client = { request: async (path, options = {}) => {
  requests.push([path, options.method || "GET", options.body ?? null]);
  if (path === "/api/system/mcp-web" && options.method === "PUT") {
    enabled = options.body.enabled;
    return { active: false, recent: false, what: [], mcp: {}, mcp_enabled: enabled };
  }
  if (path === "/api/system/mcp-web") return { enabled, now: 1000, agents: __AGENTS__ };
  throw new Error("unexpected " + path);
} };
const activity = new WebActivity(client, web, mcp);
const pill = activity.agents.root;
const snap = (label) => ({ label, cls: pill.className.split(" "), name: mcp.textContent, inside: mcp.parentNode === pill,
  home: pill.parentNode === bar, count: activity.agents.label.textContent, countShown: !activity.agents.count.hidden,
  aria: activity.agents.count.getAttribute("aria-expanded"), countName: activity.agents.count.getAttribute("aria-label"),
  listHidden: activity.agents.list.hidden,
  rows: walk(activity.agents.list).filter((n) => n.tagName === "LI").map((li) => li.children.length ? li.children.map((c) => c.textContent) : [li.textContent]) });
activity.render({ active: true, recent: true, what: ["Parallel Search: web_search_preview"],
  mcp: { active: true, recent: true, what: ["Parallel Search: web_search_preview"] }, mcp_enabled: true });
await activity.agents.loading;
const out = [snap("in use")];
activity.agents.count.click(); await tick(); await tick();
out.push(snap("open"));
activity.agents.count.click();
out.push(snap("closed"));
mcp.click(); await tick(); await tick();
out.push(snap("switched off"));
console.log(JSON.stringify({ out, requests, title: mcp.title }));
""".replace("__AGENTS__", AGENTS))
    by = {s["label"]: s for s in out["out"]}
    first = by["in use"]
    assert first["name"] == "Agents-W" and first["inside"] and first["home"]          # the switch inside the pill
    assert {"agents-badge", "web-agents", "enabled", "lit"} <= set(first["cls"]) and "blocked" not in first["cls"]
    # the number counts the web agents IN USE (1 of the 3), not the configured ones (owner, 2026-12-10)
    assert first["count"] == "1" and first["countShown"] and first["aria"] == "false" and first["listHidden"]
    assert first["countName"].startswith("3 web agents:")
    opened = by["open"]
    assert opened["aria"] == "true" and not opened["listHidden"]
    assert opened["rows"] == [
        ["Web agents: the MCP servers of the Internet"],
        ["Parallel Search · web search", "search.parallel.ai · streamable-http", "used 10 s ago", "in use now",
         "Now: web_search_preview"],
        ["MCP registry · finds MCP servers", "registry.modelcontextprotocol.io · https", "never used", "idle"],
        ["weather · connector", "weather.example.com · sse", "used 10 min 00 s ago", "off"],
    ]
    assert by["closed"]["listHidden"] and by["closed"]["aria"] == "false"
    off = by["switched off"]
    assert "blocked" in off["cls"] and "enabled" not in off["cls"] and "lit" not in off["cls"]
    assert ["/api/system/mcp-web", "PUT", {"enabled": False}] in out["requests"]
    assert out["title"].startswith("Agents-W off")


@needs_node
def test_no_number_while_no_web_agent_works():
    """Configured but idle web agents: no number, only the caret that opens their list."""
    out = run_node("""
const { WebAgents } = await import("__JS__/components/web_agents.js");
const bar = mount("topbar");
const mcp = document.createElement("button"); bar.append(mcp);
const idle = [{ id: "search", name: "Parallel Search", role: "search", state: "idle", doing: [], last_at: null },
  { id: "registry", name: "MCP registry", role: "registry", state: "idle", doing: [], last_at: null }];
const agents = new WebAgents({ request: async () => ({ enabled: true, now: 1000, agents: idle }) }, mcp);
agents.paint({ enabled: true, lit: false }); await agents.loading;
const before = { text: agents.label.textContent, labelHidden: agents.label.hidden, countShown: !agents.count.hidden,
  settled: agents.count.className.includes("settled"), caret: agents.count.textContent };
agents.count.click(); await tick(); await tick();
console.log(JSON.stringify({ before, rows: walk(agents.list).filter((n) => n.tagName === "LI").length }));
""")
    assert out["before"]["text"] == "" and out["before"]["labelHidden"] and out["before"]["settled"]
    assert out["before"]["countShown"] and out["before"]["caret"] == "▾"       # the list stays reachable
    assert out["rows"] == 3                                                       # head + the 2 idle agents


@needs_node
def test_an_engine_without_the_route_keeps_the_switch_and_no_count():
    out = run_node("""
const { WebActivity } = await import("__JS__/components/web_activity.js");
const bar = mount("topbar");
const web = document.createElement("button"); const mcp = document.createElement("button");
bar.append(web, mcp);
const client = { request: async (path, options = {}) => {
  if (options.method === "PUT") return { mcp: {}, mcp_enabled: options.body.enabled };
  throw new Error("404");
} };
const activity = new WebActivity(client, web, mcp);
activity.render({ active: false, recent: false, what: [], mcp: {}, mcp_enabled: true });
await activity.agents.loading;
activity.agents.count.click();
const before = { countShown: !activity.agents.count.hidden, listHidden: activity.agents.list.hidden,
  cls: activity.agents.root.className.split(" ") };
mcp.click(); await tick(); await tick();
console.log(JSON.stringify({ before, after: activity.agents.root.className.split(" ") }));
""")
    assert not out["before"]["countShown"] and out["before"]["listHidden"]
    assert "enabled" in out["before"]["cls"] and "idle" in out["before"]["cls"]
    assert "blocked" in out["after"]


def test_agents_l_and_agents_w_are_translated_everywhere():
    import json

    for code in ("it", "de", "es", "fr", "pt", "nl", "ru", "ja", "ko", "zh"):
        catalog = json.loads((JS.parent / "i18n" / f"{code}.json").read_text(encoding="utf-8"))
        assert catalog["Agents-L"].endswith("-L") and catalog["Agents-W"].endswith("-W"), code
    italian = json.loads((JS.parent / "i18n" / "it.json").read_text(encoding="utf-8"))
    assert (italian["Agents-L"], italian["Agents-W"]) == ("Agenti-L", "Agenti-W")
