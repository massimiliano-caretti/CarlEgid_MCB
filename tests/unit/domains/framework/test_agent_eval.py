"""
Per-agent eval (scripts/eval/run_agent_eval.py, cases in eval/agents/<agent>/cases.jsonl):

  cases     every built-in domain agent has 5-15 valid cases in Italian and English, each with a machine-checkable
            outcome; unknown agents / tools / dependencies and malformed expectations are refused
  grading   numbers read every plausible way within tolerance (and their "also" forms), offers (main-loop answers
            count), tools, text, files, offline tool errors, skipped cases
  offline   the scripted model calls the agents' real tools: no case fails, the values are not matched by chance
            (a perturbed expectation fails), a missing dependency skips the case
  live      the engine's event stream (scripted here: no engine, no model) is turned into the graded row, hardware
            actions are refused
  report    summary, Markdown report, comparison with a baseline
"""

from __future__ import annotations

import copy
import json
import json as json_module
import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[4]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("eval")

import run_agent_eval as ev  # noqa: E402


@pytest.fixture(scope="module")
def cases():
    return ev.load_cases()


@pytest.fixture(scope="module")
def offline_rows(cases):
    return ev.run_offline(cases)


def _case(**expect):
    return {"id": "x-1", "agent": "chemistry", "lang": "en", "message": "m", "expect": expect}


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #

def test_every_domain_agent_has_valid_cases_in_both_languages(cases):
    from engine.domains.framework import registry

    assert ev.validate_cases(cases) == []
    by_agent: dict[str, list[dict]] = {}
    for case in cases:
        by_agent.setdefault(case["agent"], []).append(case)
    missing = registry.domain_names() - set(by_agent)
    assert not missing, f"domain agents without eval/agents/<name>/cases.jsonl: {sorted(missing)}"
    for agent, own in by_agent.items():
        assert 5 <= len(own) <= 15, agent
        assert {case["lang"] for case in own} == {"it", "en"}, agent
    assert sum(1 for case in cases if case.get("offline")) >= 120          # most cases run their tools offline
    assert all(case["id"].strip() for case in cases)


def test_validation_refuses_bad_cases(tmp_path):
    folder = tmp_path / "chemistry"
    folder.mkdir()
    bad = [
        {"id": "a", "lang": "fr", "message": "", "expect": {"tools_any": ["ghost_tool"], "numbers": [{"value": 1}]}},
        {"id": "a", "lang": "it", "message": "m", "attachments": ["missing.csv"], "needs": ["warp_drive"],
         "expect": {"offered": True}, "offline": [{"tool": "read_file", "arguments": {}}]},
        {"id": "b", "lang": "en", "message": "m", "expect": {"bogus": 1, "text_any": ["x"]}, "extra": 1},
    ]
    (folder / "cases.jsonl").write_text("\n".join(json.dumps(case) for case in bad), encoding="utf-8")
    (tmp_path / "ghost").mkdir()
    (tmp_path / "ghost" / "cases.jsonl").write_text(json.dumps({"id": "g", "lang": "it", "message": "m",
                                                                "expect": {"text_any": ["x"]}}), encoding="utf-8")
    problems = "\n".join(ev.validate_cases(ev.load_cases(tmp_path), tmp_path))
    for expected in ("lang must be it or en", "no message", "'ghost_tool', not a tool of the chemistry agent",
                     "has no tol / rel_tol", "duplicate id", "attachment missing.csv", "need 'warp_drive'",
                     "only the chemistry agent's own tools run offline", "no machine-checkable outcome",
                     "unknown expectations ['bogus']", "unknown keys ['extra']", "unknown agent 'ghost'"):
        assert expected in problems, expected


