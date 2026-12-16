"""
A code AppliCE's own Run on the interface's side (interface/js/components/artifact_page_run.js), in node, with a
stand-in for the runner frame (bridge.browserRunner) that answers as runner.js does:
  - only a code AppliCE, only with Run on, only right after a click (the browser's user activation), only Python and
    JavaScript, Python only with the local Pyodide: anything else is refused and no runner is made;
  - run.state says what the page may offer; run.start posts the snippet with the settings' limits and the runner's
    messages go to the page checked (its run id, the text cut, a picture only as base64 PNG, unknown types dropped);
  - run.stop asks the runner, and drops it when it does not answer; a page that went takes its runner with it;
  - the page's bridge (bridge.py) offers carlegid.run, frozen, and receives its "run" events with the nonce.
"""

from __future__ import annotations

import json

from engine.assistant.artifacts.runtime import bridge
from tests.interface.test_artifact_bridge import SETUP as BRIDGE_SETUP
from tests.interface.test_terminal_panel import needs_node, run_node

SETUP = r"""
const { runCall } = await import("__JS__/components/artifact_page_run.js");
const { appState } = await import("__JS__/state/app_state.js");
const configure = (run) => appState.set({ config: { artifact_run: run } });
const settle = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
const make = (kind = "code", clicked = true, answering = true) => {
  const record = { events: [], posted: [], started: 0, destroyed: 0 };
  let deliver = null;
  const runner = {
    async start(onMessage) { deliver = onMessage; record.started += 1; return { python: true }; },
    post(message) {
      record.posted.push(message);
      if (message.type === "stop") { if (answering) setTimeout(() => deliver({ type: "stopped" }), 5); return; }
      if (message.code === "forever") return;
      const replies = [{ type: "status", text: "running" }, { type: "stdout", text: "x".repeat(1100000) },
        { type: "stdout", text: "more" }, { type: "image", png: "iVBORw0KGgo=" }, { type: "image", png: "<svg>" },
        { type: "display", data: {} }, { type: "done", ms: 12 }];
      replies.forEach((reply, at) => setTimeout(() => deliver(reply), 3 * (at + 1)));
    },
    destroy() { record.destroyed += 1; },
  };
  const bridge = { nonce: "page1", frame: { isConnected: true }, browserRunner: () => runner,
    userActivated: () => clicked, command(event, data) { record.events.push([event, data.payload]); return true; } };
  return { bridge, record, info: { kind, viewer: { is_owner: false } } };
};
const tryCall = (made, method, params = {}) => runCall(made.bridge, made.info, method, params).then((answer) => answer,
  (error) => ({ refused: error.message, status: error.status }));
"""


@needs_node
def test_run_is_refused_unless_it_is_a_code_applice_on_a_click_with_what_it_needs():
    out = run_node(SETUP + r"""
configure({ on: true, seconds: 30, memory_mb: 512, python: false });
const notCode = make("react");
const noClick = make("code", false);
const made = make();
const results = {
  notCode: await tryCall(notCode, "run.start", { language: "javascript", code: "1" }),
  noClick: await tryCall(noClick, "run.start", { language: "javascript", code: "1" }),
  ruby: await tryCall(made, "run.start", { language: "ruby", code: "puts 1" }),
  python: await tryCall(made, "run.start", { language: "python", code: "print(1)" }),
  state: await tryCall(made, "run.state"),
  unknown: await tryCall(made, "run.other"),
};
configure({ on: false });
results.off = await tryCall(make(), "run.start", { language: "javascript", code: "1" });
results.offState = await tryCall(make(), "run.state");
console.log(JSON.stringify({ ...results, started: notCode.record.started + noClick.record.started + made.record.started }));
""")
    assert out["notCode"]["status"] == 403 and out["noClick"]["status"] == 403
    assert "click" in out["noClick"]["refused"]
    assert out["ruby"]["status"] == 400 and out["python"]["status"] == 409 and out["unknown"]["status"] == 400
    assert out["state"] == {"on": True, "python": False, "seconds": 30, "memory_mb": 512}
    assert out["off"]["status"] == 403 and out["offState"]["on"] is False
    assert out["started"] == 0                                                   # no runner was made


@needs_node
def test_a_run_goes_to_the_runner_and_its_checked_output_to_the_page():
    out = run_node(SETUP + r"""
configure({ on: true, seconds: 20, memory_mb: 256, python: true });
const made = make();
const started = await tryCall(made, "run.start", { language: "python", code: "print(1)", run: "r1<x>" });
await settle();
const events = made.record.events.map(([event, payload]) => [event, payload.run, payload.type,
  typeof payload.text === "string" ? payload.text.length : payload.png || payload.ms || null]);
console.log(JSON.stringify({ started, posted: made.record.posted, events }));
""")
    assert out["started"] == {"run": "r1x"}
    assert out["posted"] == [{"type": "run", "language": "python", "code": "print(1)", "seconds": 20, "memoryMb": 256}]
    assert out["events"] == [["run", "r1x", "status", 7], ["run", "r1x", "stdout", 1024 * 1024],    # cut at 1 MB
                             ["run", "r1x", "image", "iVBORw0KGgo="], ["run", "r1x", "done", 12]]


