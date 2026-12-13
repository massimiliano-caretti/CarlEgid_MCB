"""
The interface's artifact bridge (interface/js/components/artifact_bridge.js) and the page's window.carlegid
(engine/assistant/artifacts/runtime/bridge.py), run together in node:
  - a message from another frame, another origin, without the nonce, or naming an unknown method is never answered;
  - a page call goes to the runtime route with the share token, its answer back to the page; an undeclared capability
    is refused before the engine is called; after the frame navigated (a second load) nothing is answered;
  - the viewer's event opens the frame again with a nonce and gives the viewer the comments panel;
  - the page's uncaught error and unhandled rejection reach the viewer as an "error" notice (never answered, checked
    like a call, at most a few per load), which the panel shows as its error bar.
"""

from __future__ import annotations

import json

from engine.assistant.artifacts.runtime.bridge import BRIDGE_SOURCE, MAX_ERROR_NOTICES, NOTICES
from tests.interface.test_terminal_panel import needs_node, run_node

SETUP = r"""
const bridgeModule = await import("__JS__/components/artifact_bridge.js");
const { ArtifactBridge, acceptable, withNonce, installArtifactRuntime, VIEWER_EVENT } = bridgeModule;
const requests = [];
const client = { async request(path, options = {}) {
  requests.push({ path, method: options.method || "GET", body: options.body, headers: options.headers });
  if (path.endsWith("/capabilities")) return { artifact_id: "art1", declared: ["db"], ask_permission: "unset",
    viewer: { user_id: "u1", display_name: "Ada", is_owner: true } };
  if (path.includes("/db/")) return { collection: "votes", id: "v1", data: options.body && options.body.data, version: 1 };
  throw Object.assign(new Error("unexpected"), { status: 500 });
} };
const frameWindow = { posted: [], postMessage(message, target) { this.posted.push({ message, target }); } };
const frame = { contentWindow: frameWindow, src: "", listeners: {}, addEventListener(name, handler) { this.listeners[name] = handler; },
  removeEventListener() {} };
const bridge = new ArtifactBridge({ frame, artifactId: "art1", client, shareToken: "tok-1" });
const src = bridge.frameSource("/a/art1/?v=2#section");
const nonce = bridge.nonce;
const message = (data, extra = {}) => ({ source: frameWindow, origin: "null", data: { carlegid: 1, nonce, id: 1, method: "db.list", params: {}, ...data }, ...extra });
"""


@needs_node
def test_only_the_viewers_frame_with_the_nonce_is_answered():
    out = run_node(SETUP + r"""
const other = { postMessage() {} };
const checks = {
  good: acceptable(message({}), frameWindow, "null", nonce),
  otherFrame: acceptable(message({}, { source: other }), frameWindow, "null", nonce),
  otherOrigin: acceptable(message({}, { origin: "https://evil.example" }), frameWindow, "null", nonce),
  noNonce: acceptable(message({ nonce: "" }), frameWindow, "null", nonce),
  wrongNonce: acceptable(message({ nonce: nonce.slice(0, -1) + (nonce.endsWith("A") ? "B" : "A") }), frameWindow, "null", nonce),
  unknownMethod: acceptable(message({ method: "shell.run" }), frameWindow, "null", nonce),
  inherited: acceptable(message({ method: "toString" }), frameWindow, "null", nonce),
  badId: acceptable(message({ id: 0 }), frameWindow, "null", nonce),
  arrayParams: acceptable(message({ params: [] }), frameWindow, "null", nonce),
  oldProtocol: acceptable(message({ carlegid: 2 }), frameWindow, "null", nonce),
  emptyBridgeNonce: acceptable(message({ nonce: "" }), frameWindow, "null", ""),
};
await bridge.handle(message({}, { source: other }));
await bridge.handle(message({}, { origin: "https://evil.example" }));
console.log(JSON.stringify({ checks, src, nonceLength: nonce.length, posted: frameWindow.posted.length,
  requests: requests.length, keepsFragment: withNonce("/a/x/#carlegid-bridge=old&top", "new") }));
""")
    assert out["checks"] == {"good": True, "otherFrame": False, "otherOrigin": False, "noNonce": False,
                             "wrongNonce": False, "unknownMethod": False, "inherited": False, "badId": False,
                             "arrayParams": False, "oldProtocol": False, "emptyBridgeNonce": False}
    assert out["src"].startswith("/a/art1/?v=2#carlegid-bridge=") and out["src"].endswith("&section")
    assert out["nonceLength"] == 32 and out["posted"] == 0 and out["requests"] == 0
    assert out["keepsFragment"] == "/a/x/#carlegid-bridge=new&top"


