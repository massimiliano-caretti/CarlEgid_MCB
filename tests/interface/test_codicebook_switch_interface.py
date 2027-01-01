"""
A CodiCEBook's "Run cells" switch on the interface's side (interface/js/components/artifact_kernel_bridge.js
kernel.switch, artifact_browser_kernel.js), in node:
  - on, from the owner's click in the page's header (the browser's user activation): no dialog, the engine's switch
    PUT once; on with no click behind it (a script): HIS dialog first, and a "no" changes nothing; a viewer who is not
    the owner never reaches the engine;
  - off is never asked: the engine's switch PUT, and the page's browser kernel ended here at once (its runner gone,
    "closed" said with the variables lost);
  - kernel.open with the switch off is refused with the reason, with no dialog and no open; the browser kernel too,
    with no runner made.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node

SETUP = r"""
const { kernelCall } = await import("__JS__/components/artifact_kernel_bridge.js");
const settle = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
const setActive = (active) => Object.defineProperty(globalThis, "navigator", {
  value: { userActivation: { isActive: active } }, configurable: true, writable: true });
const make = (owner, switched, dialog = true) => {
  const record = { calls: [], events: [], asked: 0, started: 0, destroyed: 0, switched };
  let deliver = null;
  const runner = {
    async start(onMessage) { deliver = onMessage; record.started += 1; return { python: true }; },
    post(message) { setTimeout(() => deliver({ type: "done" }), 5); },
    destroy() { record.destroyed += 1; },
  };
  const bridge = { artifactId: "nb1", nonce: "page1", title: "Growth", frame: { isConnected: true },
    browserRunner: () => runner,
    confirmKernel: async () => { record.asked += 1; return dialog; },
    command(event, data) { record.events.push(data.payload); return true; },
    call: async (path, options = {}) => {
      record.calls.push([options.method || "GET", path.replace("/api/artifacts/nb1/runtime", ""), options.body || null]);
      if (path.endsWith("/runtime/kernel")) {
        return { enabled: true, is_owner: owner, reason: "", switch: { on: record.switched },
                 browser: { on: true, ready: true, reason: "", seconds: 60, memory_mb: 1024, records: false } };
      }
      if (path.endsWith("/permissions/kernel")) {
        record.switched = !!options.body.allowed;
        return { capability: "kernel", state: options.body.allowed ? "allowed" : "denied" };
      }
      if (path.endsWith("/kernel/open")) return { alive: true, seq: 0 };
      throw new Error("unexpected " + path);
    } };
  return { bridge, record, info: { viewer: { is_owner: owner } } };
};
const tryCall = (made, method, params) => kernelCall(made.bridge, made.info, method, params).then((answer) => answer,
  (error) => ({ refused: error.message, status: error.status }));
"""


@needs_node
def test_on_by_the_owners_click_with_no_dialog_a_script_gets_his_dialog_and_a_viewer_nothing():
    out = run_node(SETUP + r"""
const clicked = make(true, false);
setActive(true);
const on = await tryCall(clicked, "kernel.switch", { on: true, language: "python" });
setActive(false);
const scripted = make(true, false, false);
const refused = await tryCall(scripted, "kernel.switch", { on: true });
const agreed = make(true, false, true);
const asked = await tryCall(agreed, "kernel.switch", { on: true, language: "julia" });
const viewer = make(false, false);
setActive(true);
const notOwner = await tryCall(viewer, "kernel.switch", { on: true });
console.log(JSON.stringify({ on, clicked: clicked.record, refused, scripted: scripted.record, asked,
  agreed: agreed.record, notOwner, viewer: viewer.record }));
""")
    assert out["on"]["on"] is True and out["clicked"]["asked"] == 0
    assert out["clicked"]["calls"] == [["PUT", "/permissions/kernel", {"allowed": True}]]
    assert out["refused"]["status"] == 403 and "Run cells switch" in out["refused"]["refused"]
    assert out["scripted"]["asked"] == 1 and out["scripted"]["calls"] == []          # his "no": nothing changed
    assert out["asked"]["on"] is True and out["agreed"]["asked"] == 1
    assert out["notOwner"]["status"] == 403 and out["viewer"]["calls"] == []


@needs_node
def test_off_is_never_asked_and_ends_the_browser_kernel_and_off_refuses_every_start():
    out = run_node(SETUP + r"""
setActive(false);
const made = make(true, true);
const opened = await tryCall(made, "kernel.browser", { op: "open", language: "python" });
await settle();
const off = await tryCall(made, "kernel.switch", { on: false });
await settle();
const machine = await tryCall(made, "kernel.open", { code: "x = 1", language: "python" });
const browser = await tryCall(made, "kernel.browser", { op: "open", language: "python" });
const fresh = make(true, false);
const never = await tryCall(fresh, "kernel.browser", { op: "open" });
console.log(JSON.stringify({ opened, off, machine, browser, record: made.record, never, fresh: fresh.record }));
""")
    assert out["opened"]["alive"] is True and out["record"]["started"] == 1
    assert out["off"]["on"] is False and out["record"]["asked"] == 0                  # never asked
    assert ["PUT", "/permissions/kernel", {"allowed": False}] in out["record"]["calls"]
    assert out["record"]["destroyed"] == 1                                            # the worker and its frame gone
    closed = [event for event in out["record"]["events"] if event["kind"] == "closed"]
    assert len(closed) == 1 and "variables are lost" in closed[0]["reason"] and closed[0]["backend"] == "browser"
    for refused in (out["machine"], out["browser"], out["never"]):
        assert refused["status"] == 403 and "switched off for this CodiCEBook" in refused["refused"]
    assert not [call for call in out["record"]["calls"] if call[1] == "/kernel/open"]   # no open, no dialog
    assert out["record"]["started"] == 1 and out["fresh"]["started"] == 0            # no runner made while off