@needs_node
def test_stop_ends_the_run_and_a_silent_runner_or_a_gone_page_takes_the_frame_with_it():
    out = run_node(SETUP + r"""
configure({ on: true, seconds: 20, memory_mb: 256, python: true });
const made = make();
await tryCall(made, "run.start", { language: "javascript", code: "forever", run: "a" });
const stopped = await tryCall(made, "run.stop");
await settle(30);
const silent = make("code", true, false);
await tryCall(silent, "run.start", { language: "javascript", code: "forever", run: "b" });
await tryCall(silent, "run.stop");
await settle(1200);
const gone = make();
await tryCall(gone, "run.start", { language: "javascript", code: "forever", run: "c" });
gone.bridge.nonce = "page2";                                    // the page was opened again
const again = await tryCall(gone, "run.stop");
console.log(JSON.stringify({ stopped, events: made.record.events.map(([, p]) => [p.run, p.type]),
  silent: silent.record.events.map(([, p]) => [p.run, p.type]), silentDestroyed: silent.record.destroyed,
  again, goneDestroyed: gone.record.destroyed }));
""")
    assert out["stopped"] == {"stopped": True} and out["events"] == [["a", "stopped"]]
    assert out["silent"] == [["b", "stopped"]] and out["silentDestroyed"] == 1
    assert out["again"] == {"stopped": False} and out["goneDestroyed"] == 1


@needs_node
def test_a_new_run_replaces_one_still_going():
    out = run_node(SETUP + r"""
configure({ on: true, seconds: 20, memory_mb: 256, python: true });
const made = make();
await tryCall(made, "run.start", { language: "javascript", code: "forever", run: "old" });
await tryCall(made, "run.start", { language: "javascript", code: "print", run: "new" });
await settle();
console.log(JSON.stringify({ runs: [...new Set(made.record.events.map(([, p]) => p.run))], started: made.record.started,
  posted: made.record.posted.map((m) => m.type) }));
""")
    assert out["runs"] == ["new"] and out["started"] == 1 and out["posted"] == ["run", "run"]   # one runner, no stray stop


@needs_node
def test_both_bridges_carry_a_run_and_its_events_with_the_nonce():
    page = json.dumps(bridge.BRIDGE_SOURCE)
    out = run_node(BRIDGE_SETUP + f"const PAGE_SOURCE = {page};\n" + r"""
const { appState } = await import("__JS__/state/app_state.js");
appState.set({ config: { artifact_run: { on: true, seconds: 20, memory_mb: 256, python: true } } });
const kindClient = { async request(path) {
  if (path.endsWith("/capabilities")) return { artifact_id: "art1", declared: [], ask_permission: "unset", kind: "code",
    viewer: { user_id: "u2", display_name: "A viewer", is_owner: false } };
  throw Object.assign(new Error("unexpected " + path), { status: 500 });
} };
let pageListener = null;
const pageFrame = { posted: [], postMessage(message) { this.posted.push(message); if (pageListener) pageListener({ source: parentWindow, data: message }); } };
const watched = new ArtifactBridge({ frame: { contentWindow: pageFrame, isConnected: true, addEventListener() {}, removeEventListener() {} },
  artifactId: "art1", client: kindClient });
const address = watched.frameSource("/a/art1/");
const posted = [];
watched.userActivated = () => true;
watched.browserRunner = () => ({ async start(onMessage) { this.deliver = onMessage; return { python: true }; },
  post(message) { posted.push(message); setTimeout(() => this.deliver({ type: "stdout", text: "hi" }), 5);
                  setTimeout(() => this.deliver({ type: "done", ms: 3 }), 10); }, destroy() {} });
const parentWindow = { postMessage(data) { watched.handle({ source: pageFrame, origin: "null", data }); } };
const pageWindow = { parent: parentWindow, addEventListener(name, fn) { if (name === "message") pageListener = fn; } };
new Function("window", "location", "history", PAGE_SOURCE)(pageWindow,
  { hash: new URL(address, "http://x").hash, pathname: "/a/art1/", search: "" }, { replaceState() {} });
const api = pageWindow.carlegid;
const got = [];
api.run.on((payload) => got.push([payload.run, payload.type, payload.text || payload.ms || null]));
const state = await api.run.state();
const started = await api.run.start("javascript", "console.log('hi')", "r1");
await new Promise((resolve) => setTimeout(resolve, 60));
pageListener({ source: parentWindow, data: { carlegid: 1, nonce: "forged", event: "run", payload: { run: "r1", type: "stopped" } } });
console.log(JSON.stringify({ state, started, got, posted, frozen: Object.isFrozen(api.run), methods: Object.keys(api.run) }));
""")
    assert out["state"] == {"on": True, "python": True, "seconds": 20, "memory_mb": 256}
    assert out["started"] == {"run": "r1"}
    assert out["posted"] == [{"type": "run", "language": "javascript", "code": "console.log('hi')", "seconds": 20,
                              "memoryMb": 256}]
    assert out["got"] == [["r1", "stdout", "hi"], ["r1", "done", 3]]              # the forged nonce is ignored
    assert out["frozen"] is True and out["methods"] == ["state", "start", "stop", "on"]
