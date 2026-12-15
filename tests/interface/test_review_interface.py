"""
Line-by-line review of the web interface (area r11): defects found in interface/js and interface/css.

  - node, with a small fake DOM: stale responses that overwrote newer ones (sidebar history, table pages,
    statistics, notifications tab, channel bar), actions of the Changes panel applied to another chat after a
    chat switch, the canvas tab shown after closing a tab on its left, the listener of a to-do card never removed,
    the model of "Propose an update" (code project) always empty, the media player buttons announcing a stale state;
  - headless Chrome (skipped when not installed): every formula of an answer is typeset, not only the first one;
  - static: every CSS custom property used by the interface is defined.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INTERFACE = PROJECT_ROOT / "interface"
JS = INTERFACE / "js"

CHANGED_JS = ["utils/markdown.js", "components/changes_panel.js", "components/code_canvas.js", "components/data_views.js",
              "components/stats_panel.js", "components/sidebar.js", "components/activity_panel.js",
              "components/user_actions_panel.js", "components/code_project.js",
              "components/media_player.js", "components/steering_slider.js", "components/turn_views.js",
              "components/llamacpp_settings.js", "components/video_actions.js"]

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

# A small DOM: enough for utils/dom.js el() and the components under test (tree, classes, data-*, listeners,
# simple selectors). isConnected means "attached under document.body".
FAKE_DOM = r"""
const camel = (name) => name.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
class FakeNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.nodeName = this.tagName; this.children = []; this.attrs = {};
    this.listeners = {}; this._cls = new Set(); this.parentNode = null; this.hidden = false; this.id = "";
    this._text = ""; this.style = {}; this.dataset = {}; this.disabled = false; this.value = ""; this.title = "";
  }
  get className() { return [...this._cls].join(" "); }
  set className(value) { this._cls = new Set(String(value).split(/\s+/).filter(Boolean)); }
  get classList() {
    const set = this._cls;
    return { add: (...c) => c.forEach((x) => set.add(x)), remove: (...c) => c.forEach((x) => set.delete(x)),
      toggle: (c, on) => { const v = on === undefined ? !set.has(c) : Boolean(on); if (v) set.add(c); else set.delete(c); return v; },
      contains: (c) => set.has(c) };
  }
  _adopt(node) {
    if (!(node instanceof FakeNode)) node = document.createTextNode(String(node));
    if (node.parentNode) node.parentNode._detach(node);
    node.parentNode = this;
    return node;
  }
  _detach(node) { this.children = this.children.filter((c) => c !== node); node.parentNode = null; }
  append(...nodes) { for (const n of nodes) this.children.push(this._adopt(n)); }
  appendChild(node) { this.append(node); return node; }
  prepend(...nodes) { const adopted = nodes.map((n) => this._adopt(n)); this.children.unshift(...adopted); }
  replaceChildren(...nodes) { for (const c of this.children) c.parentNode = null; this.children = []; this.append(...nodes); }
  remove() { if (this.parentNode) this.parentNode._detach(this); }
  removeChild(node) { this._detach(node); return node; }
  _insert(nodes, offset) {
    const parent = this.parentNode;
    const adopted = nodes.map((n) => parent._adopt(n));
    parent.children.splice(parent.children.indexOf(this) + offset, 0, ...adopted);
  }
  before(...nodes) { this._insert(nodes, 0); }
  after(...nodes) { this._insert(nodes, 1); }
  replaceWith(...nodes) { const parent = this.parentNode; this._insert(nodes, 0); parent._detach(this); }
  get firstChild() { return this.children[0] || null; }
  get firstElementChild() { return this.children.find((c) => c.tagName !== "#TEXT") || null; }
  get childElementCount() { return this.children.filter((c) => c.tagName !== "#TEXT").length; }
  get childNodes() { return [...this.children]; }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name === "id") this.id = String(value);
    if (name.startsWith("data-")) this.dataset[camel(name.slice(5))] = String(value);
  }
  getAttribute(name) { return this.attrs[name] ?? null; }
  hasAttribute(name) { return name in this.attrs; }
  removeAttribute(name) { delete this.attrs[name]; }
  addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); }
  removeEventListener(type, handler) { this.listeners[type] = (this.listeners[type] || []).filter((h) => h !== handler); }
  dispatchEvent(event) { (this.listeners[event.type] || []).slice().forEach((h) => h(event)); return true; }
  click() { this.dispatchEvent({ type: "click", target: this, preventDefault() {}, stopPropagation() {}, ctrlKey: false, metaKey: false }); }
  set textContent(value) { this.replaceChildren(); this._text = String(value); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set innerHTML(value) { this.replaceChildren(); this.append(new FakeNode("svg")); }
  get isConnected() { let node = this; while (node.parentNode) node = node.parentNode; return node === document.body; }
  contains(node) { while (node) { if (node === this) return true; node = node.parentNode; } return false; }
  matches(selector) {
    return selector.split(",").some((part) => {
      const [tag, ...classes] = part.trim().split(".");
      return (!tag || this.tagName === tag.toUpperCase()) && classes.every((c) => this._cls.has(c));
    });
  }
  closest(selector) { let node = this; while (node) { if (node.matches?.(selector)) return node; node = node.parentNode; } return null; }
  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => node.children.forEach((child) => { if (child.matches(selector)) found.push(child); walk(child); });
    walk(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  focus() {} select() {} scrollIntoView() {} setSelectionRange() {}
}
globalThis.Node = FakeNode;
const elementsById = {};
globalThis.document = {
  body: new FakeNode("body"), head: new FakeNode("head"), documentElement: new FakeNode("html"),
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (text) => { const n = new FakeNode("#text"); n._text = String(text); return n; },
  getElementById: (id) => elementsById[id] || null,
  querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, removeEventListener() {}, activeElement: null,
};
function mount(id, tag = "div") { const node = new FakeNode(tag); node.id = id; elementsById[id] = node; document.body.append(node); return node; }
mount("dialog-layer"); mount("toast-layer");
globalThis.window = globalThis;
globalThis.marked = { setOptions() {}, parse: (text) => text };                 // utils/markdown.js at import time
globalThis.DOMPurify = () => ({ addHook() {}, sanitize: (html) => html });
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.requestAnimationFrame = (f) => setTimeout(f, 0);
const listeners = {};
globalThis.addEventListener = (type, handler) => { (listeners[type] ||= []).push(handler); };
globalThis.removeEventListener = (type, handler) => { listeners[type] = (listeners[type] || []).filter((h) => h !== handler); };
globalThis.dispatchEvent = (event) => { (listeners[event.type] || []).slice().forEach((h) => h(event)); return true; };
globalThis.CustomEvent = class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } };
const tick = () => new Promise((r) => setTimeout(r, 0));
function deferred() { let resolve, reject; const p = new Promise((a, b) => { resolve = a; reject = b; }); return { p, resolve, reject }; }
function walk(node, out = []) { out.push(node); node.children.forEach((c) => walk(c, out)); return out; }
const texts = (node) => walk(node).filter((n) => n.tagName === "#TEXT").map((n) => n._text).join("|");
const buttonWithText = (root, text) => walk(root).find((n) => n.tagName === "BUTTON" && n.textContent === text);
"""


def run_node(script: str) -> dict:
    # process.exit: components with periodic refreshes (setInterval) would keep node alive
    source = (FAKE_DOM + script + "\nprocess.exit(0);\n").replace("__JS__", JS.as_uri())
    result = subprocess.run(["node", "--input-type=module", "-e", source],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
@pytest.mark.parametrize("name", CHANGED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


# --------------------------------------------------------------------------- #
# Stale responses must never overwrite a newer one
# --------------------------------------------------------------------------- #

@needs_node
def test_sidebar_history_keeps_the_latest_reload():
    """Typing "a" then "ab" (or entering then leaving a project): a slow older answer must not replace the newer list."""
    out = run_node("""
