"""
A63-01 on the agents board (interface/js/components/agents_map_projects.js), in node with the fake DOM of
test_agents_projects_interface.py: a long run's card shows its window as a meter, the time to its deadline, its
checkpoint, the evidence kept and the tasks that need reconciliation; Stop is Pause and Cancel ends it; a paused run
offers Resume and Cancel, a run past its deadline only Run (a new window); the new-project form offers a long run only
when the engine does, and sends its hours. Ordinary projects keep Stop and no long-run strip.
"""

from __future__ import annotations

from tests.interface.test_agents_projects_interface import needs_node, run

LONG = """
const longRun = (state, extra = {}) => ({ state, hours: 4, deadline_at: "2026-12-15T18:00:00+00:00",
  seconds_left: 3 * 3600 + 12 * 60, checkpoint_at: "2026-12-15T15:00:00+00:00", evidence: 14, done: 2,
  pending: [{ task: "t3", kind: "reconcile", why: "needs reconciliation" }, { task: "t4", kind: "decision" }],
  ...extra });
"""


@needs_node
def test_a_long_run_card_shows_its_window_and_pause_cancel_resume():
    out = run(LONG + """
const { ProjectsPanel, durationText, longRunFacts, longRunState } = await import(
  "__JS__/components/agents_map_projects.js");
const running = { ...PROJECT, id: "p1", status: "running", running: true, long_run: longRun("active") };
const paused = { ...PROJECT, id: "p2", status: "stopped", running: false, long_run: longRun("paused") };
const over = { ...PROJECT, id: "p3", status: "stopped", running: false,
  long_run: longRun("deadline", { seconds_left: 0 }) };
const plain = { ...PROJECT, id: "p4", status: "running", running: true };
const client = fakeClient({ "/api/projects/agents": { projects: [running, paused, over, plain],
  long_runs: { enabled: true, default_hours: 4, max_hours: 24 } } });
const panel = new ProjectsPanel(client);
await panel.load();
const section = panel.view();
const card = (id) => walk(section).find((n) => n.attrs?.["data-project"] === id);
const buttons = (id) => walk(card(id)).filter((n) => n.tagName === "button" && n.className.includes("agm-button"))
  .map((n) => n._text);
const strip = byClass(card("p1"), "agp-long")[0];
const bar = walk(strip).find((n) => n.attrs?.role === "progressbar");
await buttonsNamed(card("p1"), "Pause")[0].click();
await buttonsNamed(card("p2"), "Cancel")[0].click();
console.log(JSON.stringify({ strip: text(strip), cls: strip.className, now: bar.attrs["aria-valuenow"],
  reconcile: text(byClass(strip, "agp-reconcile")[0]), buttons: ["p1", "p2", "p3", "p4"].map(buttons),
  plainStrip: byClass(card("p4"), "agp-long").length, overText: text(byClass(card("p3"), "agp-long")[0]),
  runTitle: buttonsNamed(card("p3"), "Resume")[0].attrs.title,
  helpers: [durationText(40), durationText(12 * 60 + 5), durationText(3 * 3600 + 12 * 60), longRunState("quota"),
    longRunFacts({}), longRunFacts({ deadline_at: "x", seconds_left: 0 })],
  posts: client.calls.filter((c) => c.method === "POST").map((c) => c.path) }));
""")
    assert "Long run · running" in out["strip"] and "deadline in 3 h 12 min" in out["strip"]
    assert "14 evidence kept" in out["strip"] and "checkpoint at" in out["strip"]
    assert out["cls"] == "agp-long active" and out["now"] == "20"          # 48 of 240 minutes gone
    assert out["reconcile"] == "needs reconciliation: t3"
    assert out["buttons"][0][:2] == ["Pause", "Cancel"] and out["buttons"][1][:2] == ["Resume", "Cancel"]
    assert "Cancel" not in out["buttons"][2] and out["buttons"][3][0] == "Stop" and out["plainStrip"] == 0
    assert "deadline passed" in out["overText"] and "deadline reached" in out["overText"]
    assert out["runTitle"] == "A new window opens, with a new deadline; done tasks are never run again"
    assert out["helpers"] == ["40 s", "12 min", "3 h 12 min", "budget spent", "", "deadline passed"]
    assert out["posts"] == ["/api/projects/agents/p1/stop", "/api/projects/agents/p2/cancel"]


@needs_node
def test_the_form_offers_a_long_run_only_when_the_engine_does():
    out = run("""
const { ProjectsPanel } = await import("__JS__/components/agents_map_projects.js");
const offered = (on) => fakeClient({ "/api/projects/agents": (path, options) => (options.method === "POST"
  ? { ...DETAIL, id: "p9" } : { projects: [], ...(on ? { long_runs: { enabled: true, default_hours: 4,
    max_hours: 24 } } : {}) }) });
const formOf = async (client) => {
  const panel = new ProjectsPanel(client);
  await panel.load();
  await buttonsNamed(panel.view(), "New project")[0].click();
  return byClass(panel.view(), "agp-form")[0];
};
const off = await formOf(offered(false));
const client = offered(true);
const form = await formOf(client);
byClass(form, "agp-input")[0].value = "Port the parser";
const long = byClass(form, "agp-long-form")[0];
walk(long).find((n) => n.tagName === "input" && n.attrs.type === "checkbox").checked = true;
const hours = byClass(long, "agp-hours")[0];
const shown = { value: String(hours.value ?? hours.attrs.value), max: hours.attrs.max };
hours.value = "30";
await form.dispatch("submit"); await tick(); await tick();
console.log(JSON.stringify({ offLong: byClass(off, "agp-long-form").length, shown, label: text(long),
  post: client.calls.find((c) => c.method === "POST").body }));
""")
    assert out["offLong"] == 0 and out["shown"] == {"value": "4", "max": "24"}
    assert "Long run: a deadline, a checkpoint after every step" in out["label"]
    assert out["post"]["long_run"] is True and out["post"]["long_run_hours"] == 24       # clamped to the maximum
    assert out["post"]["goal"] == "Port the parser"
