"""
AGM-1: the agents map (interface/js/components/agents_map.js, agents_map_view.js, agents_map_detail.js) in node with
the fake DOM and engine client of test_artifacts_interface.py: nothing of it at start-up (a dynamic import from the
Agenti pill's count), its stylesheet and catalog on the first opening; the root card and the tree with nested agents,
status dots and time · tokens; the stream's updates, a dismissed agent leaving, the ticking clock; an agent's card
(facts, result, prompt, tool calls), its transcript with IN / OUT boxes and "Show all", live steps; a message (inbox,
or the chat's next message), stop, dismiss; the stream follows the open card and ends with the map or a hidden tab.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js"
LANGUAGES = ("it", "fr", "es", "de", "pt", "ru", "ja", "zh")
SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const follows = [];
const follow = (client, chat, agent, onEvent, signal) => new Promise((resolve) => {
  const entry = { chat, agent, onEvent, signal, ended: false };
  follows.push(entry);
  signal.addEventListener("abort", () => { entry.ended = true; resolve(); });
});
const { appState } = await import("__JS__/state/app_state.js");
const text = (root) => walk(root).map((n) => n._text).join(" ");
const NOW = 1764000000;
const AGENTS = [
  { id: "a1", parent: "", name: "coder", kind: "specialist", title: "Fix the date parser", task: "Fix the date parser",
    state: "running", started_at: NOW - 125, model: "qwen-test", tokens: 251700, tools: 2, background: false },
  { id: "a2", parent: "a1", name: "explorer", kind: "explorer", title: "Who calls parse_date?", state: "finished",
    started_at: NOW - 60, ended_at: NOW - 30, model: "qwen-small", tokens: 1200, tools: 1, result: "In dates.py" },
  { id: "a3", parent: "", name: "reviewer", kind: "reviewer", title: "Review the change", state: "failed",
    started_at: NOW - 20, ended_at: NOW - 10, tokens: 0, tools: 0, error: "RuntimeError: no model" },
];
const DETAIL = { ...AGENTS[0], prompt: "Fix the date parser\nin engine/text/dates.py", result: "", message: "inbox",
  message_note: "", steps_dropped: 0, steps: [
    { n: 1, kind: "thinking", at: NOW - 120, thinking: "Where is it parsed?", text: "I look for the parser." },
    { n: 2, kind: "tool", at: NOW - 119, call_id: "k1", name: "read_file", description: "engine/text/dates.py",
      input: '{"path": "engine/text/dates.py"}', output: "x".repeat(4000), output_chars: 9000, ok: true, seconds: 0.4 },
  ] };
function mapClient(extra = {}) {
  return fakeClient({ "/api/chat/c1/agents/a1/message": { via: "inbox" }, "/api/chat/c1/agents/a2/message": { via: "chat", text: "more please" },
    "/api/chat/c1/agents/a1/stop": { stopped: ["a1", "a2"] }, "/api/chat/c1/agents/stop": { stopped: ["a1"] },
    "/api/chat/c1/agents/a1": { agent: DETAIL }, "/api/chat/c1/agents/a2": (path, options) => (options.method === "DELETE"
      ? { dismissed: 1 } : { agent: { ...AGENTS[1], prompt: "Who calls parse_date?", steps: [], message: "continue", message_note: "" } }),
    "/api/chat/c1/agents": (path, options) => (options.method === "DELETE" ? { dismissed: 2 }
      : { root: { id: "c1", title: "Parser work", model: "qwen-test" }, agents: AGENTS, now: NOW }), ...extra });
}
"""


def run(script: str) -> dict:
    return run_node(SETUP + script)