@needs_node
def test_the_page_calls_through_the_bridge_and_navigation_stops_it():
    page = json.dumps(BRIDGE_SOURCE)
    out = run_node(SETUP + f"const PAGE_SOURCE = {page};\n" + r"""
// The page: its own window, whose parent is the interface; the interface's answers reach its listener
let pageListener = null;
const parentWindow = { postMessage(data, target) {
  bridge.handle({ source: frameWindow, origin: "null", data });
} };
const pageWindow = { parent: parentWindow, addEventListener(name, handler) { if (name === "message") pageListener = handler; } };
frameWindow.postMessage = (data, target) => { frameWindow.posted.push({ message: data, target });
  pageListener({ source: parentWindow, data }); };
const pageLocation = { hash: new URL(src, "http://x").hash, pathname: "/a/art1/", search: "?v=2" };
const replaced = [];
const pageHistory = { replaceState(state, title, url) { replaced.push(url); } };
new Function("window", "location", "history", PAGE_SOURCE)(pageWindow, pageLocation, pageHistory);
const api = pageWindow.carlegid;
const written = await api.db.collection("votes").set("v1", { choice: "tea" }, { ifVersion: 0 });
const shorthand = await api.db.list("votes").catch((error) => error.message);
let refused = null;
try { await api.storage.get("tab"); } catch (error) { refused = { status: error.status, message: error.message }; }
const before = requests.length;
bridge.onLoad(); bridge.onLoad();                                 // the frame navigated
const afterNavigation = await Promise.race([api.db.collection("votes").get("v1").then(() => "answered"),
  new Promise((resolve) => setTimeout(() => resolve("ignored"), 200))]);
console.log(JSON.stringify({ written, shorthand, refused, replaced, frozen: Object.isFrozen(api),
  put: requests.find((r) => r.method === "PUT"), targets: [...new Set(frameWindow.posted.map((p) => p.target))],
  newRequests: requests.length - before, afterNavigation }));
process.exit(0);
""")
    assert out["written"]["data"] == {"choice": "tea"} and out["frozen"] is True
    assert out["put"]["path"] == "/api/artifacts/art1/runtime/db/votes/v1"
    assert out["put"]["body"] == {"data": {"choice": "tea"}, "if_version": 0}
    assert out["put"]["headers"] == {"X-CarlEgid-Share": "tok-1"}
    assert out["refused"]["status"] == 403 and "storage" in out["refused"]["message"]
    assert out["replaced"] == ["/a/art1/?v=2#section"]                  # the nonce left the page's address
    assert out["targets"] == ["*"] and out["newRequests"] == 0 and out["afterNavigation"] == "ignored"


@needs_node
def test_the_viewer_event_attaches_the_bridge_and_the_comments_panel():
    out = run_node(SETUP + r"""
const listeners = {};
const target = { addEventListener(name, handler) { listeners[name] = handler; }, removeEventListener() {} };
globalThis.window.addEventListener = () => {};
globalThis.window.removeEventListener = () => {};
const stop = installArtifactRuntime(target);
const viewerFrame = { contentWindow: {}, src: "/a/art9/", addEventListener() {}, removeEventListener() {} };
let renderer = null;
listeners[VIEWER_EVENT]({ detail: { client, artifact: { id: "art9", title: "Poll" }, frame: viewerFrame,
  currentFrame: () => viewerFrame, slot: null, setCommentsPanel: (given) => { renderer = given; } } });
stop();
console.log(JSON.stringify({ src: viewerFrame.src, renderer: typeof renderer }));
""")
    assert out["src"].startswith("/a/art9/#carlegid-bridge=") and out["renderer"] == "function"