# --------------------------------------------------------------------------- #
# Grading
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, value, tol", [
    ("pH = 2,88", 2.88, 0.001), ("pH = 2.88.", 2.88, 0.001), ("1.234,5 kg", 1234.5, 0.01), ("1,234.5 kg", 1234.5, 0.01),
    ("12 345 m", 12345, 0.1), ("about 2.5e-3 M", 0.0025, 1e-9), ("1,5 × 10^8 UFC/mL", 1.5e8, 1),
    ("1.5 x 10⁸ CFU", 1.5e8, 1), ("Δv −21,04 €", -21.04, 0.001), ("ratio 4.48:1", 4.48, 0.001),
])
def test_numbers_are_read_every_plausible_way(text, value, tol):
    assert ev.number_found({"value": value, "tol": tol}, text)


def test_number_tolerance_units_and_alternatives():
    assert not ev.number_found({"value": 2.88, "tol": 0.01}, "pH 2.95")
    assert ev.number_found({"value": 100, "rel_tol": 0.01}, "about 100.9")
    assert not ev.number_found({"value": 100, "rel_tol": 0.01}, "about 102")
    assert ev.number_found({"value": 0.12, "tol": 0.002, "also": [12]}, "thickness 12.1 %")   # tol scaled to 0.2
    assert not ev.number_found({"value": 0.12, "tol": 0.002, "also": [12]}, "thickness 12.5 %")
    assert not ev.number_found({"value": 5, "tol": 0, "unit": "kN"}, "5 N")
    assert ev.number_found({"value": 5, "tol": 0, "unit": "kN"}, "R = 5 kN")


def test_grade_checks_offer_tools_text_files():
    case = _case(tools_any=["chem_compute"], tools_none=["chem_plot"], numbers=[{"value": 2.88, "tol": 0.01}],
                 text_any=["acetic"], text_none=["I guess"], files=["*.png"])
    good = {"offered": ["chemistry"], "delegated": ["chemistry"], "tools": ["chem_compute"],
            "answer": "Acetic acid: pH 2.88", "files": ["titration.PNG"]}
    row = ev.grade(case, good)
    assert row["passed"] and all(v is not False for v in row["checks"].values())
    bad = dict(good, tools=["chem_compute", "chem_plot"], answer="I guess pH 3", files=[], delegated=["physics"])
    row = ev.grade(case, bad)
    failed = {k for k, v in row["checks"].items() if v is False}
    assert failed == {"delegated", "tools_none", "numbers", "text_any", "text_none", "files"}
    assert row["missing_numbers"] == [2.88] and row["status"] == "failed"


def test_grade_offer_rules_live_offline_and_main_loop():
    case = _case(tools_any=["chem_molar_mass"])
    # live: not offered, not delegated, but answered in the main loop with the agent's own main-loop tool
    row = ev.grade(case, {"offered": [], "delegated": [], "tools": ["chem_molar_mass"], "main_loop": True})
    assert row["passed"] and row["checks"]["offered"] and row["checks"]["delegated"]
    row = ev.grade(case, {"offered": [], "delegated": [], "tools": ["chem_molar_mass"]})
    assert not row["passed"] and row["checks"]["offered"] is False
    # offline: an offer left to the similarity is not graded; a deterministic offer is
    row = ev.grade(case, {"offered": [], "tools": ["chem_molar_mass"]}, live=False)
    assert row["passed"] and row["checks"]["offered"] is None and row["checks"]["delegated"] is None
    near_miss = _case(offered=False, text_any=["x"])
    assert not ev.grade(near_miss, {"offered": ["chemistry"], "ran": False}, live=False)["passed"]
    assert ev.grade(near_miss, {"offered": [], "ran": False}, live=False)["passed"]
    assert ev.grade(case, {"offered": [], "ran": False}, live=False)["status"] == "skipped"   # nothing checkable
    errors = ev.grade(case, {"offered": ["chemistry"], "tools": ["chem_molar_mass"], "errors": ["boom"]}, live=False)
    assert errors["checks"]["tool_errors"] is False and not errors["passed"]


# --------------------------------------------------------------------------- #
# Offline runs
# --------------------------------------------------------------------------- #