for (const id of ["conversation-list", "chat-search", "new-chat", "sidebar-close", "sidebar-open", "show-archived", "app"]) mount(id);
const { Sidebar } = await import("__JS__/components/sidebar.js");
const { appState } = await import("__JS__/state/app_state.js");
const pending = [];
const client = { conversations: (filters) => { const d = deferred(); pending.push({ filters, d }); return d.p; } };
const sidebar = new Sidebar(client, { onSelect() {}, onNewChat() {}, onDeleted() {} });
appState.set({ search: "a" });
const first = sidebar.reload();
appState.set({ search: "ab" });
const second = sidebar.reload();
pending[1].d.resolve([{ id: "new", title: "ab chat", updated_at: new Date().toISOString() }]);
await second;
pending[0].d.resolve([{ id: "old", title: "a chat", updated_at: new Date().toISOString() }]);
await first;
console.log(JSON.stringify({ ids: appState.get("conversations").map((c) => c.id) }));
""")
    assert out["ids"] == ["new"]


@needs_node
def test_table_view_shows_the_page_last_asked_for():
    """Next page clicked twice quickly / a sort while a page loads: the older page must not land on top."""
    out = run_node("""
const { renderTable } = await import("__JS__/components/data_views.js");
const pending = [];
const client = { fileTable: (id, options) => { const d = deferred(); pending.push({ options, d }); return d.p; } };
const page = (offset, label) => ({ sheets: [], sheet: "", total: 300, all_rows: 300, offset, rows: [[label]], columns: ["c"], truncated: false });
const root = renderTable({ file: { id: "f" } }, client);
pending[0].d.resolve(page(0, "first"));
await tick();
const next = walk(root).filter((n) => n.tagName === "BUTTON").find((b) => b.textContent === "›");
next.click();            // offset 100
next.click();            // offset 200
pending[2].d.resolve(page(200, "third page"));
await tick();
pending[1].d.resolve(page(100, "second page"));
await tick();
const cells = walk(root).filter((n) => n.tagName === "TD").map((n) => n.textContent);
console.log(JSON.stringify({ cells, offsets: pending.map((p) => p.options.offset) }));
""")
    assert out["offsets"] == [0, 100, 200]
    assert out["cells"] == ["third page"]


@needs_node
def test_statistics_keep_the_period_last_chosen():
    out = run_node("""
