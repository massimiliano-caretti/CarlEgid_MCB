"""
The evaluation lab's section of the Model Arena page (LAB-1, interface/js/components/model_arena_lab.js) in node with
the fake DOM of test_artifacts_interface.py:

  - the headline: verified correct solutions per hour of the same model and task set, its change, the runs as bars
    with a text alternative; nothing yet: what to do first;
  - the release gate: passed or blocked in words, the lost cases, the model-dependent ones "need a live run";
    "Run the gate now" calls POST /api/lab/gate;
  - an offer (a better replay) becomes a case only by its button: POST /api/lab/offers/{id}/pin, or is dismissed;
  - the idle runs' switch is shown OFF and read only; the composer is not touched; the strings live in the page
    catalog of the Model Arena in every interface language.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node
from tests.interface.test_model_arena_page import run_page

ROOT = Path(__file__).resolve().parents[2]
LAB = """{ metric: { headline: { run: "s2", at: "2026-12-18", model: "qwen3.5:9b", cases: 4, task_set: "abc", verified: 3,
    passed: 4, seconds: 600, verified_per_hour: 18, regressions: 0, delta: 6 },
  series: [{ model: "qwen3.5:9b", task_set: "abc", at: "2026-12-17", verified_per_hour: 12 },
           { model: "qwen3.5:9b", task_set: "abc", at: "2026-12-18", verified_per_hour: 18 },
           { model: "other", task_set: "abc", at: "2026-12-18", verified_per_hour: 99 }] },
  ledger: [{ id: "text-answer", kind: "scripted", deterministic: true, title: "A plain answer", last: { passed: true } },
           { id: "c1", kind: "replay", deterministic: false, title: "Draw a goldfish", model: "qwen3.5:9b", last: null }],
  offers: [{ replay_id: "rp1", title: "Fix the failing test", fixed_failure: true }],
  gate: { id: "g1", ok: false, seconds: 1.2, deterministic: { cases: 4, passed: 3 },
          lost: [{ case_id: "write-and-read", title: "Write a file", error: "" }], needs_live_run: [{ case_id: "c1" }] },
  gate_running: false, ab: [{ id: "v1", switch: "agent.x", off: false, on: true, decision: "reject" }],
  idle: { enabled: false, window: "01:00-06:00", max_minutes: 60, last: null }, problems: [] }"""


@needs_node
def test_the_lab_shows_the_metric_the_gate_the_cases_and_the_switch_off():
    out = run_page(f"""
const {{ labBox }} = await import("__JS__/components/model_arena_lab.js");
const client = fakeClient({{ "/api/lab": {LAB} }});
const lab = labBox(client);
await lab.refresh();
const bars = byClass(lab.element, "lab-bar");
const boxes = walk(lab.element).filter((n) => n.tagName === "input" && n.attrs.type === "checkbox");
console.log(JSON.stringify({{ text: lab.element.textContent, bars: bars.length,
  label: byClass(lab.element, "lab-bars")[0].attrs["aria-label"], number: byClass(lab.element, "lab-number")[0].textContent,
  boxes: boxes.map((b) => ({{ disabled: b.disabled === true || "disabled" in b.attrs, checked: Boolean(b.checked) }})),
  chips: byClass(lab.element, "lab-chip").map((n) => n.textContent) }}));
""")
    assert out["number"] == "18" and "verified correct solutions per hour" in out["text"]
    assert out["bars"] == 2 and out["label"].endswith("12, 18")            # the same model and task set only
    assert "▲ +6 since the previous comparable run" in out["text"]
    assert "Gate blocked" in out["text"] and "Lost: Write a file" in out["text"] and "3 of 4 deterministic" in out["text"]
    assert "1 model-dependent cases need a live run" in out["text"]
    assert "Deterministic" in out["chips"] and "Needs a live run" in out["chips"] and "Reject" in out["chips"]
    assert out["boxes"] == [{"disabled": True, "checked": False}]
    assert "Off until the owner confirms it" in out["text"]


@needs_node
def test_the_gate_button_and_the_offer_buttons_call_the_engine():
    out = run_page(f"""
const {{ labBox }} = await import("__JS__/components/model_arena_lab.js");
const client = fakeClient({{ "/api/lab/gate": {{ id: "g2", ok: true, lost: [] }}, "/api/lab/offers": {{ cases: [], last: {{}} }},
  "/api/lab": {LAB} }});