def test_offline_run_has_no_failure_and_runs_the_tools(offline_rows):
    failed = [(row["id"], {k for k, v in row["checks"].items() if v is False}, row["errors"])
              for row in offline_rows if row["status"] == "failed"]
    assert failed == []
    ran = [row for row in offline_rows if row["status"] == "passed" and row["checks"]["numbers"] is not None]
    assert len(ran) >= 80                                    # numbers checked against independent values
    summary = ev.summarize(offline_rows)
    assert summary["failed"] == 0 and summary["pass_rate"] == 1.0 and summary["offered_rate"] >= 0.8
    assert set(summary["by_agent"]) == {row["agent"] for row in offline_rows}
    # cases whose optional library is missing on this computer are skipped: count only the ones that ran
    expects_files = [row for row in offline_rows if row["status"] == "passed" and row["checks"]["files"] is not None]
    assert all(row["checks"]["files"] for row in expects_files)
    assert len(expects_files) >= 10


def test_offline_values_are_not_matched_by_chance(cases, offline_rows):
    """Each independent value that passed fails once it is moved by 37 %: the number check is not vacuous."""
    passed = {row["id"]: row for row in offline_rows if row["checks"]["numbers"]}
    checked = 0
    for case in cases:
        row = passed.get(case["id"])
        if row is None:
            continue
        for number in case["expect"]["numbers"]:
            moved = dict(number, value=number["value"] * 1.37 + 0.37, also=[])
            assert not ev.number_found(moved, row["answer"]), (case["id"], number)
            checked += 1
    assert checked >= 100


def test_missing_dependency_skips_and_unknown_failure_fails(cases, monkeypatch, tmp_path):
    from engine.domains.framework import registry
    from engine.tools.framework.base import ToolResult

    case = next(c for c in cases if c["id"] == "chem-ph-acetic")
    tool_class = type(ev.own_tools(registry.get("chemistry"))["chem_compute"])

    async def missing(self, arguments, context):
        return ToolResult.failure("RDKit is not installed: ask the user to install it (structures). On Linux: `x`")

    monkeypatch.setattr(tool_class, "run", missing)
    row = ev.run_offline_case(case, tmp_path)
    assert row["status"] == "skipped" and "RDKit" in row["note"]

    async def broken(self, arguments, context):
        raise RuntimeError("boom")

    monkeypatch.setattr(tool_class, "run", broken)
    row = ev.run_offline_case(case, tmp_path)
    assert row["status"] == "failed" and row["checks"]["tool_errors"] is False and "boom" in row["errors"][0]


def test_offline_attachments_are_copies_and_data_stays_in_the_temporary_folder(cases, tmp_path):
    case = next(c for c in cases if c["id"] == "fab-gcode-size")
    original = (ev.CASES_DIR / "fabrication" / "files" / "square.gcode").read_bytes()
    row = ev.run_offline_case(case, tmp_path)
    assert row["passed"]
    assert (tmp_path / "workspace").is_dir()
    assert (ev.CASES_DIR / "fabrication" / "files" / "square.gcode").read_bytes() == original


# --------------------------------------------------------------------------- #
# Live (scripted event stream: no engine, no model)
# --------------------------------------------------------------------------- #

class _Response:
    def __init__(self, payload=None, lines=None):
        self.payload, self.lines = payload or {}, lines or []

    def json(self):
        return self.payload

    def raise_for_status(self):
        return None

    def iter_lines(self):
        yield from self.lines

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Client:
    def __init__(self, events, offered):
        self.events, self.offered = events, offered
        self.posts, self.deleted, self.chat_body = [], [], None

    def post(self, url, json=None, data=None, files=None):
        self.posts.append((url, json, data, files and list(files)))
        if url.endswith("/api/conversations"):
            return _Response({"id": "c1"})
        if url.endswith("/api/files/upload"):
            return _Response({"id": "f1"})
        return _Response({})

    def stream(self, method, url, json=None, timeout=None):
        self.chat_body = json
        return _Response(lines=["data: " + json_module.dumps(event) for event in self.events])

    def get(self, url):
        if url.endswith("/run/r1"):
            return _Response({"timeline": [{"data": {"type": "on_demand_agents",
                                                     "offered": [{"name": n} for n in self.offered]}}]})
        return _Response({"runs": [{"id": "r1"}]})

    def delete(self, url):
        self.deleted.append(url)


