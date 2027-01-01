"""
"Run" of a code artifact (interface/js/components/artifact_run.js, docs/ARTIFACTS.md §7 "Run"), in node with a fake
DOM and a fake runner frame:
  - Run is offered only for a Python / JavaScript snippet of a code artifact, and only with interface.artifact_run on;
  - a run makes an opaque runner frame (sandbox allow-scripts) on /a/_run/runner.html with a nonce, waits for its
    "ready", sends the code with the settings' limits; output, pictures, the last value and the time are shown;
  - messages from another window, with another nonce or a picture that is not base64 are ignored;
  - Stop asks the runner, then removes the frame when it does not answer; the limits say which one was hit;
  - Python without the local copy says how to fetch it and makes no frame;
  - "Insert into the chat" puts the output, fenced, into the artifact chat's box (or the composer): never sent.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node

SETUP = r"""
Object.defineProperty(FakeNode.prototype, "lastElementChild", { get() { return this.children[this.children.length - 1] || null; } });
const handlers = {};
window.addEventListener = (name, handler) => { handlers[name] = handler; };
window.removeEventListener = () => {};
globalThis.location = { origin: "http://127.0.0.1:8781", href: "http://127.0.0.1:8781/" };
const appended = [];
document.body = new FakeNode("body");
document.getElementById = (id) => (id === "toast-layer" ? document.body : null);
document.dispatchEvent = (event) => appended.push(event.detail?.text);
globalThis.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init?.detail; } };
const { appState } = await import("__JS__/state/app_state.js");
const { mountRunner, runLanguage, outputText } = await import("__JS__/components/artifact_run.js");
const configure = (run) => appState.set({ config: { artifact_run: run } });
const make = (path = "snippet.py", kind = "code", put = null) => {
  const stage = new FakeNode("div");
  stage.getBoundingClientRect = () => ({ bottom: 600 });
  const state = { artifact: { id: "a1", kind, title: "Demo" } };
  const chatPane = { put: (text) => { if (!put) return false; put.push(text); return true; } };
  const runner = mountRunner({ client: { artifactsUrl: "http://127.0.0.1:8782/" }, stage, state,
    source: async () => ({ path, content: "print('hi')" }), render: () => {}, chat: () => chatPane });
  return { stage, state, runner };
};
const frameOf = (stage) => walk(stage).find((node) => node.tagName === "IFRAME");
const say = (source, data) => handlers.message({ source, data: { carlegidRun: 1, ...data } });
const settle = () => new Promise((resolve) => setTimeout(resolve, 5));
const texts = (stage) => byClass(stage, "artifact-run-output")[0].children.map((node) => node.textContent);
const status = (stage) => byClass(stage, "artifact-run-status")[0].textContent;
"""


@needs_node
def test_a_run_goes_through_the_opaque_runner_and_shows_its_output():
    out = run_node(SETUP + r"""
configure({ on: true, seconds: 30, memory_mb: 512, python: true });
const made = make();
await settle();
const run = made.runner.run();
await settle();
const frame = frameOf(made.stage);
const sent = [];
frame.contentWindow = { postMessage: (message, target) => sent.push({ message, target }) };
const nonce = /#n=([^&]+)/.exec(frame.attrs.src)[1];
say({}, { type: "ready", nonce });                                  // another window: ignored
say(frame.contentWindow, { type: "ready", nonce });
await run;
say(frame.contentWindow, { type: "stdout", nonce, text: "hi\n" });
say(frame.contentWindow, { type: "stdout", nonce: "other", text: "forged\n" });
say(frame.contentWindow, { type: "image", nonce, png: "iVBORw0KGgo=" });
say(frame.contentWindow, { type: "image", nonce, png: "<svg onload=x>" });
say(frame.contentWindow, { type: "result", nonce, text: "3" });
say(frame.contentWindow, { type: "done", nonce, ms: 1234 });
const figure = byTag(made.stage, "img")[0];
console.log(JSON.stringify({ canRun: made.state.canRun, language: made.state.runLanguage, src: frame.attrs.src,
  sandbox: frame.attrs.sandbox, sent, texts: texts(made.stage), status: status(made.stage), figure: figure?.attrs.src,
  figures: byTag(made.stage, "img").length,
  js: runLanguage("snippet.mjs"), rust: runLanguage("snippet.rs"), notCode: make("snippet.py", "page").state.canRun ?? null }));
