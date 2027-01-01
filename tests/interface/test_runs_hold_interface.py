"""
"Stop everything of mine" in the Activity panel (interface/js/components/runs_hold.js, mounted at the top of the Running
and Scheduled tabs of activity_panel.js). Node with the small fake DOM of the r11 review:

  - one button; one short confirmation (cancel: nothing is sent); confirmed: POST {confirm: true}, a toast with what
    stopped, the panel's list refreshed, then the hold banner with its time and Resume
  - Resume lifts the hold and the button comes back
  - an engine without the routes: no control, no unhandled rejection; the panel's tabs still draw
"""

from __future__ import annotations

import subprocess

from tests.interface.test_review_interface import JS, needs_node, run_node

TOUCHED_JS = ["components/runs_hold.js", "components/activity_panel.js"]

PRELUDE = """
let unhandled = [];
process.on("unhandledRejection", (error) => { unhandled.push(String(error && error.message || error)); });
const toasts = () => document.getElementById("toast-layer").children.map((n) => n.textContent);
const layer = () => document.getElementById("dialog-layer");
function engine(held = false) {
  const calls = [];
  const state = { held, since: held ? "2026-12-18T10:00:00+00:00" : null };
  const client = { calls, request: async (path, options = {}) => {
    calls.push([options.method || "GET", path, options.body || null]);
    if (path === "/api/runs/hold") return { held: state.held, since: state.since };
    if (path === "/api/runs/stop-everything") {
      state.held = true; state.since = "2026-12-18T10:00:00+00:00";
      return { held: true, since: state.since, already_held: false, revoked_grants: 1, still_stopping: 0,
        stopped: { scheduled: 1, background: 2, woken: 0, projects: 0 }, left: [{ title: "Index", kind: "documents" }] };
    }
    if (path === "/api/runs/resume") { state.held = false; state.since = null; return { held: false, since: null }; }
    throw new Error("unexpected " + path);
  } };
  return client;
}
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
"""


@needs_node
def test_javascript_syntax():
    for name in TOUCHED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


@needs_node
def test_one_confirmed_click_stops_then_the_hold_shows_until_resume():
    out = run_node(PRELUDE + """
const { renderRunsHold } = await import("__JS__/components/runs_hold.js");
const client = engine();
const section = document.createElement("div");
document.body.append(section);
let changes = 0;
await renderRunsHold(section, client, { onChange: () => { changes += 1; } });
const before = { cls: section.className, buttons: walk(section).filter((n) => n.tagName === "BUTTON").map((b) => b.textContent) };
buttonWithText(section, "Stop everything of mine").click();
await settle();
const dialogs = walk(layer()).filter((n) => n.className.includes("confirm-dialog")).length;
buttonWithText(layer(), "Cancel").click();
await settle();
const afterCancel = client.calls.filter(([method]) => method === "POST").length;
buttonWithText(section, "Stop everything of mine").click();
await settle();
const confirmButton = buttonWithText(layer(), "Stop everything");
const danger = confirmButton.className.includes("danger");
confirmButton.click();
await settle();
const held = { cls: section.className, text: section.textContent, buttons: walk(section).filter((n) => n.tagName === "BUTTON").map((b) => b.textContent) };
buttonWithText(section, "Resume").click();
await settle();
console.log(JSON.stringify({ before, dialogs, afterCancel, danger, held, changes, unhandled, toasts: toasts(),
  posts: client.calls.filter(([method]) => method === "POST"),
  after: walk(section).filter((n) => n.tagName === "BUTTON").map((b) => b.textContent) }));
""")
    assert out["before"] == {"cls": "runs-hold", "buttons": ["Stop everything of mine"]}
    assert out["dialogs"] == 1 and out["afterCancel"] == 0 and out["danger"] is True
    assert out["held"]["cls"] == "runs-hold held" and out["held"]["buttons"] == ["Resume"]
    assert "on hold since" in out["held"]["text"]
    assert out["posts"] == [["POST", "/api/runs/stop-everything", {"confirm": True}], ["POST", "/api/runs/resume", None]]
    assert out["toasts"][0].startswith("Stopped 3 runs.") and "Left running: Index" in out["toasts"][0]
    assert out["toasts"][1] == "Automatic runs resumed"
    assert out["after"] == ["Stop everything of mine"] and out["changes"] == 2 and out["unhandled"] == []


@needs_node
def test_an_engine_without_the_routes_shows_no_control_and_the_tabs_still_draw():
    out = run_node(PRELUDE + """
mount("toolbar");
const { ActivityPanel } = await import("__JS__/components/activity_panel.js");
const client = { jobs: async () => [], tasks: async () => [], request: async () => { throw new Error("Not Found"); } };
const panel = new ActivityPanel(client, () => {});
const running = document.createElement("div");
panel.renderJobs(running);
const scheduled = document.createElement("div");
await panel.renderTasks(scheduled, document.createElement("div"));
await settle();
clearInterval(panel.refreshTimer);
const holds = [running, scheduled].map((body) => walk(body).find((n) => n.className.includes("runs-hold")));
console.log(JSON.stringify({ unhandled, toasts: toasts(), holds: holds.map((n) => n ? n.children.length : -1),
  running: running.textContent.includes("No job is running."), scheduled: scheduled.textContent.includes("No scheduled activity.") }));
""")
    assert out == {"unhandled": [], "toasts": [], "holds": [0, 0], "running": True, "scheduled": True}
