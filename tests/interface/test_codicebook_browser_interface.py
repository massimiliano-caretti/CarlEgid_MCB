"""
The CodiCEBook's browser kernel on the interface's side (interface/js/components/artifact_browser_kernel.js), in node,
with a stand-in for the runner frame (bridge.browserRunner) that answers as runner.js does:
  - open asks the engine's kernel.state first: off, the notebook's Run cells switch off (test_codicebook_switch_
    interface.py), or the local Pyodide missing, is refused with the engine's words and no runner is made; Julia and R are not run in the browser; on, the runner is started and Python loaded once;
  - cells run one at a time, in order, on the same runner (the variables stay): their events are the machine kernel's
    shapes with backend "browser" (queued, busy, stream batched, output with its MIME bundle and execution_count,
    done); nothing runs that the page did not send;
  - a module the local copy lacks is named "not available in the browser kernel"; a magic is named; a cell over its
    time keeps the kernel; over its memory, the kernel ends and says the variables are lost; Stop ends it the same way;
  - the OWNER's finished runs are sent to the engine's record (status ok / error / interrupted / dead), a viewer's
    never; a page that went (its nonce changed) takes its kernel with it.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node

SETUP = r"""
const { browserCall, codeHash } = await import("__JS__/components/artifact_browser_kernel.js");
const settle = (ms = 120) => new Promise((resolve) => setTimeout(resolve, ms));
const make = (owner, browser, switched = true) => {
  const record = { events: [], calls: [], posted: [], destroyed: 0, started: 0 };
  const answers = {
    "x = 2": [{ type: "stdout", text: "a\n" }, { type: "stdout", text: "b\n" }, { type: "done" }],
    "x": [{ type: "display", result: true, data: { "text/plain": "2", "text/html": "<b>2</b>" }, metadata: {} }, { type: "done" }],
    "import scipy": [{ type: "pyerror", ename: "ModuleNotFoundError", evalue: "No module named 'scipy'",
                       traceback: ["Traceback (most recent call last):", "ModuleNotFoundError: No module named 'scipy'"], missing: "scipy" }, { type: "done" }],
    "!pip install scipy": [{ type: "pyerror", ename: "NotImplementedError", evalue: "!pip install scipy", traceback: [], missing: "", magic: 1 }, { type: "done" }],
    "while True: pass": [{ type: "limit", what: "time", kept: true }],
    "big = [0] * 10**10": [{ type: "stdout", text: "half" }, { type: "limit", what: "memory", kept: false }],
  };
  let deliver = null;
  const runner = {
    async start(onMessage) { deliver = onMessage; record.started += 1; return { python: true }; },
    post(message) {
      record.posted.push(message.type === "cell" ? [message.type, message.code, message.name] : [message.type]);
      const replies = message.type === "warm" ? [{ type: "done" }] : answers[message.code] || [{ type: "done" }];
      replies.forEach((reply, at) => setTimeout(() => deliver(reply), 5 * (at + 1)));
    },
    destroy() { record.destroyed += 1; },
  };
  const bridge = { artifactId: "nb1", nonce: "page1", frame: { isConnected: true }, browserRunner: () => runner,
    command(event, data) { record.events.push(data.payload); return true; },
    call: async (path, options = {}) => {
      record.calls.push([options.method || "GET", path, options.body || null]);
      if (path.endsWith("/runtime/kernel")) return { enabled: false, is_owner: owner, reason: "off", browser, switch: { on: switched } };
      if (path.endsWith("/kernel/browser-run")) return { recorded: true, run: options.body.run };
      throw new Error("unexpected " + path);
    } };
  return { bridge, record, info: { viewer: { is_owner: owner } } };
};
const ON = { on: true, ready: true, reason: "", pyodide: "314.0.8", python: "3.14.2", seconds: 60, memory_mb: 1024,
             records: true, packages: { numpy: "2.4.6", pandas: "3.0.2" } };
const tryCall = (made, params) => browserCall(made.bridge, made.info, params).then((answer) => answer,
  (error) => ({ refused: error.message, status: error.status }));
"""


@needs_node
def test_cells_run_in_order_on_one_runner_with_the_machine_kernels_events():
    out = run_node(SETUP + r"""
const off = make(true, { on: false, ready: false, reason: "Running CodiCEBook cells in the browser is off" });
const refusedOff = await tryCall(off, { op: "open" });
const missing = make(true, { ...ON, ready: false, reason: "Python in the browser needs the local copy of Pyodide" });
const refusedMissing = await tryCall(missing, { op: "open" });
const made = make(true, ON);
const julia = await tryCall(made, { op: "open", language: "julia" });
const before = await tryCall(made, { op: "exec", cell_id: "c1", code: "x = 2" });
const kernel = await tryCall(made, { op: "open", language: "python" });
const again = await tryCall(made, { op: "open" });
const first = await tryCall(made, { op: "exec", cell_id: "c1", code: "x = 2" });
const second = await tryCall(made, { op: "exec", cell_id: "c2", code: "x" });
await settle();
console.log(JSON.stringify({ refusedOff, refusedMissing, julia, before, kernel, again, first, second,
  hash: codeHash("x = 2"), events: made.record.events, posted: made.record.posted, started: made.record.started,
  calls: made.record.calls, offStarted: off.record.started + missing.record.started }));