@needs_node
def test_the_pages_errors_reach_the_viewer_as_notices():
    page = json.dumps(BRIDGE_SOURCE)
    out = run_node(SETUP + f"const PAGE_SOURCE = {page};\n" + r"""
const notices = [];
const watched = new ArtifactBridge({ frame, artifactId: "art1", client, onNotice: (method, params) => notices.push({ method, ...params }) });
const address = watched.frameSource("/a/art1/");
const pageListeners = {};
const parentWindow = { postMessage(data) { watched.handle({ source: frameWindow, origin: "null", data }); } };
const pageWindow = { parent: parentWindow, addEventListener(name, handler) { pageListeners[name] = handler; } };
new Function("window", "location", "history", PAGE_SOURCE)(pageWindow,
  { hash: new URL(address, "http://x").hash, pathname: "/a/art1/", search: "" }, { replaceState() {} });
const failure = new TypeError("x.map is not a function");
failure.stack = "TypeError: x.map is not a function\n    at draw (index.html:9:3)";
pageListeners.error({ target: pageWindow, error: failure, message: "Uncaught TypeError: x.map is not a function", filename: "index.html", lineno: 9, colno: 3 });
pageListeners.error({ target: { tagName: "IMG" }, message: "" });             // a picture that did not load: no notice
pageListeners.unhandledrejection({ reason: new Error("fetch refused") });
for (let i = 0; i < 10; i += 1) pageListeners.error({ target: pageWindow, message: `again ${i}` });
await new Promise((resolve) => setTimeout(resolve, 10));
const forged = acceptable(message({ method: "error", nonce: "x".repeat(32) }), frameWindow, "null", watched.nonce);
const answered = frameWindow.posted.length;
console.log(JSON.stringify({ notices, forged, answered, accepted: acceptable(message({ method: "error" }), frameWindow, "null", nonce),
  notices_table: bridgeModule.NOTICES }));
""")
    first, second = out["notices"][:2]
    assert first["method"] == "error" and "x.map is not a function" in first["message"] and "at draw" in first["message"]
    assert first["where"] == "index.html:9:3"
    assert second["message"].startswith("Error: fetch refused") or "fetch refused" in second["message"]
    assert len(out["notices"]) == MAX_ERROR_NOTICES                    # the page sends a few per load, then stops
    assert out["forged"] is False and out["accepted"] is True and out["answered"] == 0   # a notice is never answered
    assert out["notices_table"] == NOTICES


@needs_node
def test_a_selection_reaches_the_viewer_checked_and_cut():
    page = json.dumps(BRIDGE_SOURCE)
    out = run_node(SETUP + f"const PAGE_SOURCE = {page};\n" + r"""
const notices = [];
const watched = new ArtifactBridge({ frame, artifactId: "art1", client, onNotice: (method, params) => notices.push({ method, ...params }) });
const address = watched.frameSource("/a/art1/");
const parentWindow = { postMessage(data) { watched.handle({ source: frameWindow, origin: "null", data }); } };
const pageWindow = { parent: parentWindow, addEventListener() {} };
const replaced = [];
new Function("window", "location", "history", PAGE_SOURCE)(pageWindow,
  { hash: new URL(address, "http://x").hash, pathname: "/a/art1/", search: "" }, { replaceState(a, b, url) { replaced.push(url); } });
const api = pageWindow.carlegid;
const sent = [api.selection("  the chosen words  ", { selector: "body > p:nth-of-type(2)", offset: 4.7, html: "<b>x</b>" }),
  api.selection("   "), api.selection("too soon")];
await new Promise((resolve) => setTimeout(resolve, 350));
sent.push(api.selection("x".repeat(5000)));
// the interface side alone: a forged long text, markup in the anchor, a wrong offset
watched.handle(message({ method: "selection", nonce: watched.nonce, params: { text: "y".repeat(3000), anchor: { selector: 7, offset: -1 } } }));
await new Promise((resolve) => setTimeout(resolve, 10));
console.log(JSON.stringify({ sent, notices: notices.map((n) => ({ method: n.method, length: n.text.length, text: n.text.slice(0, 20), anchor: n.anchor })),
  label: api.askLabel, replaced, answered: frameWindow.posted.length,
  connectorMethod: bridgeModule.METHODS["connectors.call"], selectionNotice: "selection" in bridgeModule.NOTICES }));
""")
    assert out["sent"] == [True, False, False, True]          # empty: nothing; within 300 ms of the last: dropped
    first, second, forged = out["notices"]
    assert first == {"method": "selection", "length": 16, "text": "the chosen words",
                     "anchor": {"selector": "body > p:nth-of-type(2)", "offset": 4}}
    assert second["length"] == 2000 and forged["length"] == 2000 and forged["anchor"] == {}
    assert out["label"] == "Ask CarlEgid" and out["replaced"] == ["/a/art1/"]      # the label left the address too
    assert out["answered"] == 0 and out["connectorMethod"] == "connectors" and out["selectionNotice"] is True