const lab = labBox(client);
await lab.refresh();
await buttonsNamed(lab.element, "Run the gate now")[0].click(); await tick(); await tick();
await buttonsNamed(lab.element, "Keep as a conquered case")[0].click(); await tick(); await tick();
await buttonsNamed(lab.element, "Keep as an unseen case")[0].click(); await tick(); await tick();
await buttonsNamed(lab.element, "Dismiss")[0].click(); await tick(); await tick();
console.log(JSON.stringify({{ calls: client.calls.filter((c) => c.path !== "/api/lab").map((c) => [c.method, c.path, c.body]) }}));
""")
    assert out["calls"] == [["POST", "/api/lab/gate", {}],
                            ["POST", "/api/lab/offers/rp1/pin", {"expect": "not_worse", "set": "regression"}],
                            ["POST", "/api/lab/offers/rp1/pin", {"expect": "not_worse", "set": "unseen"}],
                            ["DELETE", "/api/lab/offers/rp1", None]]


@needs_node
def test_cases_show_their_set_an_unseen_one_by_its_id_and_a_verdict_says_why_it_was_not_decided():
    out = run_page("""
const { casesView, abView, gateView } = await import("__JS__/components/model_arena_lab.js");
const cases = casesView([{ id: "text-answer", deterministic: true, title: "A plain answer", set: "development", last: null },
  { id: "u7", deterministic: true, title: "", set: "unseen", hidden: true, last: { passed: false } }]);
const verdicts = abView([{ id: "v1", switch: "agent.x", off: false, on: true, decision: "inconclusive", problems: ["plan_changed"] },
  { id: "v2", switch: "agent.y", off: false, on: true, decision: "reject", unseen_lost: ["u7"], problems: [] }]);
const gate = gateView({ ok: false, deterministic: {}, lost: [{ case_id: "u7", title: "", set: "unseen" }] }, false, () => {});
console.log(JSON.stringify({ cases: cases.textContent, verdicts: verdicts.textContent, gate: gate.textContent }));
""")
    assert "Development" in out["cases"] and "Unseen case u7" in out["cases"] and "Unseen" in out["cases"]
    assert "its pre-registration changed during the run" in out["verdicts"] and "1 unseen cases lost" in out["verdicts"]
    assert "Lost: Unseen case u7" in out["gate"]


@needs_node
def test_with_nothing_run_it_says_what_to_do_first():
    out = run_page("""
const { headlineView, gateView } = await import("__JS__/components/model_arena_lab.js");
console.log(JSON.stringify({ head: headlineView({ headline: null, series: [] }).textContent,
  gate: gateView(null, false, () => {}).textContent }));
""")
    assert "pin conquered cases" in out["head"] and "Never run yet" in out["gate"]


def test_the_lab_loads_with_the_page_its_strings_are_translated_and_the_composer_is_untouched():
    source = (ROOT / "interface" / "js" / "components" / "model_arena_lab.js").read_text(encoding="utf-8")
    page = (ROOT / "interface" / "js" / "components" / "model_arena_page.js").read_text(encoding="utf-8")
    assert "composer" not in source and 'from "./model_arena_lab.js"' in page
    codes = sorted(p.stem for p in (ROOT / "interface" / "i18n").glob("*.json") if p.stem != "keys")
    assert len(codes) >= 17
    for code in codes:
        catalog = json.loads((ROOT / "interface" / "i18n" / "pages" / "model_arena" / f"{code}.json").read_text("utf-8"))
        assert catalog.get("Evaluation lab") and catalog.get("Off until the owner confirms it (setting lab.idle_runs)"), code
        replay = json.loads((ROOT / "interface" / "i18n" / "pages" / "replay" / f"{code}.json").read_text("utf-8"))
        assert replay.get("Better than the original: keep it as a conquered case?"), code


@needs_node
def test_a_better_replay_offers_itself_as_a_case_and_waits_for_the_click():
    from tests.interface.test_artifacts_interface import run_node
    from tests.interface.test_replay_card import SETUP

    out = run_node(SETUP + """
const { renderComparison } = await import("__JS__/components/replay_card.js");
const client = fakeClient({});
const better = renderComparison(client, REPLAY);
const same = renderComparison(client, { ...REPLAY, comparison: { ...REPLAY.comparison, verdict: "same" } });
const before = client.calls.length;
await buttonsNamed(better, "Pin as a conquered case")[0].click(); await tick();
console.log(JSON.stringify({ offer: byClass(better, "replay-offer").map((n) => n.textContent), none: byClass(same, "replay-offer").length,
  silent: before, calls: client.calls.map((c) => [c.method, c.path]) }));
""")
    assert out["offer"] == ["Better than the original: keep it as a conquered case?"] and out["none"] == 0
    assert out["silent"] == 0 and out["calls"] == [["POST", "/api/chat/new%20chat/turns/m9/pin"]]
