"""
PC-3.5: the agents board (interface/js/components/agents_map_board.js, agents_map_board_view.js) in node with the fake
DOM and engine client of test_artifacts_interface.py: nothing of it at start-up (dynamic imports from the Agents-L
list, "/board" and the #/board address), its stylesheets and the map's catalog on the first opening; one card per
running session (the ones that need the person first, the map's status colours, the step in the chat's words, time,
tokens, the size of the turn's changes, sub-agents, the batch item) and the batches' bars; one request at a time
while it is open and the tab visible; Approve opens the chat's own permission dialog whose answer goes to
POST /api/permissions/{id}; Stop is the chat's own stop; Open opens the chat; a session that ended stays a moment.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js"
SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const { appState } = await import("__JS__/state/app_state.js");
const text = (root) => walk(root).map((n) => n._text).join(" ");
const PERMISSION = { request_id: "p1", tool: "run_shell", summary: "pytest -q tests/unit\nin the project", warning: "",
  folder: "", impact: { hosts: [], ask: [], grants: [] } };
const SESSIONS = [
  { conversation_id: "c1", title: "Parser work", state: "running", model: "qwen-test", agents: 2,
    activity: { phase: "tool:read_file", tool: "read_file", label: "dates.py", step: 4, elapsed_s: 125, output_tokens: 12400,
      context_used: 9800, num_ctx: 16384, tokens_per_s: 14.2 },
    diff: { files: 2, insertions: 5, deletions: 1, counted: true }, permissions: [],
    batch: { id: "b1", title: "Fix issues", n: 3, branch: "carlegid/batch-b1-3-fix", state: "running" } },
  { conversation_id: "c2", title: "Docs", state: "waiting", model: "qwen-test", agents: 0,
    activity: { phase: "waiting_permission", step: 1, elapsed_s: 30, output_tokens: 800 }, diff: null,
    permissions: [PERMISSION], batch: null },
  { conversation_id: "c3", title: "", state: "queued", model: "", agents: 0, activity: {}, diff: null, permissions: [],
    batch: null },
];
const BATCHES = [{ id: "b1", title: "Fix issues", state: "running", total: 10, elapsed_s: 60,
  counts: { done: 4, running: 2, starting: 1, queued: 2, failed: 1 } }];
function boardClient(snapshots) {
  let index = 0;
  const client = fakeClient({ "/api/agent-sessions": () => snapshots[Math.min(index++, snapshots.length - 1)] });
  client.resolvePermission = async (id, decision) => { client.calls.push({ path: `/api/permissions/${id}`, method: "POST",
    body: { decision } }); return { ok: true }; };
  client.stop = async (id) => { client.calls.push({ path: `/api/chat/${id}/stop`, method: "POST", body: null }); return { stopped: true }; };
  return client;
}
"""


def run(script: str) -> dict:
    return run_node(SETUP + script)