@needs_node
def test_a_connector_call_asks_the_owner_once_then_reads():
    out = run_node(SETUP + r"""
const calls = [];
let decided = false;
const owner = { async request(path, options = {}) {
  calls.push([options.method || "GET", path, options.body || null]);
  if (path.endsWith("/capabilities")) return { artifact_id: "art1", declared: ["connectors"], ask_permission: "unset",
    viewer: { user_id: "u1", display_name: "Ada", is_owner: true } };
  if (path.endsWith("/runtime/connectors")) return { artifact_id: "art1", connectors: [{ name: "todoist", label: "Todoist",
    available: true, allowed: decided ? "allowed" : "unset", shared: "unset", operations: ["tasks"] }] };
  if (path.includes("/permissions/connectors/")) { decided = true; return { capability: "connector:todoist", state: "allowed", shared: "unset" }; }
  if (path.endsWith("/connectors/call")) return { connector: "todoist", operation: "tasks", untrusted: true, truncated: false, data: [1] };
  throw new Error("unexpected " + path);
} };
let asked = 0;
const connected = new ArtifactBridge({ frame, artifactId: "art1", client: owner, confirmConnector: async () => { asked += 1; return true; } });
connected.frameSource("/a/art1/");
const first = await connected.dispatch("connectors.call", { connector: "Todoist", operation: "tasks", args: { limit: 2 } });
const second = await connected.dispatch("connectors.call", { connector: "todoist", operation: "tasks", args: [1, 2] });
console.log(JSON.stringify({ first, asked, calls, second }));
""")
    assert out["first"]["untrusted"] is True and out["asked"] == 1
    posts = [call for call in out["calls"] if call[1].endswith("/connectors/call")]
    assert posts[0][2] == {"connector": "todoist", "operation": "tasks", "args": {"limit": 2}}
    assert posts[1][2]["args"] == {}                            # an array is never sent as arguments
    assert ["PUT", "/api/artifacts/art1/runtime/permissions/connectors/todoist", {"allowed": True}] in out["calls"]