const { openStatsPanel } = await import("__JS__/components/stats_panel.js");
const pending = [];
const client = { stats: (days, scope) => { const d = deferred(); pending.push({ days, d }); return d.p; } };
const stats = (turns) => ({ totals: { turns, seconds: 10, tool_calls: 0, tool_errors: 0, coding_turns: 0, output_tokens: 0 },
  per_day: [], per_model: [], tools: [], benchmark: [] });
openStatsPanel(client);
const layer = document.getElementById("dialog-layer");
const period = walk(layer).find((n) => n.tagName === "SELECT");
period.value = "7";
period.dispatchEvent({ type: "change" });
pending[1].d.resolve(stats(7));
await tick();
pending[0].d.resolve(stats(30));
await tick();
const values = walk(layer).filter((n) => n._cls.has("stat-value")).map((n) => n.textContent);
console.log(JSON.stringify({ answers: values[0] }));
""")
    assert out["answers"] == "7"


@needs_node
def test_activity_notifications_tab_never_leaks_into_another_tab():
    """Notifications clicked, then Running at once: "Mark all as read" must not appear in the Running tab."""
    out = run_node("""
mount("toolbar");
const { ActivityPanel } = await import("__JS__/components/activity_panel.js");
const slow = deferred();
const client = { notifications: () => slow.p, jobs: async () => [] };
const panel = new ActivityPanel(client, () => {});
panel.open("notifications");
const layer = document.getElementById("dialog-layer");
const tab = walk(layer).find((n) => n.dataset?.tab === "jobs");
tab.click();
slow.resolve([{ id: 1, title: "t", body: "b", created_at: new Date().toISOString(), read: false }]);
await tick(); await tick();
clearInterval(panel.refreshTimer);
const footer = walk(layer).find((n) => n._cls.has("dialog-footer"));
console.log(JSON.stringify({ footer: footer.children.map((n) => n.textContent) }));
""")
    assert out["footer"] == []


@needs_node
def test_activity_notifications_tab_reports_a_failed_load():
    out = run_node("""