def test_nothing_of_the_map_loads_at_start_up_and_its_catalog_is_complete():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [path for path in graph if "agents_map" in path]
    badge = (JS / "components" / "agents_badge.js").read_text(encoding="utf-8")
    assert 'import("./agents_map.js")' in badge and not re.search(r"^\s*import\b[^;]*agents_map", badge, re.MULTILINE)
    assert "agents_map" not in (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "@media (max-width: 640px)" in (ROOT / "interface" / "css" / "agents_map.css").read_text(encoding="utf-8")
    from scripts.i18n.extract_i18n import PAGE_CATALOGS, collect_keys, page_of
    assert "agents_map" in PAGE_CATALOGS
    own = {key for key, files in collect_keys().items() if page_of(set(files)) == "agents_map"}
    assert len(own) > 30
    for code in LANGUAGES:
        catalog = json.loads((ROOT / "interface" / "i18n" / "pages" / "agents_map" / f"{code}.json").read_text(encoding="utf-8"))
        assert own <= set(catalog) and all(catalog[key].strip() for key in own), code


@needs_node
def test_the_pill_count_opens_the_map_and_the_caret_the_list():
    out = run("""
const { AgentsBadge } = await import("__JS__/components/agents_badge.js");
const root = new FakeNode("div");
const opened = [];
const sent = [];
const controller = { lastContextUsage: { used: 550600, window: 1000000 }, send: (message) => sent.push(message) };
const client = fakeClient({ "/api/chat/c9/agents": { agents: [{ id: "x" }, { id: "y" }], now: NOW } });
const badge = new AgentsBadge(root, { client, controller, openMap: async (options) => { opened.push(options); } });
appState.set({ currentConversationId: "c9" });
await tick(); await tick();
const kept = { text: badge.label.textContent, count: !badge.mapButton.hidden, caret: !badge.toggle.hidden,
  settled: badge.mapButton.className.includes("settled"), name: badge.mapButton.getAttribute("aria-label") };
badge.update({ type: "agents", agents: [AGENTS[0]], count: 1, now: NOW, kept: 3 });
const running = { text: badge.label.textContent, caret: !badge.toggle.hidden, settled: badge.mapButton.className.includes("settled") };
await badge.mapButton.click();
opened[0].send("hello"); opened[0].onCount(5);
const context = opened[0].context();
badge.toggle.click();
const listOpen = !badge.list.hidden;
badge.clear();
const afterTurn = { text: badge.label.textContent, count: !badge.mapButton.hidden, caret: !badge.toggle.hidden };
appState.set({ currentConversationId: "" });
console.log(JSON.stringify({ kept, running, chat: opened[0].chat, sent, context, listOpen, afterTurn,
  empty: badge.mapButton.hidden, calls: client.calls.map((c) => c.path) }));
""")
    assert out["kept"] == {"text": "2", "count": True, "caret": False, "settled": True,
                           "name": "2 agents: Open the agents map"}
    assert out["running"] == {"text": "1", "caret": True, "settled": False}
    assert out["chat"] == "c9" and out["sent"] == [{"text": "hello"}] and out["context"]["used"] == 550600
    assert out["listOpen"] and out["afterTurn"] == {"text": "5", "count": True, "caret": False}
    assert out["empty"] and out["calls"] == ["/api/system/agents-block", "/api/chat/c9/agents"]   # one per chat, no polling


@needs_node
def test_the_map_draws_the_tree_and_follows_the_stream():
    out = run("""
let clock = NOW * 1000;
const map = await import("__JS__/components/agents_map.js");
const client = mapClient();
const shown = await map.openAgentsMap(client, { chat: "c1", follow, now: () => clock,
  context: () => ({ used: 550600, window: 1000000 }), onCount: () => {} });
const dialog = layer.children.at(-1);
const styles = walk(document.head).filter((n) => n.tagName === "link").map((n) => n.attrs.href);
const cards = () => walk(dialog).filter((n) => n.className.includes("agm-agent")).map((n) => ({
  id: n.attrs["data-agent-id"], cls: n.className, text: text(n) }));
const nested = walk(dialog).filter((n) => n.className.includes("agm-branch") && byClass(n, "agm-children").length).length;
const first = { title: text(byClass(dialog, "dialog-header")[0]), summary: byClass(dialog, "agm-summary")[0].textContent,
  root: text(byClass(dialog, "agm-root")[0]), cards: cards(), nested, follows: follows.map((f) => [f.chat, f.agent]) };
clock += 5000; shown.tick();
const ticked = cards()[0].text;
follows[0].onEvent({ type: "agent_update", agents: [{ id: "a1", tokens: 300000, state: "running" },
  { id: "a4", parent: "a2", name: "explorer", kind: "explorer", title: "Deep look", state: "queued", started_at: NOW, tokens: 0 }], now: NOW + 5 });
follows[0].onEvent({ type: "agent_gone", id: "a3" });
const live = cards();
shown.close();                                          // its clock stops with it
console.log(JSON.stringify({ styles, first, ticked, live, timer: shown.timer }));
""")
    first = out["first"]
    assert out["styles"] == ["css/agents_map.css"]
    assert first["title"].split()[:2] == ["Agents", "map"] and first["summary"] == "3 agents · choose one to see what it did"
    assert "Parser work" in first["root"] and "qwen-test" in first["root"] and "551k tokens in context" in first["root"]
    assert [c["id"] for c in first["cards"]] == ["a1", "a2", "a3"] and first["nested"] == 1
    states = {c["id"]: c["cls"].split()[-1] for c in first["cards"]}
    assert states == {"a1": "running", "a2": "finished", "a3": "failed"}
    assert "Fix the date parser" in first["cards"][0]["text"] and "2 min 05 s · 252k tokens used" in first["cards"][0]["text"]
    assert "30 s · 1.2k tokens used" in first["cards"][1]["text"]                    # a finished one stops its clock
    assert first["follows"] == [["c1", ""]]
    assert "2 min 10 s" in out["ticked"]
    live = {c["id"]: c for c in out["live"]}
    assert set(live) == {"a1", "a2", "a4"} and "300k tokens used" in live["a1"]["text"] and "queued" in live["a4"]["cls"]
    assert out["timer"] is None


@needs_node
def test_card_transcript_message_stop_and_dismiss():
    out = run("""
const map = await import("__JS__/components/agents_map.js");
const client = mapClient();
const sent = [];
const shown = await map.openAgentsMap(client, { chat: "c1", follow, now: () => NOW * 1000, send: (t) => sent.push(t) });
const dialog = layer.children.at(-1);
await walk(dialog).find((n) => n.attrs["data-agent-id"] === "a1").click();
await tick();
const card = byClass(dialog, "agm-detail")[0];
const facts = byClass(card, "agm-fact-line").map((n) => n.textContent);
const folds = walk(card).filter((n) => n.tagName === "summary").map((n) => n.textContent);
const following = follows.map((f) => [f.agent, f.ended]);
const box = walk(card).find((n) => n.tagName === "textarea");
box.value = "look in tests too";
await buttonsNamed(card, "Send")[0].click(); await tick();
const notice = text(byClass(dialog, "agm-message-row")[0]);
await buttonsNamed(byClass(dialog, "agm-detail")[0], "Stop")[0].click(); await tick();
await buttonsNamed(byClass(dialog, "agm-detail")[0], "Open transcript")[0].click();
const timeline = () => byClass(dialog, "agm-step").map((n) => n.className.replace("agm-step ", ""));
const steps = timeline();
const before = text(byClass(dialog, "agm-transcript")[0]);
await buttonsNamed(dialog, "Show all")[0].click();
const expanded = text(byClass(dialog, "agm-transcript")[0]).length > before.length;
follows.at(-1).onEvent({ type: "agent_step", id: "a1", step: { n: 3, kind: "tool", at: NOW, name: "run_tests",
  description: "tests/unit", input: "{}", output: null, output_chars: 0, ok: null } });
const withLive = timeline();
await walk(dialog).find((n) => n.className === "agm-back").click();
await walk(dialog).find((n) => n.className === "agm-back").click();
const backOnMap = byClass(dialog, "agm-tree").length === 1 && follows.at(-1).agent === "";
await walk(dialog).find((n) => n.attrs["data-agent-id"] === "a2").click(); await tick();
const finished = byClass(dialog, "agm-detail")[0];
const finishedButtons = walk(finished).filter((n) => n.tagName === "button").map((n) => n.textContent);
walk(finished).find((n) => n.tagName === "textarea").value = "more please";
await buttonsNamed(finished, "Send")[0].click(); await tick();
await buttonsNamed(byClass(dialog, "agm-detail")[0], "Dismiss")[0].click(); await tick();
const afterDismiss = walk(dialog).filter((n) => n.className.includes("agm-agent")).map((n) => n.attrs["data-agent-id"]);
shown.close();
console.log(JSON.stringify({ facts, folds, following, notice, steps, expanded, withLive, backOnMap, finishedButtons,
  sent, afterDismiss, ended: follows.every((f) => f.ended), calls: client.calls.map((c) => [c.method, c.path, c.body]) }));
""")
    assert out["facts"][0] == "running · specialist · qwen-test · in the chat"
    assert out["facts"][1] == "Started by Parser work" and out["facts"][2].endswith("· 2 tool calls")
    assert out["folds"][:2] == ["Prompt", "Tool calls (2)"] and out["folds"][2].startswith("read_file — engine/text/dates.py")
    assert out["following"] == [["", True], ["a1", False]]                    # the open card's agent is followed
    assert "Delivered: it reads it at its next step." in out["notice"]
    assert out["steps"] == ["prompt", "thinking", "tool", "live"] and out["expanded"]
    assert out["withLive"] == ["prompt", "thinking", "tool", "tool", "live"]
    assert out["backOnMap"]
    assert "Dismiss" in out["finishedButtons"] and "Stop" not in out["finishedButtons"]
    assert out["sent"] == ["more please"] and out["afterDismiss"] == ["a1", "a3"] and out["ended"]
    calls = out["calls"]
    assert ["POST", "/api/chat/c1/agents/a1/message", {"text": "look in tests too"}] in calls
    assert ["POST", "/api/chat/c1/agents/a1/stop", None] in calls and ["DELETE", "/api/chat/c1/agents/a2", None] in calls


@needs_node
def test_a_hidden_tab_closes_the_stream_and_the_view_helpers():
    out = run("""
const view = await import("__JS__/components/agents_map_view.js");
const map = await import("__JS__/components/agents_map.js");
const shown = await map.openAgentsMap(mapClient(), { chat: "c1", follow, now: () => NOW * 1000 });
document.hidden = true; docListeners.visibilitychange.forEach((h) => h({ type: "visibilitychange" }));
const hidden = follows[0].ended;
document.hidden = false; docListeners.visibilitychange.forEach((h) => h({ type: "visibilitychange" }));
const reopened = follows.length === 2 && !follows[1].ended;
shown.close();
const tree = view.treeOf([{ id: "b", parent: "a", started_at: 2 }, { id: "a", started_at: 1 }, { id: "c", parent: "gone", started_at: 3 }]);
console.log(JSON.stringify({ hidden, reopened, roots: tree.roots.map((a) => a.id), kids: tree.children.get("a").map((a) => a.id),
  out: view.outputOf({ output: "y".repeat(700), output_chars: 900 }, false), full: view.outputOf({ output: "z", output_chars: 1 }, true),
  stopping: view.statusOf({ state: "running", stopping: true }), waiting: view.stateText({ state: "waiting" }),
  merged: view.mergeStep([{ n: 1, ok: null }], { n: 1, ok: true }) }));
""")
    assert out["hidden"] and out["reopened"]
    assert out["roots"] == ["a", "c"] and out["kids"] == ["b"]                # an orphan hangs from the root
    assert len(out["out"]["text"]) == 601 and out["out"]["cut"] and out["out"]["more"] == 200
    assert out["full"] == {"text": "z", "cut": False, "more": 0}
    assert out["stopping"] == "stopping" and out["waiting"] == "waiting for your answer"
    assert out["merged"] == [{"n": 1, "ok": True}]