""")
    assert out["refusedOff"]["status"] == 403 and "is off" in out["refusedOff"]["refused"]
    assert out["refusedMissing"]["status"] == 409 and "local copy of Pyodide" in out["refusedMissing"]["refused"]
    assert out["offStarted"] == 0                                         # no runner made when refused
    assert out["julia"]["status"] == 403 and out["before"]["status"] == 409
    kernel = out["kernel"]
    assert kernel["where"] == "browser" and kernel["alive"] is True and kernel["language_version"] == "3.14.2"
    assert out["again"]["session"] == kernel["session"] and out["started"] == 1       # one runner, one Python
    assert out["first"]["code_hash"] == out["hash"] and out["first"]["session"] == kernel["session"]
    assert out["posted"] == [["warm"], ["cell", "x = 2", "In[1]"], ["cell", "x", "In[2]"]]
    events = out["events"]
    assert all(event["backend"] == "browser" for event in events)
    kinds = [(event["kind"], event.get("cell")) for event in events]
    assert kinds == [("queued", "c1"), ("queued", "c2"), ("busy", "c1"), ("stream", "c1"), ("done", "c1"),
                     ("busy", "c2"), ("output", "c2"), ("done", "c2")]
    assert events[3]["text"] == "a\nb\n" and events[3]["name"] == "stdout"            # batched
    assert events[6]["output"] == {"output_type": "execute_result", "execution_count": 2, "metadata": {},
                                   "data": {"text/plain": "2", "text/html": "<b>2</b>"}}
    assert events[4]["status"] == "ok" and events[4]["count"] == 1 and events[7]["count"] == 2
    records = [call[2] for call in out["calls"] if call[1].endswith("/kernel/browser-run")]
    assert [(r["run"], r["status"], r["count"]) for r in records] == [(out["first"]["run"], "ok", 1),
                                                                      (out["second"]["run"], "ok", 2)]
    assert records[0]["outputs"] == [{"output_type": "stream", "name": "stdout", "text": "a\nb\n"}]
    assert records[0]["session"] == kernel["session"] and records[0]["code"] == "x = 2"


@needs_node
def test_missing_packages_magics_and_limits_are_said_and_a_viewer_is_never_recorded():
    out = run_node(SETUP + r"""
const made = make(false, ON);
await tryCall(made, { op: "open" });
await tryCall(made, { op: "exec", cell_id: "c1", code: "import scipy" });
await tryCall(made, { op: "exec", cell_id: "c2", code: "!pip install scipy" });
await tryCall(made, { op: "exec", cell_id: "c3", code: "while True: pass" });
await settle();
const alive = (await tryCall(made, { op: "open" })).alive;
await tryCall(made, { op: "exec", cell_id: "c4", code: "big = [0] * 10**10" });
await tryCall(made, { op: "exec", cell_id: "c5", code: "x" });
await settle();
const after = await tryCall(made, { op: "exec", cell_id: "c6", code: "x" });

const owner = make(true, ON);
await tryCall(owner, { op: "open" });
await tryCall(owner, { op: "exec", cell_id: "c1", code: "while True: pass" });
await settle();
await tryCall(owner, { op: "exec", cell_id: "c2", code: "x" });
await settle(2);                                                // it started (its answer comes 5 ms later)
const stopped = await tryCall(owner, { op: "interrupt" });
owner.bridge.nonce = "page2";                                   // the page went: a new one starts its own kernel
const reopened = await tryCall(owner, { op: "open" });
console.log(JSON.stringify({ events: made.record.events, calls: made.record.calls, alive, after, destroyed: made.record.destroyed,
  ownerEvents: owner.record.events, ownerCalls: owner.record.calls, stopped, reopened, ownerDestroyed: owner.record.destroyed }));
""")
    outputs = [event["output"] for event in out["events"] if event["kind"] == "output"]
    missing, magic, limited = outputs[0], outputs[1], outputs[2]
    assert missing["ename"] == "ModuleNotFoundError"
    assert missing["evalue"] == "No module named 'scipy': not available in the browser kernel"
    assert "numpy, pandas" in missing["traceback"][-1] and "Nothing is downloaded" in missing["traceback"][-1]
    assert missing["traceback"][:-1] == ["Traceback (most recent call last):",
                                         "ModuleNotFoundError: No module named 'scipy': not available in the browser kernel"]
    assert "do not run in the browser kernel" in magic["evalue"] and magic["traceback"] == ["!pip install scipy"]
    assert limited["ename"] == "KeyboardInterrupt" and "the variables are kept" in limited["evalue"]
    dones = [event for event in out["events"] if event["kind"] == "done"]
    assert [d["status"] for d in dones] == ["error", "error", "error", "error"]
    assert dones[2]["limited"] is True and out["alive"] is True                     # over its time: kept
    closed = [event for event in out["events"] if event["kind"] == "closed"]
    assert len(closed) == 1 and "over 1024 MB of memory" in closed[0]["reason"] and "lost" in closed[0]["reason"]
    assert outputs[3]["ename"] == "MemoryError" and outputs[3]["evalue"] == closed[0]["reason"]   # said in the cell
    assert out["after"]["status"] == 409 and out["destroyed"] == 1
    assert not [call for call in out["calls"] if call[1].endswith("/kernel/browser-run")]      # a viewer's: never

    records = [call[2] for call in out["ownerCalls"] if call[1].endswith("/kernel/browser-run")]
    assert [r["status"] for r in records] == ["interrupted", "dead"]
    assert out["stopped"]["alive"] is False
    closed = [event for event in out["ownerEvents"] if event["kind"] == "closed"]
    assert "Stopped" in closed[0]["reason"] and "lost" in closed[0]["reason"]
    assert out["reopened"]["alive"] is True and out["reopened"]["session"] != closed[0]["session"]
