"""
Interface hardening (code review 2026-10-06: H10, H11, H23 and the interface MEDIUM/LOW items).

  - node: chat switching races (openSeq), one stream at a time, ensureConversation never overrides a chat
    opened meanwhile, the live turn is reset when the history is redrawn, the activity line stops
    extrapolating time without heartbeats, arena apply closes only its own dialogs, the image editor
    removes its resize listener however it is closed;
  - headless Chrome (skipped when not installed): the vendored DOMPurify with the Markdown policy drops
    id/style/srcset/forms/media/svg, no remote resource is requested without a click, task lists, KaTeX
    and code highlighting still work, the dialog/toast layers captured at start-up cannot be shadowed.
"""

from __future__ import annotations

import json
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

CHANGED_JS = ["utils/markdown.js", "components/dialog.js", "components/toast.js", "components/memory_panel.js",
              "main.js", "components/composer.js", "chat_controller.js", "components/arena_card.js",
              "components/image_mask_editor.js", "components/activity_line.js"]

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def run_node(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", script.replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
@pytest.mark.parametrize("name", CHANGED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_activity_timing_stops_after_the_heartbeats_stop():
    out = run_node("""
import { activityTiming, STALE_AFTER_S } from "__JS__/components/activity_line.js";
console.log(JSON.stringify({ limit: STALE_AFTER_S, live: activityTiming(10, 2), edge: activityTiming(10, 5),
  stale: activityTiming(10, 60) }));
""")
    assert out["limit"] == 5
    assert out["live"] == {"elapsed": 12, "stale": False, "silence": 2}
    assert out["edge"]["stale"] is False
    assert out["stale"] == {"elapsed": 15, "stale": True, "silence": 60}       # frozen, not 70 s


# A ChatController with fake collaborators; deferred() gives promises resolved by the test.
CONTROLLER_HARNESS = """
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = { getElementById: () => null, title: "", hidden: false };
globalThis.history = { replaceState() {} };
globalThis.location = { pathname: "/" };
globalThis.requestAnimationFrame = (f) => setTimeout(f, 0);
const { ChatController } = await import("__JS__/chat_controller.js");
const { appState } = await import("__JS__/state/app_state.js");
const tick = () => new Promise((r) => setTimeout(r, 0));
function deferred() { let resolve, reject; const p = new Promise((a, b) => { resolve = a; reject = b; }); return { p, resolve, reject }; }
const log = [];
const turns = [];
function fakeTurn() {
  const turn = { activities: [], finished: 0, setActivity(a) { this.activities.push(a.phase); }, finishActivity() { this.finished += 1; },
    root: { isConnected: true, querySelector: () => null }, appendToken(text) { log.push(["token", this.index, text]); },
    fullText: () => "" };
  turn.index = turns.length; turns.push(turn);
  return turn;
}
const chatView = { renderMessages(messages) { log.push(["render", messages.map((m) => m.id).join(",")]); },
  appendAssistantTurn: fakeTurn, appendUserTurn: () => ({ root: { remove() {}, previousElementSibling: null } }),
  showWelcome() {}, scrollToBottom() {}, isNearBottom: () => true, column: {}, lastAssistantTurn: null };
const noop = () => {};
const composer = { reset: noop, setReadOnly: noop, setText: noop, contextMeter: null };
const client = {};
const controller = new ChatController({ client, chatView, composer,
  sidebar: { reload: noop, updateTitle: noop }, canvas: { reset: noop, close: noop, openPreview: noop },
  permissions: { dismissAll: noop, dismiss: noop, show: noop },
  voiceInput: {}, voiceOutput: { stop: noop }, modelSelector: { isInstalled: () => true, currentModelName: () => "m" } });
controller.statusLine = { hidden: true, querySelector: () => ({}) };
controller.showInterrupted = async () => {};
client.interrupted = async () => ({ interrupted: null });
client.suggestions = async () => ({ suggestions: [] });
"""


@needs_node
def test_out_of_order_open_keeps_the_last_click():
    out = run_node(CONTROLLER_HARNESS + """
const pending = {};
client.conversation = (id) => { pending[id] = deferred(); return pending[id].p; };
client.busy = async () => ({ busy: false });
const first = controller.openConversation("A");
const second = controller.openConversation("B");
await tick();
pending.B.resolve({ id: "B", messages: [{ id: "b1" }] });
await second;
pending.A.resolve({ id: "A", messages: [{ id: "a1" }] });
await first;
console.log(JSON.stringify({ current: appState.get("currentConversationId"), log }));
""")
    assert out["current"] == "B"
    assert out["log"] == [["render", "b1"]]


@needs_node
def test_opening_a_busy_chat_twice_attaches_one_stream():
    out = run_node(CONTROLLER_HARNESS + """
let streams = 0;
client.conversation = async (id) => ({ id, messages: [] });
client.busy = async () => ({ busy: true });
client.resumeStream = (id, onEvent, signal) => { streams += 1;
  return new Promise((resolve, reject) => signal.addEventListener("abort", () => reject(Object.assign(new Error("x"), { name: "AbortError" })))); };
controller.openConversation("X");
controller.openConversation("X");
for (let i = 0; i < 10; i++) await tick();
const afterTwoOpens = streams;
// Clicking the chat already followed live does nothing
await controller.openConversation("X");
for (let i = 0; i < 10; i++) await tick();
console.log(JSON.stringify({ afterTwoOpens, total: streams, busy: appState.get("busy") }));
""")
    assert out == {"afterTwoOpens": 1, "total": 1, "busy": True}


@needs_node
def test_a_new_stream_lets_the_previous_one_go_and_ignores_its_events():
    out = run_node(CONTROLLER_HARNESS + """
const signals = [];
const handlers = [];
const start = (signal, onEvent) => { signals.push(signal); handlers.push(onEvent);
  return new Promise((resolve, reject) => signal.addEventListener("abort", () => reject(Object.assign(new Error("x"), { name: "AbortError" })))); };
client.conversation = async (id) => ({ id, messages: [] });
appState.set({ currentConversationId: "C" });
controller.beginTurn({ isNewConversation: false, rerenderOnHistory: false });
const firstRun = controller.runStream(start);
controller.beginTurn({ isNewConversation: false, rerenderOnHistory: false });
const secondRun = controller.runStream(start);
await firstRun;
handlers[0]({ type: "token", text: "old" });
handlers[1]({ type: "token", text: "new" });
console.log(JSON.stringify({ firstAborted: signals[0].aborted, secondAborted: signals[1].aborted,
  busy: appState.get("busy"), sameController: controller.abortController?.signal === signals[1],
  tokens: log.filter((e) => e[0] === "token").map((e) => e[2]) }));
""")
    assert out == {"firstAborted": True, "secondAborted": False, "busy": True, "sameController": True,
                   "tokens": ["new"]}


@needs_node
def test_ensure_conversation_never_overrides_a_chat_opened_meanwhile():
    out = run_node(CONTROLLER_HARNESS + """
const created = deferred();
client.createConversation = () => created.p;
client.conversation = async (id) => ({ id, messages: [] });
client.busy = async () => ({ busy: false });
appState.set({ currentConversationId: null });
const creating = controller.ensureConversation();
await controller.openConversation("B");
created.resolve({ id: "NEW" });
let error = null;
try { await creating; } catch (e) { error = e.message; }
console.log(JSON.stringify({ current: appState.get("currentConversationId"), error }));
""")
    assert out["current"] == "B"
    assert out["error"]


@needs_node
def test_regenerate_redraw_moves_the_live_turn_to_the_new_view():
    out = run_node(CONTROLLER_HARNESS + """
appState.set({ currentConversationId: "C", messages: [] });
controller.beginTurn({ isNewConversation: false, rerenderOnHistory: true });
controller.handleEvent({ type: "activity", phase: "queued" });
const before = controller.liveTurn;
controller.handleEvent({ type: "history", messages: [{ id: "u1", seq: 1 }] });
controller.handleEvent({ type: "token", text: "hi" });
console.log(JSON.stringify({ oldFinished: before.finished, sameTurn: controller.liveTurn === before,
  newActivities: controller.liveTurn.activities, tokens: log.filter((e) => e[0] === "token") }));
""")
    assert out["oldFinished"] == 1 and out["sameTurn"] is False
    assert out["newActivities"] == ["queued"]
    assert out["tokens"] == [["token", 1, "hi"]]          # into the turn created after the redraw


@needs_node
def test_arena_apply_closes_only_its_own_permission_dialogs():
    out = run_node("""
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = { getElementById: () => null, createElementNS: () => ({}), createElement: () => ({}) };
const { ArenaCard } = await import("__JS__/components/arena_card.js").catch(() => ({}));
const dismissed = [];
const permissions = { show() {}, dismiss(id) { dismissed.push(id); }, dismissAll() { dismissed.push("ALL"); } };
const card = Object.create(ArenaCard.prototype);
Object.assign(card, { permissions, arenaId: "a", render() {}, load: async () => {},
  client: { applyArena: async (id, number, onEvent) => { onEvent({ type: "permission_request", request_id: "r1" });
    onEvent({ type: "permission_request", request_id: "r2" }); onEvent({ type: "permission_resolved", request_id: "r1" }); } } });
await card.apply(1);
console.log(JSON.stringify({ dismissed }));
""")
    assert out["dismissed"] == ["r1", "r2"]


def test_static_policies_in_the_sources():
    markdown = (JS / "utils" / "markdown.js").read_text(encoding="utf-8")
    assert "window.DOMPurify.sanitize(" not in markdown                 # the strict instance only
    for name in ('"id"', '"name"', '"style"', '"srcset"', '"background"', "SANITIZE_NAMED_PROPS: true"):
        assert name in markdown
    for tag in ("form", "button", "textarea", "select", "video", "audio", "source", "svg", "math", "style"):
        assert f'"{tag}"' in markdown.split("FORBID_TAGS")[1].split("]")[0]
    editor = (JS / "components" / "image_mask_editor.js").read_text(encoding="utf-8")
    assert 'onClose: () => window.removeEventListener("resize", fit)' in editor
    assert "dismissAll" not in (JS / "components" / "arena_card.js").read_text(encoding="utf-8")
    for path in ("components/dialog.js", "components/toast.js", "components/memory_panel.js", "chat_controller.js"):
        source = (JS / path).read_text(encoding="utf-8")
        for layer in ("dialog-layer", "toast-layer", "context-meter"):
            # only the module-level capture (dialog.js/toast.js) may look the layers up
            uses = source.count(f'getElementById("{layer}")')
            assert uses == (2 if (path, layer) in {("components/dialog.js", "dialog-layer"),
                                                    ("components/toast.js", "toast-layer")} else 0), (path, layer)


# --------------------------------------------------------------------------- #
# Headless Chrome: the real vendored DOMPurify, marked, KaTeX and highlight.js
# --------------------------------------------------------------------------- #

CHROME = next((shutil.which(name) for name in ("google-chrome", "chromium", "chromium-browser")
               if shutil.which(name)), None)

TEST_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<script src="interface/vendor/marked.min.js"></script>
<script src="interface/vendor/purify.min.js"></script>
<script type="application/json" id="vendor-manifest">
  {"hljs": {"script": "interface/vendor/highlight.min.js"},
   "katex": {"script": "interface/vendor/katex/katex.min.js", "style": "interface/vendor/katex/katex.min.css"}}
</script>
</head><body>
<main id="chat"></main>
<div class="dialog-layer" id="dialog-layer"></div>
<div class="toast-layer" id="toast-layer"></div>
<pre id="result"></pre>
<script type="module">
const { renderMarkdown, enhanceCodeBlocks } = await import("./interface/js/utils/markdown.js");
const { openDialog } = await import("./interface/js/components/dialog.js");
const { showToast } = await import("./interface/js/components/toast.js");
const realDialogLayer = document.getElementById("dialog-layer");
const realToastLayer = document.getElementById("toast-layer");
const B = "/beacon/";
const attack = [
  '<div id="dialog-layer" style="position:fixed;inset:0;opacity:.02">x</div>',
  '<div id="toast-layer">t</div><img name="body"><a id="context-meter">m</a>',
  '<div class="dialog-backdrop markdown">overlay</div>',
  `<img srcset="${B}srcset 1x">`, `<img src="${B}img">`, `<p style="background:url(${B}style)">s</p>`,
  `<video src="${B}video" autoplay poster="${B}poster"></video><audio src="${B}audio" autoplay></audio>`,
  `<video><source src="${B}source"></video><picture><source srcset="${B}picture"><img src="${B}pimg"></picture>`,
  `<svg><image href="${B}svg"/></svg><math><mi>x</mi></math>`, `<input type="image" src="${B}input">`,
  `<table background="${B}table"><tr><td background="${B}td">x</td></tr></table>`,
  `<form action="${B}form"><input type="password" name="p"><button>Login</button><textarea></textarea><select></select></form>`,
  `<style>@import url(${B}styletag); body{background:url(${B}stylebody)}</style>`,
  "",
  "- [x] done", "- [ ] todo", "",
  `![remote](http://127.0.0.1:${location.port}${B}markdown)`, "",
  "```python", "def f(x):", "    return x", "```", "",
  "Euler: $e^{i\\\\pi} + 1 = 0$", "",
  "[link](javascript:alert(1)) [ok](https://example.com)",
].join("\\n");
const view = renderMarkdown(attack);
document.getElementById("chat").append(view);
enhanceCodeBlocks(view, () => {});
// A raw element with the id placed BEFORE the real layers after start-up: the captured references win
const fake = document.createElement("div");
fake.id = "dialog-layer";
document.getElementById("chat").prepend(fake);
openDialog({ title: "permission" });
showToast("hello");
await new Promise((r) => setTimeout(r, 2500));       // KaTeX / highlight.js load on demand
const beacons = performance.getEntriesByType("resource").map((e) => e.name).filter((n) => n.includes(B));
const remoteButton = [...view.querySelectorAll(".remote-image-button")].find((b) => b.title.endsWith("/beacon/markdown"));
document.cookie = "phase=clicked";
remoteButton?.click();
await new Promise((r) => setTimeout(r, 500));
const afterClick = performance.getEntriesByType("resource").map((e) => e.name).filter((n) => n.includes(B));
const all = [...view.querySelectorAll("*")];
document.getElementById("result").textContent = JSON.stringify({
  beacons, afterClick,
  ids: all.filter((n) => n.hasAttribute("id")).length,
  names: all.filter((n) => n.hasAttribute("name")).length,
  styledOutsideKatex: all.filter((n) => n.hasAttribute("style") && !n.closest(".katex")).length,
  forbidden: ["form", "textarea", "select", "video", "audio", "source", "picture", "svg", "math", "style",
    "input:not([type=checkbox])", "[srcset]", "[background]", "[poster]"]
    // KaTeX (MathML, svg), the code block icons and the "Copy table" icon are added after the sanitizer by trusted code
    .filter((sel) => [...view.querySelectorAll(sel)].some((n) => !n.closest(".katex, .code-block-header, .table-copy"))),
  loginButton: [...view.querySelectorAll("button")].some((b) => b.textContent.includes("Login")),
  checkboxes: [...view.querySelectorAll("input[type=checkbox]")].map((c) => [c.checked, c.disabled]),
  backdrop: view.querySelectorAll(".dialog-backdrop").length,
  remoteButton: Boolean(remoteButton),
  katex: view.querySelectorAll(".katex").length, katexStyled: view.querySelectorAll(".katex [style]").length,
  hljs: view.querySelectorAll("code .hljs-keyword").length,
  codeClass: view.querySelector("pre code")?.className || "",
  badLinks: [...view.querySelectorAll("a[href]")].map((a) => a.getAttribute("href")).filter((h) => !/^https?:/.test(h)),
  dialogInRealLayer: realDialogLayer.childElementCount, dialogInFake: fake.childElementCount,
  toastInRealLayer: realToastLayer.childElementCount,
});
</script></body></html>
"""


class _RecordingHandler(SimpleHTTPRequestHandler):
    """Serves the test folder and records every request for a /beacon/ URL (a remote resource)."""
    requested: list[str] = []

    def do_GET(self):
        if "/beacon/" in self.path:
            phase = "after" if "clicked" in self.headers.get("Cookie", "") else "before"
            self.requested.append(f"{phase}:{self.path.rsplit('/', 1)[1]}")
        super().do_GET()

    def log_message(self, *args):
        pass


@pytest.mark.skipif(CHROME is None, reason="Chrome/Chromium not installed")
def test_markdown_sanitizer_in_headless_chrome(tmp_path):
    (tmp_path / "interface").symlink_to(INTERFACE, target_is_directory=True)
    (tmp_path / "page.html").write_text(TEST_PAGE, encoding="utf-8")
    _RecordingHandler.requested = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_RecordingHandler, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/page.html"
        result = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                                 f"--user-data-dir={tmp_path / 'profile'}", "--virtual-time-budget=10000",
                                 "--dump-dom", url], capture_output=True, text=True, timeout=120)
    finally:
        server.shutdown()
    marker = '<pre id="result">'
    assert marker in result.stdout, result.stderr[-2000:]
    raw = result.stdout.split(marker, 1)[1].split("</pre>", 1)[0]
    import html
    out = json.loads(html.unescape(raw))
    # Zero-click: nothing remote was requested before the click; then only the image the user clicked
    assert out["beacons"] == [] and _RecordingHandler.requested == ["after:markdown"], _RecordingHandler.requested
    assert out["ids"] == 0 and out["names"] == 0 and out["styledOutsideKatex"] == 0
    assert out["forbidden"] == [] and out["loginButton"] is False
    assert out["checkboxes"] == [[True, True], [False, True]]
    assert out["backdrop"] == 0
    assert out["remoteButton"] is True
    assert out["katex"] >= 1 and out["katexStyled"] >= 1          # KaTeX markup (with its inline styles) intact
    assert out["hljs"] >= 1 and "language-python" in out["codeClass"]
    assert out["badLinks"] == []
    assert out["dialogInRealLayer"] == 1 and out["dialogInFake"] == 0
    assert out["toastInRealLayer"] == 1