def test_nothing_of_the_board_loads_at_start_up_and_its_strings_are_translated():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [path for path in graph if "agents_map_board" in path]
    static = re.compile(r"^\s*import\b[^;]*agents_map_board", re.MULTILINE)
    for name in ("agents_badge.js", "slash_commands.js"):
        source = (JS / "components" / name).read_text(encoding="utf-8")
        assert 'import("./agents_map_board.js")' in source and not static.search(source), name
    assert "agents_map_board" not in (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "@media (max-width: 640px)" in (ROOT / "interface" / "css" / "agents_board.css").read_text(encoding="utf-8")
    from scripts.i18n.extract_i18n import LANGUAGES, collect_keys, page_of
    keys = collect_keys()
    own = {key for key, files in keys.items() if any("agents_map_board" in name for name in files)}
    assert len(own) > 30
    for code in LANGUAGES:
        catalogs = {page: json.loads((ROOT / "interface" / "i18n" / (f"pages/{page}/" if page else "") / f"{code}.json")
                                     .read_text(encoding="utf-8")) for page in ("", "agents_map")}
        for key in own:
            assert catalogs[page_of(set(keys[key]))].get(key, "").strip(), (code, key)


@needs_node
def test_the_board_draws_one_card_per_session_and_the_batches():
    out = run("""
const board = await import("__JS__/components/agents_map_board.js");
const client = boardClient([{ now: 1, sessions: SESSIONS, batches: BATCHES }]);
let clock = 1764000000000;
const shown = await board.openAgentsBoard(client, { now: () => clock, pollMs: 60000 });
const dialog = layer.children.at(-1);
const styles = walk(document.head).filter((n) => n.tagName === "link").map((n) => n.attrs.href);
const cards = byClass(dialog, "agb-card").map((n) => ({ id: n.attrs["data-session"], cls: n.className, text: text(n),
  dot: byClass(n, "agm-dot")[0].className, buttons: walk(n).filter((b) => b.tagName === "button").map((b) => b.textContent) }));
clock += 5000; shown.tick();
const ticked = byClass(dialog, "agb-elapsed").map((n) => n.textContent);
const bar = byClass(dialog, "agb-bar")[0];
console.log(JSON.stringify({ styles, title: text(byClass(dialog, "dialog-header")[0]),
  summary: byClass(dialog, "agb-summary")[0].textContent, cards, ticked,
  needsYou: byClass(dialog, "agents-board-dialog")[0].className,
  bar: bar.children.map((n) => [n.className, n.attrs.style]), batch: text(byClass(dialog, "agb-batch-card")[0]),
  calls: client.calls.map((c) => c.path) }));
shown.close();
""")
    assert out["styles"] == ["css/agents_map.css", "css/agents_board.css"]
    assert "Agents board" in out["title"] and "Live" in out["title"]
    assert out["summary"] == "3 sessions at work · 1 needs your OK · 1 waiting for their turn"
    cards = {card["id"]: card for card in out["cards"]}
    assert [card["id"] for card in out["cards"]] == ["c2", "c1", "c3"]                  # the one that needs you first
    assert cards["c2"]["cls"].endswith("waiting") and "waiting" in cards["c2"]["dot"]
    assert "run_shell asks for your OK" in cards["c2"]["text"] and "pytest -q tests/unit" in cards["c2"]["text"]
    assert "in the project" not in cards["c2"]["text"] and "Approve…" in cards["c2"]["buttons"]
    running = cards["c1"]
    assert "running" in running["dot"] and "at work" in running["text"]
    assert "Step 4 · Running read_file… · dates.py" in running["text"]
    assert "2 min 05 s" in running["text"] and "12k tokens produced · context 9.8k/16k · 14 t/s" in running["text"]
    assert "+5" in running["text"] and "−1" in running["text"] and "2 files" in running["text"]
    assert "2 sub-agents" in running["buttons"] and "batch Fix issues · item 3" in running["text"]
    assert running["buttons"][-2:] == ["Open", "Stop"]
    assert "queued" in cards["c3"]["dot"] and "Untitled chat" in cards["c3"]["text"]
    assert "waiting for its turn" in cards["c3"]["text"]
    assert out["ticked"][1] == "2 min 10 s"                                            # c1, ticking locally
    assert "agb-needs-you" in out["needsYou"]
    assert [part[0].split()[-1] for part in out["bar"]] == ["done", "failed", "running", "queued"]
    assert out["bar"][2][1] == "flex-grow: 3"
    assert "4/10 done · 3 working · 2 queued · 1 failed" in out["batch"]
    assert out["calls"] == ["/api/agent-sessions", "/api/projects/agents"]          # one look, the next one later


@needs_node
def test_approve_opens_the_chats_own_dialog_and_stop_open_use_the_chats_paths():
    out = run("""
const board = await import("__JS__/components/agents_map_board.js");
const after = SESSIONS.map((s) => (s.conversation_id === "c2" ? { ...s, state: "running", permissions: [] } : s));
const client = boardClient([{ now: 1, sessions: SESSIONS, batches: null }, { now: 2, sessions: after, batches: null }]);
const opened = []; const stopped = []; const maps = [];
const controller = { openConversation: async (id) => opened.push(id), stop: async () => stopped.push("chat"),
  send: () => {} };
appState.set({ currentConversationId: "c3" });
let shown = await board.openAgentsBoard(client, { controller, pollMs: 60000, openMap: async (c, options) => maps.push(options.chat) });
let dialog = layer.children.at(-1);
await buttonsNamed(dialog, "Approve…")[0].click();
const permission = layer.children.at(-1);
const choices = walk(permission).filter((n) => n.tagName === "button").map((n) => n.textContent);
await buttonsNamed(permission, "Allow once")[0].click(); await tick(); await tick();
const afterApprove = { dialogs: layer.children.length, needs: byClass(dialog, "agb-needs").length };
const c1 = byClass(dialog, "agb-card").find((n) => n.attrs["data-session"] === "c1");
await buttonsNamed(c1, "Stop")[0].click(); await tick();
const stopping = byClass(dialog, "agb-card").find((n) => n.attrs["data-session"] === "c1");
const stoppingState = { cls: stopping.className, buttons: walk(stopping).filter((n) => n.tagName === "button").map((n) => n.textContent) };
const c3 = byClass(dialog, "agb-card").find((n) => n.attrs["data-session"] === "c3");
await buttonsNamed(c3, "Stop")[0].click(); await tick();
await buttonsNamed(dialog, "2 sub-agents")[0].click();
await buttonsNamed(byClass(dialog, "agb-card").find((n) => n.attrs["data-session"] === "c2"), "Open")[0].click();
console.log(JSON.stringify({ choices, afterApprove, stoppingState, stopped, maps, opened, closed: shown.dialog === null,
  calls: client.calls.map((c) => [c.method, c.path, c.body]) }));
""")
    assert "Allow once" in out["choices"] and "Deny" in out["choices"]                  # every choice of the chat
    assert "Always allow in this chat" in out["choices"]
    assert out["afterApprove"] == {"dialogs": 1, "needs": 0}                           # decided, looked again
    assert "stopping" in out["stoppingState"]["cls"] and "Stop" not in out["stoppingState"]["buttons"]
    assert out["stopped"] == ["chat"]                                                  # c3 is on screen: its own Stop
    assert out["maps"] == ["c1"] and out["opened"] == ["c2"] and out["closed"]
    calls = out["calls"]
    assert ["POST", "/api/permissions/p1", {"decision": "allow_once"}] in calls
    assert ["POST", "/api/chat/c1/stop", None] in calls and ["POST", "/api/chat/c3/stop", None] not in calls
    assert calls.count(["GET", "/api/agent-sessions", None]) >= 3                      # a fresh look after each action


@needs_node
def test_live_only_while_open_and_visible_and_an_ended_session_stays_a_moment():
    out = run("""
const board = await import("__JS__/components/agents_map_board.js");
const view = await import("__JS__/components/agents_map_board_view.js");
const client = boardClient([{ now: 1, sessions: SESSIONS, batches: null }, { now: 2, sessions: SESSIONS.slice(1), batches: null },
  { now: 3, sessions: [], batches: null }]);
let clock = 1764000000000;
const shown = await board.openAgentsBoard(client, { now: () => clock, pollMs: 5 });
const dialog = layer.children.at(-1);
await shown.approve(SESSIONS[1].permissions[0]);
const asked = layer.children.length;
await wait(30);
const ended = byClass(dialog, "agb-card").find((n) => n.attrs["data-session"] === "c1");
const endedState = { cls: ended?.className, text: text(ended || new FakeNode("x")) };
document.hidden = true;
const looks = () => client.calls.filter((c) => c.path === "/api/agent-sessions").length;   // one look: one of these
const before = looks();
await wait(30);
const whileHidden = looks() - before;
document.hidden = false; docListeners.visibilitychange.forEach((h) => h({ type: "visibilitychange" }));
await tick();
const dismissed = layer.children.length;
clock += view.KEEP_ENDED_MS;
shown.close();
const calls = looks();
await wait(30);
const merged = view.mergeSessions([{ conversation_id: "x", endedAt: clock - view.KEEP_ENDED_MS }], [], clock);
console.log(JSON.stringify({ asked, endedState, whileHidden, dismissed, afterClose: looks() - calls,
  summary: byClass(dialog, "agb-summary")[0].textContent, merged, poll: shown.poll, timer: shown.timer,
  empty: view.summaryText([]), statuses: [view.statusOf({ state: "odd" }), view.statusOf({ endedAt: 1, state: "waiting" })],
  diff: view.diffParts({ diff: { files: 3, counted: false } }), line: view.permissionLine({ summary: "a".repeat(300) }).length }));
""")
    assert out["asked"] == 2                                                         # the board and the chat's dialog
    assert out["endedState"]["cls"].endswith("finished") and "Its turn ended." in out["endedState"]["text"]
    assert out["whileHidden"] <= 1 and out["afterClose"] == 0                       # a hidden tab or a closed board: none
    assert out["dismissed"] == 1                                                     # decided elsewhere: its dialog went
    assert out["summary"].startswith("No agent session is running now.")
    assert out["merged"] == [] and out["poll"] is None and out["timer"] is None
    assert out["statuses"] == ["running", "finished"]
    assert out["diff"] == {"added": "", "removed": "", "files": "3 files"} and out["line"] == 160


@needs_node
def test_the_agents_l_list_and_the_address_open_the_board():
    out = run("""
const { AgentsBadge } = await import("__JS__/components/agents_badge.js");
const opened = [];
location.hash = "#/board";
const controller = { openConversation() {} };
const badge = new AgentsBadge(new FakeNode("div"), { client: fakeClient({ "/api/agents": { agents: [] } }), controller,
  openBoard: async (options) => { opened.push(options.controller === controller); } });
await badge.ready; await tick();
location.hash = "";
badge.toggle.click();
const idle = buttonsNamed(badge.list, "Agents board").length;
badge.update({ type: "agents", agents: [{ id: "a1", name: "coder", kind: "specialist", state: "running", started_at: 1 }], now: 1 });
const running = buttonsNamed(badge.list, "Agents board");
await running[0].click();
const { slashCommands } = await import("__JS__/components/slash_commands.js");
const command = slashCommands({ controller: { client: fakeClient() }, composer: {}, modelSelector: {}, panels: {}, templates: [],
  savedPrompts: () => [], chatModels: () => [], client: fakeClient() }).find((item) => item.id === "board");
const items = byClass(badge.list, "agents-badge-item").length;
const menuClient = fakeClient();                  // one client: the menu's chat-commands watcher is set once
slashCommands({ controller: { client: menuClient }, composer: {}, modelSelector: {}, panels: {}, templates: [],
  savedPrompts: () => [], chatModels: () => [], client: menuClient });
const ids = () => slashCommands({ controller: { client: menuClient }, composer: {}, modelSelector: {}, panels: {},
  templates: [], savedPrompts: () => [], chatModels: () => [], client: menuClient })
  .filter((item) => item.id.endsWith("board")).map((item) => [item.id, item.label]);
const before = ids();
appState.set({ chatCommands: [{ name: "board", kind: "skill", description: "The project's own board" }] });
const after = ids();
appState.set({ chatCommands: [] });
badge.clear();
console.log(JSON.stringify({ opened, idle, running: running.length, items,
  command: command && command.label, before, after }));
""")
    assert out["opened"] == [True, True] and out["idle"] == 1 and out["running"] == 1
    assert out["items"] == 1 and out["command"] == "Agents board"
    # A chat's own command or skill named "board" takes /board; the agents board stays at /agents-board
    assert out["before"] == [["board", "Agents board"], ["agents-board", "Agents board"]]
    assert out["after"] == [["agents-board", "Agents board"], ["board", "board"]]