mount("toolbar");
const { ActivityPanel } = await import("__JS__/components/activity_panel.js");
let unhandled = 0;
process.on("unhandledRejection", () => { unhandled += 1; });
const client = { notifications: async () => { throw new Error("engine down"); } };
new ActivityPanel(client, () => {}).open("notifications");
await tick(); await tick();
const toasts = document.getElementById("toast-layer").children.map((n) => n.textContent);
console.log(JSON.stringify({ unhandled, toasts }));
""")
    assert out["unhandled"] == 0
    assert out["toasts"] == ["engine down"]


# --------------------------------------------------------------------------- #
# Chat switches
# --------------------------------------------------------------------------- #

@needs_node
def test_changes_panel_acts_on_the_chat_it_shows():
    """Changes of chat A open, Ctrl+K opens chat B: "Undo the turn" must not undo turn #3 of chat B."""
    out = run_node("""
const { ChangesPanel } = await import("__JS__/components/changes_panel.js");
let current = "chat-A";
const calls = [];
const data = { checkpoint: { id: 3, label: "turn" }, pending: 1, files: [{ path: "/p/a.py", relative: "a.py", status: "modified",
  added: 1, removed: 0, pending: 1, hunks: [] }] };
const client = {
  editorChanges: async (id) => { calls.push(["list", id]); return data; },
  undoTurn: async (id, checkpoint) => { calls.push(["undo", id, checkpoint]); return { restored: [] }; },
  acceptChanges: async (id, body) => { calls.push(["accept", id]); return {}; },
};
const panel = new ChangesPanel(client, () => current);
await panel.open();
current = "chat-B";                                   // another chat opened while the dialog stays open
const layer = document.getElementById("dialog-layer");
buttonWithText(layer, "Accept all").click();
await tick(); await tick();
buttonWithText(layer, "Undo the turn").click();
await tick();
buttonWithText(layer, "Confirm").click();             // the confirmation dialog
await tick(); await tick(); await tick();
console.log(JSON.stringify({ calls }));
""")
    assert ["accept", "chat-A"] in out["calls"]
    assert ["undo", "chat-A", 3] in out["calls"]
    assert all(call[1] == "chat-A" for call in out["calls"])


@needs_node
def test_closing_a_canvas_tab_on_the_left_keeps_the_active_tab():
    out = run_node("""
mount("canvas", "aside");
const { CodeCanvas } = await import("__JS__/components/code_canvas.js");
const canvas = new CodeCanvas({}, () => {});
canvas.render = () => {};
["def a(): pass", "def b(): pass", "def c(): pass", "def d(): pass"].forEach((code) => canvas.open(code, "python"));
canvas.activeIndex = 2;                                  // "c" on screen
canvas.closeTab(0);                                      // close "a"
const shown = canvas.active.title;
canvas.activeIndex = 0;                                  // "b" on screen
canvas.closeTab(2);                                      // close "d"
console.log(JSON.stringify({ shown, after: canvas.active.title }));
""")
    assert out == {"shown": "c", "after": "b"}


# --------------------------------------------------------------------------- #
# Leaks, wrong variables, accessibility
# --------------------------------------------------------------------------- #

@needs_node
def test_user_action_card_listener_goes_away_with_the_card():
    """A card that never saw a change event while on screen must not stay subscribed after it is gone."""
    out = run_node("""
const { renderUserActionCard } = await import("__JS__/components/user_actions_panel.js");
let loads = 0;
const client = { userAction: async () => { loads += 1; return null; } };
const column = new FakeNode("div");
document.body.append(column);
const card = renderUserActionCard({ action_id: "a1" }, client);
column.append(card);                                    // drawn in the chat
await tick(); await tick();
card.remove();                                          // chat switched: the card is gone
window.dispatchEvent(new CustomEvent("carlegid:user-actions"));
window.dispatchEvent(new CustomEvent("carlegid:user-actions"));
await tick();
console.log(JSON.stringify({ subscribed: (listeners["carlegid:user-actions"] || []).length, loads }));
""")
    assert out["subscribed"] == 0
    assert out["loads"] == 1