""")
    assert out["canRun"] is True and out["language"] == "python"
    assert out["src"].startswith("http://127.0.0.1:8782/a/_run/runner.html#n=")
    assert "&p=http%3A%2F%2F127.0.0.1%3A8781" in out["src"] and out["sandbox"] == "allow-scripts"
    message = out["sent"][0]["message"]
    assert message["type"] == "run" and message["language"] == "python" and message["code"] == "print('hi')"
    assert message["seconds"] == 30 and message["memoryMb"] == 512 and out["sent"][0]["target"] == "*"
    assert out["texts"][0] == "hi\n" and "forged" not in "".join(out["texts"]) and "3" in out["texts"]
    assert out["figures"] == 1 and out["figure"] == "data:image/png;base64,iVBORw0KGgo="
    assert out["status"] == "Finished in 1.2 s"
    assert out["js"] == "javascript" and out["rust"] == "" and out["notCode"] is None


@needs_node
def test_stop_limits_missing_python_and_insert_into_the_chat():
    out = run_node(SETUP + r"""
configure({ on: true, seconds: 20, memory_mb: 256, python: true });
const put = [];
const made = make("snippet.js", "code", put);
await settle();
const start = async () => {
  const run = made.runner.run();
  await settle();
  const frame = frameOf(made.stage);
  const sent = [];
  frame.contentWindow = { postMessage: (message) => sent.push(message) };
  const nonce = /#n=([^&]+)/.exec(frame.attrs.src)[1];
  say(frame.contentWindow, { type: "ready", nonce });
  await run;
  return { frame, sent, nonce };
};
let run = await start();
say(run.frame.contentWindow, { type: "stdout", nonce: run.nonce, text: "line\n" });
made.runner.stop();
say(run.frame.contentWindow, { type: "stopped", nonce: run.nonce });
const stopped = { status: status(made.stage), asked: run.sent.map((m) => m.type) };
run = await start();
say(run.frame.contentWindow, { type: "limit", nonce: run.nonce, what: "memory" });
const memory = status(made.stage);
run = await start();
say(run.frame.contentWindow, { type: "stdout", nonce: run.nonce, text: "42\n" });
say(run.frame.contentWindow, { type: "done", nonce: run.nonce, ms: 10 });
byClass(made.stage, "artifact-tool").find((node) => node.attrs.title === "Insert into the chat").click();
configure({ on: true, seconds: 20, memory_mb: 256, python: false });
const python = make("snippet.py");
await settle();
await python.runner.run();
configure({ on: false });
const off = make("snippet.py");
await settle();
console.log(JSON.stringify({ stopped, memory, put, appended, missing: status(python.stage),
  note: byClass(python.stage, "artifact-run-missing")[0]?.textContent, frames: frameOf(python.stage) ? 1 : 0,
  off: off.state.canRun ?? null, text: outputText([{ kind: "stdout", text: "a\n" }, { kind: "image", text: "" }, { kind: "stderr", text: "b\n" }]) }));
""")
    assert out["stopped"] == {"status": "Stopped", "asked": ["run", "stop"]}
    assert out["memory"] == "Stopped: over 256 MB of memory"
    assert len(out["put"]) == 1 and out["appended"] == []
    assert out["put"][0].startswith('Output of running "Demo" (javascript):\n```\n42\n```')
    assert out["missing"] == "Python is not installed here yet" and out["frames"] == 0
    assert "python scripts/install/fetch_pyodide.py" in out["note"]
    assert out["off"] is None and out["text"] == "a\nb"
