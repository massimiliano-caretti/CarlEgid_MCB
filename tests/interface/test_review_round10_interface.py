"""
Interface review, round 10 (web interface interface/):

  - node: the SSE reader handles CRLF / CR line ends (also split across chunks), several data lines, a last event
    without its blank line and a multi-byte character split across chunks;
  - node: a message written during the work that the engine could not queue is never sent to a chat opened
    meanwhile (it goes back to the input box);
  - node: files still to upload stop when another chat is opened (they would join that chat's message);
  - node: the context meter hides without a window size (no "NaN%");
  - node: the media player's executed-ids set stays bounded in memory;
  - headless Chrome: modal dialogs are named by their title, keep Tab inside, close once; an error toast is an
    alert; a text containing a formula placeholder word renders; an attachment without a name renders.
"""

from __future__ import annotations

import html
import http.client
import json
import shutil
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.interface.test_interface_hardening import CONTROLLER_HARNESS, INTERFACE, JS, needs_node, run_node

CHANGED_JS = ["api/engine_client.js", "chat_controller.js", "main.js", "utils/dom.js", "utils/markdown.js",
              "components/dialog.js", "components/toast.js", "components/composer.js", "components/turn_views.js",
              "components/chat_view.js", "components/preview_renderer.js", "components/media_player.js",
              "components/code_canvas.js", "components/library_panel.js", "components/memory_panel.js",
              "components/settings_panel.js", "components/record_mode.js", "components/news_sources_settings.js",
              "components/permission_dialog.js", "components/documents_panel.js", "components/activity_panel.js",
              "components/voice_input.js", "components/voice_output.js"]