@needs_node
def test_propose_knowledge_uses_the_model_of_the_chat():
    out = run_node("""
mount("code-project", "button");
const { CodeProject } = await import("__JS__/components/code_project.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.setPreference("model", "qwen3:14b");
appState.set({ currentConversationId: "c1" });
let asked = null;
const client = {
  projectKnowledge: async () => ({ text: "", file: ".carlegid/knowledge.md" }),
  proposeKnowledge: async (id, model) => { asked = model; return { proposal: null }; },
};
const project = new CodeProject(client, async () => "c1");
const section = new FakeNode("div");
await project.renderKnowledge(section);
walk(section).find((n) => n.tagName === "BUTTON").click();
await tick(); await tick();
console.log(JSON.stringify({ asked }));
""")
    assert out["asked"] == "qwen3:14b"


@needs_node
def test_media_player_buttons_announce_the_current_state():
    """aria-label wins over title for screen readers: it must follow play/pause and mute/unmute."""
    out = run_node("""
mount("media-panel", "aside");
const { MediaPlayer } = await import("__JS__/components/media_player.js");
const player = new MediaPlayer({ client: { url: (u) => u, withToken: (u) => u } });
player.playPreview({ preview_kind: "media", items: [{ provider: "audio", url: "https://example.com/a.mp3", title: "song" }] });
player.state.playing = true;
player.state.muted = true;
player.renderStatus();
console.log(JSON.stringify({ play: player.playButton.getAttribute("aria-label"), mute: player.muteButton.getAttribute("aria-label") }));
""")
    assert out == {"play": "Pause", "mute": "Unmute"}


# --------------------------------------------------------------------------- #
# Static: CSS custom properties
# --------------------------------------------------------------------------- #

def test_every_css_custom_property_used_is_defined():
    """var(--name) without a fallback of an undefined property makes the declaration invalid (e.g. a transparent sticky
    table header that the rows scroll through)."""
    css = "\n".join(path.read_text(encoding="utf-8") for path in sorted((INTERFACE / "css").glob("*.css")))
    defined = set(re.findall(r"(--[\w-]+)\s*:", css))
    sources = [css] + [path.read_text(encoding="utf-8") for path in sorted(JS.rglob("*.js"))]
    used = set()
    for source in sources:
        used.update(re.findall(r"var\((--[\w-]+)\s*\)", source))                  # no fallback
        used.update(re.findall(r"themeColor\(\"(--[\w-]+)\"", source))             # data_views.js reads tokens
    assert sorted(used - defined) == []


# --------------------------------------------------------------------------- #
# Headless Chrome: formulas
# --------------------------------------------------------------------------- #

CHROME = next((shutil.which(name) for name in ("google-chrome", "chromium", "chromium-browser") if shutil.which(name)), None)

MATH_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<script src="interface/vendor/marked.min.js"></script>
<script src="interface/vendor/purify.min.js"></script>
<script type="application/json" id="vendor-manifest">{}</script>
</head><body><pre id="result"></pre>
<script type="module">
const { renderMarkdown } = await import("./interface/js/utils/markdown.js");
// Two text nodes with formulas one right after the other (the second inside **...**), the second one shorter
// than the offset where the first formula ended: the second formula must be typeset too
const view = renderMarkdown("A fairly long sentence with many words before the formula $a^2$ and then **$b$**.\\n\\n$c$ and $d$");
document.getElementById("result").textContent = JSON.stringify({
  placeholders: (view.textContent.match(/KATEXPH/g) || []).length,
  formulas: view.querySelectorAll("span[data-math-pending], .katex").length,
});
</script></body></html>
"""


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.mark.skipif(CHROME is None, reason="Chrome/Chromium not installed")
def test_every_formula_of_an_answer_is_typeset(tmp_path):
    (tmp_path / "interface").symlink_to(INTERFACE, target_is_directory=True)
    (tmp_path / "page.html").write_text(MATH_PAGE, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/page.html"
        result = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                                 f"--user-data-dir={tmp_path / 'profile'}", "--virtual-time-budget=5000",
                                 "--dump-dom", url], capture_output=True, text=True, timeout=120)
    finally:
        server.shutdown()
    marker = '<pre id="result">'
    assert marker in result.stdout, result.stderr[-2000:]
    out = json.loads(html.unescape(result.stdout.split(marker, 1)[1].split("</pre>", 1)[0]))
    assert out == {"placeholders": 0, "formulas": 4}


@needs_node
def test_steering_slider_keeps_the_scale_of_the_model_last_chosen():
    out = run_node("""