def test_live_runner_reads_the_stream_and_refuses_hardware_actions(cases):
    case = copy.deepcopy(next(c for c in cases if c["id"] == "cameras-onvif-file"))
    events = [
        {"type": "tool_call", "call_id": "d1", "name": "delegate_task", "arguments": {"agent": "cameras", "task": "t"}},
        {"type": "tool_call", "call_id": "t1", "name": "camera_read_events", "arguments": {}, "agent": "cameras"},
        {"type": "tool_result", "call_id": "t1", "name": "camera_read_events", "output": "...", "ok": True,
         "agent": "cameras", "attachments": [{"name": "events.csv"}]},
        {"type": "permission_request", "request_id": "p1", "tool": "camera_ptz"},
        {"type": "permission_request", "request_id": "p2", "tool": "camera_export"},
        {"type": "tool_result", "call_id": "d1", "name": "delegate_task", "output": "[Delegation outcome] ok"},
        {"type": "token", "text": "Motion at 22:14 and "}, {"type": "token", "text": "03:02 UTC."},
        {"type": "done"},
    ]
    client = _Client(events, ["cameras"])
    runner = ev.LiveRunner(client, "http://engine", "m", "normal", "allow", mention=True)
    row = runner.run(case)
    assert row["passed"], row
    assert row["tools"] == ["camera_read_events"] and row["ran"] == ["camera_read_events"]
    assert row["files"] == ["events.csv"] and row["reports"] == ["[Delegation outcome] ok"]
    assert client.chat_body["message"].startswith("@cameras ") and client.chat_body["attachment_ids"] == ["f1"]
    decisions = {url.rsplit("/", 1)[-1]: body["decision"] for url, body, *_ in client.posts if "/permissions/" in url}
    assert decisions == {"p1": "deny", "p2": "allow_once"} and "denied: camera_ptz" in row["note"]
    assert client.deleted == ["http://engine/api/conversations/c1"]               # the temporary chat is removed


def test_live_runner_counts_a_main_loop_answer(cases):
    case = next(c for c in cases if c["id"] == "music-frequency-c5")
    events = [{"type": "tool_call", "call_id": "t1", "name": "music_theory", "arguments": {}, "agent": None},
              {"type": "token", "text": "C5 = 523,25 Hz"}, {"type": "done"}]
    row = ev.LiveRunner(_Client(events, []), "http://e", "m", "normal", "deny", mention=False).run(case)
    assert row["passed"] and row["checks"]["delegated"] and row["tools"] == ["music_theory"]


# --------------------------------------------------------------------------- #
# Results and report
# --------------------------------------------------------------------------- #

def test_report_baseline_and_comparison(tmp_path):
    rows_before = [ev.grade(_case(text_any=["a"]), {"offered": ["chemistry"], "answer": "a"}, live=False),
                   dict(ev.grade(_case(text_any=["b"]), {"offered": ["chemistry"], "answer": "x"}, live=False), id="x-2")]
    rows_now = [dict(rows_before[0], status="failed", passed=False), dict(rows_before[1], status="passed", passed=True)]
    before = {"mode": "offline", "date": "d", "summary": ev.summarize(rows_before), "cases": rows_before}
    now = {"mode": "live", "date": "d2", "model": "m", "effort": "normal", "label": "after",
           "summary": ev.summarize(rows_now), "cases": rows_now}
    (tmp_path / "agents_20261010_000000_base.json").write_text(json.dumps(before), encoding="utf-8")
    assert ev.find_baseline("base", tmp_path)["date"] == "d" and ev.find_baseline("nope", tmp_path) is None
    comparison = ev.compare(before, now)
    assert "| chemistry | 0.5 | 0.5 |" in comparison
    assert "Broke since the baseline: x-1" in comparison and "Fixed since the baseline: x-2" in comparison
    text = ev.report(now, comparison)
    assert "| chemistry | 2 | 1 | 1 | 0 | 0.5 |" in text and "## Failed cases" in text and "**x-1**" in text
    assert "## Compared with the baseline" in text
    assert ev.result_path("lbl", tmp_path).name.startswith("agents_") and ev.result_path("lbl", tmp_path).name.endswith(
        "_lbl.json")


