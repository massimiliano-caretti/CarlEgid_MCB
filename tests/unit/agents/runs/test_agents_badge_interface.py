"""
The Agenti pill next to the model selector of the web chat (interface/js/components/agents_badge.js), fed by the
"agents" events of the engine (engine/agents/runs/agent_runs.py). Node with the small fake DOM of the r11 review:

  - always shown: grey (allowed, idle), green while agents run, red when blocked (the pill body toggles the block
    through PUT /api/system/agents-block, aria-pressed); the state the engine keeps is loaded at start
  - the count (singular and plural in its accessible name) shows only while agents run; the caret is always shown
    (the owner, 2026-12-10) and opens / closes the list (aria-expanded), also while blocked: the agents running, or
    with none at work the agents ready to use and a button to the Library; elapsed times against the engine clock
  - the chat controller routes the event to the pill and empties it at the end of the turn
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

TOUCHED_JS = ["components/agents_badge.js", "chat_controller.js", "main.js"]


@needs_node
@pytest.mark.parametrize("name", TOUCHED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_count_expand_collapse_elapsed_and_removal():
    out = run_node("""
const { AgentsBadge, agentsCountText } = await import("__JS__/components/agents_badge.js");
const root = mount("agents-badge");
let clock = 1000000;                                   // browser ms: 30 s ahead of the engine clock
const badge = new AgentsBadge(root, { now: () => clock });
const snap = (label) => ({
  label, hidden: root.hidden, text: badge.label.textContent, expanded: badge.expanded, listHidden: badge.list.hidden,
  aria: badge.toggle.getAttribute("aria-expanded"), countShown: !badge.mapButton.hidden, caret: !badge.toggle.hidden,
  ticking: Boolean(badge.timer),
  countName: badge.toggle.getAttribute("aria-label"), cls: root.className, pill: badge.switch.textContent,
  rows: walk(badge.list).filter((n) => n.tagName === "LI" && n.className.includes("agents-badge-item"))
    .map((li) => li.children.map((c) => c.textContent)),
  buttons: walk(badge.list).filter((n) => n.tagName === "BUTTON").map((b) => b.textContent),
});
const out = [snap("initial")];
const engineNow = clock / 1000 - 30;
const coder = { id: "a1", name: "coder #2", kind: "arena", task: "Fix the parser", started_at: engineNow - 12, state: "running" };
const explorer = { id: "a2", name: "explorer", kind: "explorer", task: "Where is greet defined?", started_at: engineNow - 3, state: "queued" };
badge.update({ type: "agents", agents: [], count: 0, now: engineNow });
out.push(snap("empty"));
badge.update({ type: "agents", agents: [coder], count: 1, now: engineNow });
out.push(snap("one"));
badge.update({ type: "agents", agents: [coder, explorer], count: 2, now: engineNow });
out.push(snap("two"));
badge.toggle.click();
out.push(snap("expanded"));
clock += 65000;
badge.tick();
out.push(snap("later"));
badge.update({ type: "agents", agents: [explorer], count: 1, now: engineNow + 65 });
out.push(snap("one left"));
badge.toggle.click();
out.push(snap("collapsed"));
badge.toggle.click();
badge.update({ type: "agents", agents: [], count: 0, now: engineNow + 70 });
out.push(snap("none"));
badge.update({ type: "agents", agents: [coder], count: 1, now: engineNow + 71 });
const { ChatController } = await import("__JS__/chat_controller.js");
const fake = { agentsBadge: badge };
ChatController.prototype.handleEvent.call(fake, { type: "agents", agents: [coder, explorer], count: 2, now: engineNow + 72 });
out.push(snap("controller"));
const calls = [];
Object.assign(fake, { turnId: 7, turnPatch: null, detaching: true, pendingInterjections: [], liveTurn: null,
  permissions: { dismissAll: () => calls.push("dismiss") }, setStatus: () => {}, setBusy: (b) => calls.push(`busy ${b}`),
  sidebar: { reload: () => calls.push("reload") } });