@needs_node
@pytest.mark.parametrize("name", CHANGED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_event_stream_reader_handles_line_ends_split_chunks_and_a_last_event():
    out = run_node("""
globalThis.localStorage = { getItem: () => null, setItem() {} };
const { EngineClient } = await import("__JS__/api/engine_client.js");
const encoder = new TextEncoder();
const euro = encoder.encode('data: {"t":"€"}\\n\\n');            // the 3-byte character split below
const chunks = [encoder.encode('data: {"a":1}\\r'), encoder.encode('\\n\\r\\n'),       // CRLF split across two chunks
  encoder.encode(': comment\\nevent: x\\ndata: {"b":\\ndata: 2}\\n\\n'),               // two data lines, one event
  euro.slice(0, 11), euro.slice(11),
  encoder.encode('data:{"c":3}')];                                                    // no space, no blank line
const body = new ReadableStream({ start(controller) { chunks.forEach((c) => controller.enqueue(c)); controller.close(); } });
const events = [];
await new EngineClient("http://x").readEventStream(new Response(body), (event) => events.push(event));
console.log(JSON.stringify(events));
""")
    assert out == [{"a": 1}, {"b": 2}, {"t": "€"}, {"c": 3}]


@needs_node
def test_undelivered_interjection_never_goes_to_a_chat_opened_meanwhile():
    out = run_node(CONTROLLER_HARNESS + """
const sent = [];
const restored = [];
composer.setText = (text) => restored.push(text);
// showToast needs a minimal DOM: an element factory and the toast layer
document.createElement = () => ({ setAttribute() {}, append() {}, remove() {}, addEventListener() {} });
document.getElementById = (id) => (id === "toast-layer" ? { append() {} } : null);
appState.set({ currentConversationId: "A", busy: true });
const queued = deferred();
client.interject = () => queued.p;
controller.send = async (message) => { sent.push(message.text); };
const writing = controller.interject("hello", []);
await tick();
appState.set({ currentConversationId: "B", busy: false });     // the user opened chat B, the turn of A was let go
queued.resolve({ queued: false });
await writing;
console.log(JSON.stringify({ sent, restored }));
""")
    assert out == {"sent": [], "restored": ["hello"]}


@needs_node
def test_undelivered_interjection_is_sent_after_the_turn_in_the_same_chat():
    out = run_node(CONTROLLER_HARNESS + """
const sent = [];
appState.set({ currentConversationId: "A", busy: true });
client.interject = async () => ({ queued: false });
controller.send = async (message) => { sent.push(message.text); };
const writing = controller.interject("hello", []);
await tick();
appState.set({ busy: false });
await writing;
console.log(JSON.stringify({ sent }));
""")
    assert out == {"sent": ["hello"]}


@needs_node
def test_uploads_stop_when_another_chat_is_opened():
    out = run_node("""
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.document = { getElementById: () => null };
globalThis.URL.createObjectURL = () => "blob:x";
globalThis.URL.revokeObjectURL = () => {};
const { Composer } = await import("__JS__/components/composer.js");
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ currentConversationId: "A" });
const uploads = [];
const composer = Object.create(Composer.prototype);
Object.assign(composer, { attachments: [], cards: [], renderAttachments() {},
  handlers: { ensureConversation: async () => "A",
    client: { uploadFile: async (id, file) => { uploads.push([id, file.name]); appState.set({ currentConversationId: "B" });
      composer.attachments = []; return { id: file.name }; } } } });
await composer.addFiles([{ name: "one.txt", type: "text/plain" }, { name: "two.txt", type: "text/plain" }]);
console.log(JSON.stringify({ uploads, attachments: composer.attachments.length }));
""")
    assert out == {"uploads": [["A", "one.txt"]], "attachments": 0}


@needs_node
def test_context_meter_stays_with_an_empty_bar_without_a_window_size():
    out = run_node(CONTROLLER_HARNESS + """
const pct = { textContent: "" };
const vars = {};
const meter = { hidden: false, title: "", classList: { toggle() {} }, style: { setProperty: (k, v) => { vars[k] = v; } },
  querySelector: (sel) => (sel === ".context-pct" ? pct : null) };
composer.contextMeter = meter;
controller.updateContextMeter({ used: 0, window: 0 });
const hiddenWithout = meter.hidden;
controller.updateContextMeter({ used: 50, window: 100 });
console.log(JSON.stringify({ hiddenWithout, hiddenWith: meter.hidden, width: `${vars["--pct"]}%`, text: pct.textContent }));
""")
    # always in the row (the owner, 2026-11-16, evening): an empty bar until a window size is known
    assert out == {"hiddenWithout": False, "hiddenWith": False, "width": "50%", "text": "50%"}   # a ring, only its percentage


@needs_node
def test_media_player_executed_ids_stay_bounded_in_memory():
    out = run_node("""
const store = {};
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
const { MediaPlayer } = await import("__JS__/components/media_player.js");
const player = new MediaPlayer({ client: {} });
for (let i = 0; i < 1000; i += 1) player.seen(`id-${i}`);
console.log(JSON.stringify({ size: player.handled.size, newest: player.seen("id-999"), oldest: player.seen("id-0") }));
""")
    assert out["size"] == 200
    assert out["newest"] is True and out["oldest"] is False


@needs_node
def test_streamed_reading_skips_a_code_fence_split_across_tokens():
    out = run_node("""
globalThis.localStorage = { getItem: () => null, setItem() {} };
const { VoiceOutput } = await import("__JS__/components/voice_output.js");
const spoken = [];
const voice = new VoiceOutput({ synthesize: async (text) => { spoken.push(text); return null; } }, () => "v");
voice.beginStream();
// The fence arrives as "``" + "`": a long code line ends a "sentence" inside the block
for (const token of ["Here is the code you asked for, in Python:\\n", "``", "`python\\nprint('a secret value that is long enough')\\n",
  "x = 1\\n``", "`\\n", "And this is the end of the answer."]) voice.pushText(token);
await voice.endStream();
console.log(JSON.stringify({ spoken }));
""")
    assert not any("secret" in text or "`" in text for text in out["spoken"]), out
    assert any("end of the answer" in text for text in out["spoken"])


@needs_node
def test_microphone_is_released_when_the_level_monitor_cannot_start():
    out = run_node("""
globalThis.localStorage = { getItem: () => null, setItem() {} };
let tracksStopped = 0;
let recorderStopped = 0;
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop() { tracksStopped += 1; } }] }) } };
globalThis.window = globalThis;
globalThis.MediaRecorder = class { constructor() { this.state = "inactive"; this.mimeType = ""; }
  static isTypeSupported() { return true; } addEventListener() {} start() { this.state = "recording"; }
  stop() { this.state = "inactive"; recorderStopped += 1; } };
globalThis.AudioContext = class { constructor() { throw new Error("no audio"); } };
const { VoiceInput } = await import("__JS__/components/voice_input.js");
const input = new VoiceInput({});
let error = null;
try { await input.listen({ autoStop: true }); } catch (e) { error = e.message; }
console.log(JSON.stringify({ error, tracksStopped, recorderStopped, recording: input.recording }));
""")
    assert out == {"error": "no audio", "tracksStopped": 1, "recorderStopped": 1, "recording": False}


@needs_node
def test_translation_ignores_object_prototype_names():
    out = run_node("""
const { t } = await import("__JS__/i18n/index.js");
console.log(JSON.stringify({ word: t("constructor"), placeholder: t("Value: {toString}", { other: 1 }),
  filled: t("Hello {name}!", { name: "Anna" }) }));
""")
    assert out == {"word": "constructor", "placeholder": "Value: {toString}", "filled": "Hello Anna!"}


@needs_node
def test_service_worker_never_caches_a_url_with_a_query():
    worker = (INTERFACE / "service-worker.js").as_posix()
    out = run_node("""
import { readFileSync } from "node:fs";
const handlers = {};
const stored = [];
const cache = { put: async (request) => { stored.push(new URL(request.url).pathname + new URL(request.url).search); },
  match: async () => null, keys: async () => [], delete: async () => true };
globalThis.self = { location: { origin: "http://127.0.0.1:8781" }, addEventListener: (name, fn) => { handlers[name] = fn; },
  clients: { claim() {} } };
globalThis.caches = { open: async () => cache, keys: async () => [] };
globalThis.fetch = async () => ({ ok: true, clone() { return this; } });
new Function(readFileSync("__WORKER__", "utf-8"))();
for (const path of ["/js/main.js", "/?code=SECRET&state=s", "/vendor/marked.min.js?v=abc"]) {
  let done;
  handlers.fetch({ request: { url: `http://127.0.0.1:8781${path}`, method: "GET", mode: "cors" }, respondWith: (p) => { done = p; } });
  await done;
}
console.log(JSON.stringify({ stored }));
""".replace("__WORKER__", worker))
    assert out == {"stored": ["/js/main.js", "/vendor/marked.min.js?v=abc"]}


@needs_node
def test_service_worker_leaves_forwarded_engine_calls_alone():
    """single_address forwards /api/ and /a/ at the page's address: the worker never answers them (live 2026-12-13:
    an artifact's event stream read on by cache.put after its page closed held a connection each, and the seventh
    artifact opened hung)."""
    worker = (INTERFACE / "service-worker.js").as_posix()
    out = run_node("""
import { readFileSync } from "node:fs";
const handlers = {};
globalThis.self = { location: { origin: "http://127.0.0.1:8781" }, addEventListener: (name, fn) => { handlers[name] = fn; },
  clients: { claim() {} } };
globalThis.caches = { open: async () => ({ match: async () => null, put: async () => {}, keys: async () => [] }),
  keys: async () => [] };
globalThis.fetch = async () => ({ ok: false });
new Function(readFileSync("__WORKER__", "utf-8"))();
const answered = [];
for (const path of ["/api/artifacts/abc/live", "/api/conversations", "/a/abc/@key/", "/a/_run/runner.html", "/js/main.js"]) {
  handlers.fetch({ request: { url: `http://127.0.0.1:8781${path}`, method: "GET", mode: "cors" },
    respondWith: () => { answered.push(path); } });
}
console.log(JSON.stringify({ answered }));
""".replace("__WORKER__", worker))
    assert out == {"answered": ["/js/main.js"]}


# --------------------------------------------------------------------------- #
# Headless Chrome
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
<button id="outside">outside</button>
<div id="toolbar"></div>
<main id="chat"></main>
<div class="dialog-layer" id="dialog-layer"></div>
<div class="toast-layer" id="toast-layer"></div>
<pre id="result"></pre>
<script type="module">
const { renderMarkdown } = await import("./interface/js/utils/markdown.js");
const { openDialog } = await import("./interface/js/components/dialog.js");
const { showToast } = await import("./interface/js/components/toast.js");
const { renderAttachment } = await import("./interface/js/components/turn_views.js");
const { PermissionDialog } = await import("./interface/js/components/permission_dialog.js");
const { ActivityPanel } = await import("./interface/js/components/activity_panel.js");
const out = {};
// A dialog: named by its title, Tab wraps inside it, closing twice runs onClose once
let closes = 0;
const dialog = openDialog({ title: "Permission", onClose: () => { closes += 1; } });
const first = document.createElement("input");
dialog.body.append(first);
const last = document.createElement("button");
last.textContent = "OK";
dialog.footer.append(last);
await new Promise((r) => setTimeout(r, 20));
const labelledBy = dialog.dialog.getAttribute("aria-labelledby");
out.named = document.getElementById(labelledBy)?.textContent === "Permission";
last.focus();
document.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
out.wrapForward = document.activeElement !== last && dialog.dialog.contains(document.activeElement);
dialog.dialog.querySelector(".dialog-header button").focus();      // the first stop: the close button
document.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true, cancelable: true }));
out.wrapBackward = document.activeElement === last;
document.getElementById("outside").focus();
document.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
out.pulledBack = dialog.dialog.contains(document.activeElement);
dialog.close();
dialog.close();
out.closes = closes;
// Toasts
showToast("plain");
showToast("broken", { error: true });
out.toastRoles = [...document.getElementById("toast-layer").children].map((n) => n.getAttribute("role"));
// A placeholder-like word with a real formula: rendered, nothing thrown
try {
  const view = renderMarkdown("Formula $x^2$ and the word KATEXPH7KATEXPH");
  out.placeholder = view.textContent.includes("KATEXPH7KATEXPH");
} catch (error) { out.placeholder = String(error); }
// An attachment of an unknown kind without a name
try {
  const client = { fileUrl: () => "/api/files/x", withToken: (u) => u, url: (u) => u };
  out.unnamed = renderAttachment({ kind: "something_new", url: "/api/files/x" }, client, () => {}) instanceof Node;
} catch (error) { out.unnamed = String(error); }
// The same permission request twice (a replayed stream): one dialog, closed by its resolution
const layer = document.getElementById("dialog-layer");
const permissions = new PermissionDialog({ resolvePermission: async () => {} });
const request = { request_id: "r1", tool: "run_shell", summary: "ls" };
permissions.show(request);
permissions.show(request);
out.permissionDialogs = layer.childElementCount;
permissions.dismiss("r1");
out.permissionAfterDismiss = layer.childElementCount;
// The activity panel opened twice: one dialog (the first one closes with its refresh timer)
const activity = new ActivityPanel({ notifications: async () => [], jobs: async () => [] }, () => {});
activity.open();
activity.open();
out.activityDialogs = layer.childElementCount;
[...layer.children].forEach((node) => node.remove());
// Record mode closed while the browser asks for the microphone: the microphone is released, nothing records
const { openRecordMode } = await import("./interface/js/components/record_mode.js");
let grant;
let tracksStopped = 0;
let recorders = 0;
const recordRequests = [];
navigator.mediaDevices.getUserMedia = () => new Promise((resolve) => { grant = resolve; });
window.MediaRecorder = class { constructor() { recorders += 1; } static isTypeSupported() { return true; } };
openRecordMode({ client: { request: async (path) => { recordRequests.push(path); return { id: "r" }; } },
  ensureConversation: async () => "c1", onOpenPreview: () => {} });
