"""
Settings > Health (F163 / E006): every check shows how far its evidence goes (a tag with the level's label, its
meaning on hover), and under the checks the count of each level present with what each one means, all from the
report the engine sends (engine/maintenance/doctor_evidence.py); an older report without levels shows neither.
"""

from __future__ import annotations

from tests.interface.test_review_interface import needs_node, run_node

SCRIPT = """
const { renderHealthSettings } = await import("__JS__/components/health_settings.js");
const legend = [
  { level: "off", label: "Switched off", label_key: "Switched off", label_params: {},
    meaning: "switched off in the settings", meaning_key: "switched off in the settings", meaning_params: {} },
  { level: "checked", label: "Checked", meaning: "what the check read was compared with its own threshold" },
  { level: "verified", label: "Verified", meaning: "the part was asked to answer now" },
  { level: "not_checked", label: "Not checked", meaning: "the check itself could not run" },
];
const report = { status: "ok", counts: { ok: 2, warn: 0, fail: 0, info: 1 }, elapsed_ms: 7,
  levels: { off: 1, checked: 1, verified: 1 }, evidence_levels: legend,
  checks: [
    { id: "engine", group: "system", status: "ok", title: "Engine", detail: "Running", hint: "", level: "verified" },
    { id: "disk", group: "system", status: "ok", title: "Disk space", detail: "50% free", hint: "", level: "checked" },
    { id: "telemetry", group: "system", status: "info", title: "Telemetry export", detail: "Off", hint: "", level: "off" },
  ] };
const old = { status: "ok", counts: { ok: 1 }, elapsed_ms: 3,
  checks: [{ id: "engine", group: "system", status: "ok", title: "Engine", detail: "Running", hint: "" }] };
const answers = [report, old];
const calls = [];
const client = { request: async (url) => { calls.push(url); return answers.shift(); } };
const body = document.createElement("div");
renderHealthSettings(body, client);
const run = async () => {
  walk(body).find((n) => n.tagName === "BUTTON" && n.textContent === "Run the checks").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
};
const read = () => ({
  tags: walk(body).filter((n) => n.getAttribute && n.getAttribute("data-evidence-level") !== null)
    .map((n) => ({ level: n.getAttribute("data-evidence-level"), text: n.textContent, title: n.getAttribute("title") })),
  legend: walk(body).filter((n) => n.getAttribute && n.getAttribute("data-evidence-legend") !== null).length,
  heading: walk(body).filter((n) => n.tagName === "H4").map((n) => n.textContent),
  counts: walk(body).filter((n) => n.tagName === "P").map((n) => n.textContent).find((x) => x.startsWith("How far")),
  meanings: walk(body).filter((n) => n.tagName === "LI").map((n) => n.textContent),
});
await run();
const first = read();
await run();
const second = read();
console.log(JSON.stringify({ calls, first, second }));
"""


@needs_node
def test_every_check_shows_its_evidence_level_with_the_legend():
    out = run_node(SCRIPT)
    assert out["calls"] == ["/api/system/doctor", "/api/system/doctor"]
    first = out["first"]
    assert [(tag["level"], tag["text"]) for tag in first["tags"]] == [
        ("verified", "Verified"), ("checked", "Checked"), ("off", "Switched off")]
    assert first["tags"][0]["title"] == "Verified: the part was asked to answer now"
    assert first["legend"] == 1 and "Evidence levels" in first["heading"]
    assert first["counts"] == "How far each check's evidence goes: Switched off 1, Checked 1, Verified 1"
    # only the levels present are explained, in the report's order
    assert first["meanings"] == ["Switched off: switched off in the settings",
                                 "Checked: what the check read was compared with its own threshold",
                                 "Verified: the part was asked to answer now"]


@needs_node
def test_a_report_without_levels_shows_no_tag_and_no_legend():
    second = run_node(SCRIPT)["second"]
    assert second["tags"] == [] and second["legend"] == 0 and "counts" not in second   # undefined: not in the JSON
    assert "Evidence levels" not in second["heading"]