def test_main_validate_and_offline_for_one_agent(capsys, monkeypatch, tmp_path):
    assert ev.main(["--validate-cases"]) == 0
    assert "cases of" in capsys.readouterr().out
    monkeypatch.setattr(ev, "RESULTS_DIR", tmp_path)
    assert ev.main(["--offline", "--agent", "electronics", "--label", "t"]) == 0
    saved = list(tmp_path.glob("agents_*_t.json"))
    assert len(saved) == 1 and saved[0].with_suffix(".md").exists()
    assert json.loads(saved[0].read_text())["summary"]["by_agent"].keys() == {"electronics"}


# --------------------------------------------------------------------------- #
# The hand-off: delegation metrics added to the report (scripts/eval/agent_eval_metrics.py)
# --------------------------------------------------------------------------- #

def _live_row(agent, delegated, source, tier="", main_loop=False, seconds=1.0):
    case = {"id": f"{agent}-{len(delegated)}-{source or 'none'}", "agent": agent, "lang": "en", "message": "m",
            "expect": {"text_any": ["ok"]}}
    row = ev.grade(case, {"offered": [agent], "delegated": delegated, "tools": [], "answer": "ok",
                          "main_loop": main_loop}, live=True)
    row["delegation_source"], row["gate_tier"], row["seconds"] = source, tier, seconds
    return row


def test_delegation_metrics_are_added_per_agent_and_overall():
    import agent_eval_metrics as metrics

    rows = [_live_row("chemistry", ["chemistry"], "model", "A"), _live_row("chemistry", [], "", "B"),
            _live_row("chemistry", ["physics"], "harness", "B"), _live_row("physics", ["physics"], "harness", "A"),
            _live_row("physics", [], "", "C", main_loop=True)]
    summary = ev.summarize(rows)
    assert summary["delegation_realised_rate"] == 0.8 and summary["correct_agent_rate"] == 0.75
    assert summary["delegations_by_model"] == 1 and summary["delegations_by_harness"] == 2
    assert summary["gate_tiers"] == {"A": 2, "B": 2, "C": 1}
    chemistry = summary["by_agent"]["chemistry"]
    assert chemistry["delegation_realised_rate"] == 0.667 and chemistry["correct_agent_rate"] == 0.5
    assert summary["by_agent"]["physics"]["delegations_by_harness"] == 1
    for key in ("cases", "passed", "failed", "skipped", "pass_rate", "seconds_per_case", "offered_rate", "by_check"):
        assert key in summary                                                   # nothing renamed
    offline = ev.summarize([ev.grade({"id": "o", "agent": "chemistry", "lang": "en", "message": "m",
                                      "expect": {"text_any": ["a"]}}, {"offered": ["chemistry"], "answer": "a"},
                                     live=False)])
    assert offline["delegation_realised_rate"] is None and offline["delegations_by_model"] == 0
    assert metrics.delegation_source(["x"], "") == "model" and metrics.delegation_source([], "harness") == ""
    assert metrics.delegation_source(["x"], "harness") == "harness"