mount("model-selector");
const { SteeringSlider } = await import("__JS__/components/steering_slider.js");
const { appState } = await import("__JS__/state/app_state.js");
let current = "a:steered";
const pending = {};
const client = { request: (path) => { const d = deferred(); pending[decodeURIComponent(path.split("model=")[1])] = d; return d.p; } };
const slider = new SteeringSlider(client, { currentModelName: () => current });
appState.set({ models: [{ name: "a:steered", source: "steered" }, { name: "b:steered", source: "steered" }] });
current = "b:steered";
slider.update();
pending["b:steered"].resolve({ steered: true, ffn: 2 });
await tick();
pending["a:steered"].resolve({ steered: true, ffn: -1 });
await tick();
console.log(JSON.stringify({ model: slider.model, value: slider.input.value }));
""")
    assert out == {"model": "b:steered", "value": "2"}


@needs_node
def test_a_reminder_card_says_saved_or_reminder_while_the_item_is_open():
    """A reminder asked "now and then" (engine/memory/user_actions/asked.py): its card heads "Saved ... remind you"
    when the message saved it, "Reminder" when it is shown again; a done item reads as done whatever the card says."""
    out = run_node("""
const { renderUserActionCard } = await import("__JS__/components/user_actions_panel.js");
const heads = [];
for (const [reminder, status] of [["saved", "open"], ["due", "open"], ["due", "done"], [undefined, "open"]]) {
  const client = { userAction: async () => ({ id: "a1", title: "Water the plants", status, priority: "high" }) };
  const card = renderUserActionCard({ action_id: "a1", reminder }, client);
  document.body.append(card);
  await tick(); await tick();
  heads.push(walk(card).find((n) => n._cls.has("user-action-card-title")).textContent);
  card.remove();
}
console.log(JSON.stringify({ heads }));
""")
    assert out["heads"] == ["Saved in your to-do list: CarlEgid will remind you now and then", "Reminder", "Done",
                            "In your to-do list"]


@needs_node
def test_user_actions_panel_shows_the_tab_last_chosen():
    out = run_node("""
mount("open-user-actions", "button"); mount("user-actions-badge", "span");
const { UserActionsPanel } = await import("__JS__/components/user_actions_panel.js");
const pending = [];
const client = { userActionsSummary: async () => ({ active: 0 }), projects: () => new Promise(() => {}),
  userActions: (status) => { const d = deferred(); pending.push({ status, d }); return d.p; } };
const panel = new UserActionsPanel(client);
panel.open();
const layer = document.getElementById("dialog-layer");
buttonWithText(layer, "Done").click();
const item = (title, status) => ({ id: title, title, status, priority: "normal" });
pending[1].d.resolve([item("finished task", "done")]);
await tick();
pending[0].d.resolve([item("open task", "open")]);
await tick(); await tick();
const titles = walk(layer).filter((n) => n._cls.has("user-action-title")).map((n) => n.textContent);
console.log(JSON.stringify({ asked: pending.map((p) => p.status), titles }));
""")
    assert out["asked"] == ["open", "done"]
    assert out["titles"] == ["finished task"]


@needs_node
def test_notifications_poll_survives_a_browser_without_the_notification_constructor():
    """Phone browsers throw on new Notification(): every new notification must still get its toast."""
    out = run_node("""