await ChatController.prototype.finishTurn.call(fake, 7);
out.push(snap("turn end"));
console.log(JSON.stringify({ out, calls, one: agentsCountText(1), three: agentsCountText(3) }));
""")
    by = {s["label"]: s for s in out["out"]}
    for label in ("initial", "empty"):                     # always shown, grey: no count, nothing ticking
        snap = by[label]
        assert not snap["hidden"] and not snap["countShown"] and not snap["ticking"] and snap["pill"] == "Agents-L"
        assert snap["caret"]                                                # the caret ▾ is always there
        assert "idle" in snap["cls"] and "enabled" in snap["cls"] and "lit" not in snap["cls"]
        assert "blocked" not in snap["cls"].split()
    one = by["one"]
    assert one["countShown"] and one["text"] == "1" and one["countName"].startswith("1 agent:") and one["ticking"]
    assert "lit" in one["cls"] and "idle" not in one["cls"]                  # green while agents run
    assert by["two"]["text"] == "2" and by["two"]["countName"].startswith("2 agents:")
    assert by["two"]["listHidden"] and by["two"]["aria"] == "false"           # collapsed until the count is clicked
    expanded = by["expanded"]
    assert expanded["expanded"] and not expanded["listHidden"] and expanded["aria"] == "true"
    assert expanded["rows"] == [["coder #2 · Arena attempt", "Fix the parser", "12 s", "running"],
                                ["explorer", "Where is greet defined?", "3 s", "queued"]]
    assert expanded["buttons"] == ["Agents board"]                            # the list ends with the agents board
    assert [row[2] for row in by["later"]["rows"]] == ["1 min 17 s", "1 min 08 s"]
    assert by["one left"]["text"] == "1" and by["one left"]["expanded"]
    assert by["one left"]["rows"] == [["explorer", "Where is greet defined?", "1 min 08 s", "queued"]]
    assert not by["collapsed"]["expanded"] and by["collapsed"]["listHidden"]
    none = by["none"]
    assert not none["hidden"] and not none["countShown"] and not none["ticking"] and none["rows"] == []
    assert not none["expanded"] and "lit" not in none["cls"]
    assert by["controller"]["text"] == "2" and by["controller"]["countShown"]
    end = by["turn end"]
    assert not end["hidden"] and not end["countShown"] and not end["ticking"] and end["rows"] == [] and end["caret"]
    assert out["calls"][:1] == ["dismiss"]
    assert out["one"] == "1 agent" and out["three"] == "3 agents"


@needs_node
def test_the_pill_body_blocks_and_unblocks_through_the_engine():
    out = run_node("""
const { AgentsBadge } = await import("__JS__/components/agents_badge.js");
const root = mount("agents-badge");
const requests = [];
let saved = true;                                       // the engine remembers a block from before the restart
const client = { request: async (path, options = {}) => {
  requests.push([path, options.method || "GET", options.body ?? null]);
  if (options.method === "PUT") saved = options.body.blocked;
  return { blocked: saved };
} };
const badge = new AgentsBadge(root, { client });
await badge.ready;
const snap = (label) => ({ label, cls: root.className.split(" "), pressed: badge.switch.getAttribute("aria-pressed"),
  title: badge.switch.title, countShown: !badge.mapButton.hidden, listHidden: badge.list.hidden });
const out = [snap("loaded")];
badge.switch.click(); await tick();
out.push(snap("unblocked"));
badge.switch.click(); await tick();
out.push(snap("blocked"));
badge.update({ type: "agents", agents: [{ id: "a1", name: "coder", kind: "specialist", task: "x", started_at: 0, state: "running" }], now: 0 });
out.push(snap("blocked running"));
badge.toggle.click();
out.push(snap("list open"));
const failing = new AgentsBadge(mount("other"), { client: { request: async () => { throw new Error("404"); } } });
await failing.ready;
failing.switch.click(); await tick();
out.push({ label: "old engine", cls: failing.root.className.split(" "), pressed: failing.switch.getAttribute("aria-pressed") });
console.log(JSON.stringify({ out, requests }));
""")
    by = {s["label"]: s for s in out["out"]}
    assert "blocked" in by["loaded"]["cls"] and by["loaded"]["pressed"] == "true"    # red: the saved state
    assert "unblock" in by["loaded"]["title"]
    assert "blocked" not in by["unblocked"]["cls"] and "enabled" in by["unblocked"]["cls"]
    assert by["unblocked"]["pressed"] == "false" and "click to block" in by["unblocked"]["title"]
    assert "blocked" in by["blocked"]["cls"] and by["blocked"]["pressed"] == "true"
    running = by["blocked running"]                       # agents started before the block: red stays, the count shows
    assert "blocked" in running["cls"] and "lit" not in running["cls"] and running["countShown"]
    assert not by["list open"]["listHidden"]              # the list still opens while blocked
    assert out["requests"] == [["/api/system/agents-block", "GET", None],
                               ["/api/system/agents-block", "PUT", {"blocked": False}],
                               ["/api/system/agents-block", "PUT", {"blocked": True}]]
    assert "blocked" not in by["old engine"]["cls"] and by["old engine"]["pressed"] == "false"


@needs_node
def test_with_no_agent_at_work_the_caret_lists_the_agents_ready_to_use():
    out = run_node("""