const recordDialog = layer.lastElementChild;
const consent = recordDialog.querySelector("input[type=checkbox]");
consent.checked = true;
consent.dispatchEvent(new Event("change"));
recordDialog.querySelector(".dialog-footer .button.primary").click();
await new Promise((r) => setTimeout(r, 20));
recordDialog.querySelector(".dialog-header button").click();          // closed during the permission prompt
grant({ getTracks: () => [{ stop() { tracksStopped += 1; } }] });
await new Promise((r) => setTimeout(r, 20));
out.record = { tracksStopped, recorders, recordRequests };
document.getElementById("result").textContent = JSON.stringify(out);
</script></body></html>
"""


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.mark.skipif(CHROME is None, reason="Chrome/Chromium not installed")
def test_dialogs_toasts_and_renderers_in_headless_chrome(tmp_path):
    (tmp_path / "interface").symlink_to(INTERFACE, target_is_directory=True)
    (tmp_path / "page.html").write_text(TEST_PAGE, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(tmp_path)))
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
    out = json.loads(html.unescape(result.stdout.split(marker, 1)[1].split("</pre>", 1)[0]))
    assert out["named"] is True
    assert out["wrapForward"] is True and out["wrapBackward"] is True and out["pulledBack"] is True
    assert out["closes"] == 1
    assert out["toastRoles"] == [None, "alert"]
    assert out["placeholder"] is True
    assert out["unnamed"] is True
    assert out["permissionDialogs"] == 1 and out["permissionAfterDismiss"] == 0
    assert out["activityDialogs"] == 1
    assert out["record"] == {"tracksStopped": 1, "recorders": 0, "recordRequests": []}


# --------------------------------------------------------------------------- #
# Interface server: security headers
# --------------------------------------------------------------------------- #

def test_interface_server_forbids_framing_and_sniffing():
    sys.path.insert(0, str(INTERFACE))
    import serve_interface

    handler = partial(serve_interface.InterfaceRequestHandler, engine_port=8780, scheme="http")
    server = serve_interface.InterfaceServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        for path in ("/", "/js/main.js", "/runtime-config.json"):
            connection.request("GET", path)
            response = connection.getresponse()
            response.read()
            assert response.status == 200, path
            assert response.getheader("X-Frame-Options") == "DENY", path
            assert "frame-ancestors 'none'" in response.getheader("Content-Security-Policy"), path
            assert response.getheader("X-Content-Type-Options") == "nosniff", path
            assert response.getheader("Referrer-Policy") == "same-origin", path
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