mount("toolbar");
const { ActivityPanel } = await import("__JS__/components/activity_panel.js");
globalThis.Notification = class { constructor() { throw new TypeError("Illegal constructor"); } };
Notification.permission = "granted";
let batch = [];
const client = { notifications: async () => batch };
const panel = new ActivityPanel(client, () => {});
await panel.poll();                                   // startup: the ones already there are not toasted
batch = [{ id: 1, title: "A", body: "one" }, { id: 2, title: "B", body: "two" }];
let error = null;
try { await panel.poll(); } catch (exc) { error = exc.message; }
const toasts = document.getElementById("toast-layer").children.map((n) => n.textContent);
console.log(JSON.stringify({ error, toasts }));
""")
    assert out["error"] is None
    assert out["toasts"] == ["A: one", "B: two"]


@needs_node
def test_message_version_switcher_buttons_have_a_name():
    out = run_node("""
const { UserTurnView } = await import("__JS__/components/turn_views.js");
const view = new UserTurnView({ id: "m1", content: "hello", branches: { current: 1, total: 2 } },
  { client: {}, onEdit() {}, onImageClick() {}, onSelectBranch() {} });
const arrows = walk(view.root).filter((n) => n.tagName === "BUTTON" && ["‹", "›"].includes(n.textContent));
console.log(JSON.stringify({ labels: arrows.map((b) => b.getAttribute("aria-label")) }));
""")
    assert out["labels"] == ["Previous version", "Next version"]


LIST_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<script src="interface/vendor/marked.min.js"></script>
<script src="interface/vendor/purify.min.js"></script>
<script type="application/json" id="vendor-manifest">{}</script>
</head><body><pre id="result"></pre>
<script type="module">
const { renderMarkdown } = await import("./interface/js/utils/markdown.js");
const { stableBoundary } = await import("./interface/js/utils/stream_markdown.js");
const loose = renderMarkdown("1. one\\n\\n2. two\\n\\n3. three");
const split = renderMarkdown("1. one\\n\\n```\\ncode\\n```\\n\\n2. two");
const text = "1. one\\n\\n2. two\\n\\n";
document.getElementById("result").textContent = JSON.stringify({
  looseLists: loose.querySelectorAll("ol").length, looseItems: loose.querySelectorAll("ol > li").length,
  splitStarts: [...split.querySelectorAll("ol")].map((ol) => ol.getAttribute("start") || "1"),
  streamBoundary: stableBoundary(text, 0),
});
</script></body></html>
"""


@pytest.mark.skipif(CHROME is None, reason="Chrome/Chromium not installed")
def test_loose_and_interrupted_ordered_lists_keep_their_numbers(tmp_path):
    """Answers render with marked (CommonMark): a loose list stays one <ol>, a list after a code block keeps start=2,
    and the streaming renderer never cuts a list at a blank line (stream_markdown.js LIST_ITEM)."""
    (tmp_path / "interface").symlink_to(INTERFACE, target_is_directory=True)
    (tmp_path / "page.html").write_text(LIST_PAGE, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/page.html"
        result = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                                 f"--user-data-dir={tmp_path / 'profile'}", "--virtual-time-budget=5000",
                                 "--dump-dom", url], capture_output=True, text=True, timeout=120)
    finally:
        server.shutdown()
    marker = '<pre id="result">'
    assert marker in result.stdout, result.stderr[-2000:]
    out = json.loads(html.unescape(result.stdout.split(marker, 1)[1].split("</pre>", 1)[0]))
    assert out == {"looseLists": 1, "looseItems": 3, "splitStarts": ["1", "2"], "streamBoundary": 0}


def test_llamacpp_status_and_video_audio_labels_are_collected_for_translation():
    """They were plain strings passed to t(): never extracted, so shown in English in every language."""
    import sys
    from tests.support.script_folders import add_script_folders
    add_script_folders("i18n")
    import extract_i18n

    keys = set(extract_i18n.collect_keys())
    assert {"available", "not applicable", "missing binary", "No audio", "Music", "Ambience", "Narration over music"} <= keys