const { AgentsBadge } = await import("__JS__/components/agents_badge.js");
const { appState } = await import("__JS__/state/app_state.js");
const events = [];
document.dispatchEvent = (event) => { events.push([event.type, event.detail]); return true; };
appState.set({ builtInAgents: ["coder", "email", "newcomer"], agents: [{ name: "reviewer-x", description: "Reviews my code" }],
  domainAgents: [] });
const badge = new AgentsBadge(mount("agents-badge"));
const rows = () => walk(badge.list).filter((n) => n.tagName === "LI").map((li) => li.textContent);
const out = { closed: { hidden: badge.list.hidden, title: badge.toggle.title } };
badge.toggle.click();
out.open = { hidden: badge.list.hidden, aria: badge.toggle.getAttribute("aria-expanded"), title: badge.toggle.title, rows: rows() };
badge.setBlocked(true);
out.blockedHead = rows()[0];
badge.update({ type: "agents", agents: [{ id: "a1", name: "coder", kind: "specialist", task: "Fix", started_at: 0, state: "running" }], now: 0 });
out.running = rows();
badge.update({ type: "agents", agents: [], now: 0 });
out.afterTurn = { hidden: badge.list.hidden };
badge.setBlocked(false);
badge.toggle.click();
walk(badge.list).find((n) => n.tagName === "BUTTON").click();
out.library = { hidden: badge.list.hidden, events };
console.log(JSON.stringify(out));
""")
    assert out["closed"]["hidden"] and out["closed"]["title"] == "Show the available agents"
    opened = out["open"]
    assert not opened["hidden"] and opened["aria"] == "true" and opened["title"] == "Hide the available agents"
    assert opened["rows"][0] == "No agent at work now. Ready to use:"
    assert opened["rows"][1:5] == ["coder · built-in agentwrites, runs, tests and fixes code",
                                   "email · built-in agentreads and writes emails",
                                   "newcomer · built-in agent",                      # an unknown name: shown as it is
                                   "reviewer-x · custom agentReviews my code"]
    assert opened["rows"][-2:] == ["Create or manage agents", "Agents board"]
    assert out["blockedHead"] == "Agents blocked: CarlEgid starts none until you unblock them."
    assert out["running"][0].startswith("coder · specialist") and out["running"][-1] == "Agents board"
    assert out["afterTurn"]["hidden"]                                       # the end of the turn closes it
    assert out["library"]["hidden"] and out["library"]["events"] == [["carlegid:open-library", {"tab": "agents"}]]


def test_markup_and_style_next_to_the_model_selector():
    html = (JS.parent / "index.html").read_text(encoding="utf-8")
    selector, badge, composer = (html.index('id="model-selector"'), html.index('id="agents-badge"'),
                                 html.index('id="composer"'))
    assert selector < badge < composer                                       # right after the model selector
    css = (JS.parent / "css" / "composer.css").read_text(encoding="utf-8")
    assert ".agents-badge-dot" in css and "agents-pulse" in css and "prefers-reduced-motion" in css
    for rule in (".agents-badge.blocked", ".agents-badge.enabled.lit", "--carlegid-ring", "--danger"):
        assert rule in css                                                   # the colours of WEB / MCP-W
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert 'new AgentsBadge(document.getElementById("agents-badge"), { client, controller })' in main