def test_run_view_facts_and_comparison_with_an_older_baseline(tmp_path):
    import agent_eval_metrics as metrics

    view = {"timeline": [
        {"data": {"type": "on_demand_agents", "offered": [{"name": "mathematics"}, {"name": "physics"}]}},
        {"data": {"type": "agent_gate", "tier": "A", "chosen": "mathematics", "run": ""}},
        {"data": {"type": "agent_gate", "tier": "C", "run": "mathematics"}},            # a run's helper decision
        {"data": {"type": "harness_delegation", "agent": "mathematics"}},
    ]}
    assert metrics.run_view_facts(view) == (["mathematics", "physics"], "harness", "A")
    assert metrics.run_view_facts({"timeline": [{"data": {"type": "other"}}]}) == ([], "", "")
    now_rows = [_live_row("chemistry", ["chemistry"], "model", "A")]
    old_rows = [dict(ev.grade({"id": now_rows[0]["id"], "agent": "chemistry", "lang": "en", "message": "m",
                               "expect": {"text_any": ["ok"]}}, {"offered": ["chemistry"], "delegated": ["chemistry"],
                                                                 "answer": "ok"}, live=True), seconds=2.0)]
    before = {"mode": "live", "date": "d", "summary": ev.summarize(old_rows), "cases": old_rows}
    for key in metrics.DELEGATION_METRICS[:4]:
        before["summary"].pop(key, None)                        # a baseline saved before these fields existed
        before["summary"]["by_agent"]["chemistry"].pop(key, None)
    now = {"mode": "live", "date": "d2", "model": "m", "effort": "normal", "label": "after",
           "summary": ev.summarize(now_rows), "cases": now_rows}
    comparison = ev.compare(before, now)
    assert "| delegation_realised_rate | None | 1.0 |" in comparison
    assert "| delegations_by_model | None | 1 |" in comparison
    assert "| chemistry: realised / correct agent | None / None | 1.0 / 1.0 |" in comparison
    assert "| seconds_per_case | 2.0 | 1.0 |" in comparison
    text = ev.report(now, comparison)
    assert "Delegation: realised 1.0 · correct agent 1.0 · by the model 1 · by CarlEgid 0 · gate tiers A 1" in text


def test_live_runner_reads_who_delegated(cases):
    case = next(c for c in cases if c["id"] == "music-frequency-c5")

    class _GateClient(_Client):
        def get(self, url):
            if url.endswith("/run/r1"):
                return _Response({"timeline": [
                    {"data": {"type": "on_demand_agents", "offered": [{"name": "music"}]}},
                    {"data": {"type": "agent_gate", "tier": "A", "chosen": "music"}},
                    {"data": {"type": "harness_delegation", "agent": "music"}}]})
            return _Response({"runs": [{"id": "r1"}]})

    events = [{"type": "tool_call", "call_id": "d1", "name": "delegate_task",
               "arguments": {"agent": "music", "task": "t"}},
              {"type": "tool_result", "call_id": "d1", "name": "delegate_task", "output": "[Delegation outcome] ok"},
              {"type": "token", "text": "C5 = 523,25 Hz"}, {"type": "done"}]
    row = ev.LiveRunner(_GateClient(events, ["music"]), "http://e", "m", "normal", "deny", mention=False).run(case)
    assert row["delegated"] == ["music"] and row["delegation_source"] == "harness" and row["gate_tier"] == "A"
    plain = ev.LiveRunner(_Client(events, ["music"]), "http://e", "m", "normal", "deny", mention=False).run(case)
    assert plain["delegation_source"] == "model" and plain["gate_tier"] == ""


def test_run_view_facts_reads_flattened_decisions():
    """The live run page now puts a decision's fields on the event itself (no "data" key): offers were read as []."""
    from scripts.eval.agent_eval_metrics import run_view_facts

    view = {"timeline": [
        {"kind": "decision", "type": "on_demand_agents", "offered": [{"name": "mathematics"}, {"name": "physics"}]},
        {"kind": "decision", "type": "agent_gate", "tier": "A mathematics auto"},
        {"kind": "decision", "type": "harness_delegation"},
    ]}
    offered, source, tier = run_view_facts(view)
    assert offered == ["mathematics", "physics"] and tier == "A mathematics auto" and source
    nested = {"timeline": [{"data": {"type": "on_demand_agents", "offered": [{"name": "julia"}]}}]}
    assert run_view_facts(nested)[0] == ["julia"]