@needs_node
def test_the_quick_actions_of_a_selection_reach_the_viewer():
    page = json.dumps(BRIDGE_SOURCE)
    out = run_node(SETUP + f"const PAGE_SOURCE = {page};\n" + r"""
const notices = [];
const watched = new ArtifactBridge({ frame, artifactId: "art1", client, onNotice: (method, params) => notices.push(params) });
const address = watched.frameSource("/a/art1/#top");
const parentWindow = { postMessage(data) { watched.handle({ source: frameWindow, origin: "null", data }); } };
const pageWindow = { parent: parentWindow, addEventListener() {} };
const replaced = [];
new Function("window", "location", "history", PAGE_SOURCE)(pageWindow,
  { hash: new URL(address, "http://x").hash, pathname: "/a/art1/", search: "" }, { replaceState(a, b, url) { replaced.push(url); } });
const api = pageWindow.carlegid;
const actions = api.askActions;
api.selection("first words", {}, "improve");
await new Promise((resolve) => setTimeout(resolve, 350));
api.selection("second words", {}, "drop table");
watched.handle(message({ method: "selection", nonce: watched.nonce, params: { text: "forged", action: "shorten" } }));
await new Promise((resolve) => setTimeout(resolve, 10));
console.log(JSON.stringify({ actions, replaced, notices: notices.map((n) => [n.text, n.action]),
  bare: withNonce("/a/x/", "n", "Ask", ["a", "b"]), full: withNonce("/a/x/", "n", "Ask", ["I|x", "E", "S", "T", "A"]) }));
""")
    assert [item["action"] for item in out["actions"]] == ["improve", "explain", "shorten", "translate", "ask"]
    assert [item["label"] for item in out["actions"]] == ["Improve", "Explain", "Shorten", "Translate", "Ask…"]
    assert out["replaced"] == ["/a/art1/#top"]                      # the labels left the address, the page's kept
    assert out["notices"] == [["first words", "improve"], ["second words", "ask"], ["forged", "shorten"]]
    assert "carlegid-actions" not in out["bare"]                       # not the five labels: none sent
    assert out["full"].endswith("carlegid-actions=I%20x%7CE%7CS%7CT%7CA")


@needs_node
def test_the_owners_never_and_the_shared_write_warning():
    out = run_node(SETUP + r"""
const calls = [];
let owner = false;
const viewer = { async request(path, options = {}) {
  calls.push([options.method || "GET", path]);
  if (path.endsWith("/capabilities")) return { artifact_id: "art9", declared: ["db", "ask", "connectors"], ask_permission: "unset",
    viewer: { user_id: "u2", display_name: "Bo", is_owner: owner }, policy: { ask: "never", connectors: "never" } };
  if (path.includes("/db/")) return { id: "v1", version: 1 };
  throw new Error("unexpected " + path);
} };
let warned = 0, answer = false, askedOwner = 0;
const make = () => { const made = new ArtifactBridge({ frame, artifactId: "art9", client: viewer, confirmAsk: async () => { askedOwner += 1; return true; },
  confirmConnector: async () => { askedOwner += 1; return true; }, confirmShared: async () => { warned += 1; return answer; } });
  made.frameSource("/a/art9/"); return made; };
const warning = make();
const outcome = async (method, params) => { try { await warning.dispatch(method, params); return "ok"; } catch (error) { return error.status + " " + error.message; } };
const refusedWrite = await outcome("db.set", { collection: "votes", id: "v1", data: { x: 1 } });
answer = true;
const firstWrite = await outcome("db.update", { collection: "votes", id: "v1", data: { x: 2 } });
const secondWrite = await outcome("db.delete", { collection: "votes", id: "v1" });
const read = await outcome("db.get", { collection: "votes", id: "v1" });
const again = make();
const otherFrame = await (async () => { try { await again.dispatch("db.set", { collection: "votes", id: "v2", data: {} }); return "ok"; } catch (e) { return e.message; } })();
const ask = await outcome("ask", { question: "hi" });
const connector = await outcome("connectors.call", { connector: "todoist", operation: "tasks" });
owner = true;
const mine = make();
const ownerWrite = await (async () => { await mine.dispatch("db.set", { collection: "votes", id: "v3", data: {} }); return "ok"; })();
console.log(JSON.stringify({ refusedWrite, firstWrite, secondWrite, read, otherFrame, warned, ask, connector, askedOwner, ownerWrite,
  writes: calls.filter((c) => c[0] !== "GET").length }));
""")
    assert out["refusedWrite"].startswith("403 Not written") and out["firstWrite"] == "ok" and out["secondWrite"] == "ok"
    assert out["read"] == "ok" and out["otherFrame"] == "ok" and out["warned"] == 2     # once per artifact, then kept
    assert out["ask"] == "403 Applices asking CarlEgid are turned off in Settings > Applices"
    assert out["connector"] == "403 Applices reading connectors are turned off in Settings > Applices"
    assert out["askedOwner"] == 0 and out["ownerWrite"] == "ok"
    assert out["writes"] == 4                                     # update, delete, the second frame's, the owner's
