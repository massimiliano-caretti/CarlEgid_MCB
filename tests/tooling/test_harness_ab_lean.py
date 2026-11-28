"""
Arm L of the harness A/B (CarlEgid with its lean coding harness) and the heat pause, with fakes only: the arm's
request field, the proof from the run record and the traces that the lean path ran, the lean verdict (L against A,
distance from B), its report section, the planner's lean prior, the settable heat pause and the minutes the pauses
took, and the dry run of the owner's A,L,B command end to end.
"""

from __future__ import annotations

import json

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("eval", "bench")

import harness_ab as cli  # noqa: E402
import harness_ab_arms as arms_mod  # noqa: E402
import harness_ab_decision as decision  # noqa: E402
import harness_ab_lean as lean  # noqa: E402
import harness_ab_planner as planner  # noqa: E402
from harness_ab_guard import VirtualClock  # noqa: E402
from harness_ab_heat import FakeSensor, HeatPolicy, cool_down  # noqa: E402
from harness_ab_report import pause_line, write_summary  # noqa: E402

NIGHT = ["--arms", "A,L,B", "--today-model", "qwen3.5:9b", "--big-model", "qwen3.5:9b", "--no-adapters",
         "--budget-minutes", "120"]


def nine_b() -> dict:
    return arms_mod.catalogue(today_model="qwen3.5:9b", big="qwen3.5:9b", adapters=False)


# --------------------------------------------------------------------------- the arm and its proof

def test_arm_l_is_today_with_the_lean_harness_for_its_turn_only():
    arms = nine_b()
    assert arms["L"].chat_fields() == {"model": "qwen3.5:9b", "harness": "lean"}
    assert arms["A"].chat_fields() == {"model": "qwen3.5:9b"}                 # A keeps the engine's own harness
    assert {arms[n].residency for n in "ALB"} == {arms_mod.SMALL_RESIDENCY}   # one model loaded, no switch
    assert arms["L"].expected_tools == arms_mod.CARLEGID_TOOLS
    assert "L" not in cli.build_parser().parse_args([]).arms.split(",")      # the default arms are unchanged


def test_engine_turn_body_of_arm_l_carries_the_harness_field():
    from harness_ab_live import EngineRunner

    class Task:
        prompt = "fix it"

    body = EngineRunner(None, "http://e", None, max_steps=40).body(nine_b()["L"], Task(), "c1", 600)
    assert body["harness"] == "lean" and "tool_dialect" not in body and body["model"] == "qwen3.5:9b"


def test_run_profile_reads_the_state_part_then_the_decision():
    assert lean.run_profile({"state": {"harness": {"profile": "lean", "kind": "change"}}}) == "lean"
    view = {"state": {}, "timeline": [{"kind": "decision", "type": "harness", "harness": "lean"},
                                      {"kind": "model_call", "type": "harness"}]}
    assert lean.run_profile(view) == "lean"
    assert lean.run_profile({"state": {}, "timeline": []}) is None and lean.run_profile(None) is None


def test_read_run_profile_from_the_saved_run_json(tmp_path):
    assert lean.read_run_profile(tmp_path) is None
    (tmp_path / "run.json").write_text(json.dumps({"state": {"harness": {"profile": "full"}}}), encoding="utf-8")
    assert lean.read_run_profile(tmp_path) == "full"
    (tmp_path / "run.json").write_text("{not json", encoding="utf-8")
    assert lean.read_run_profile(tmp_path) is None


def test_full_only_markers_are_never_lean_tools():
    assert lean.FULL_ONLY_TOOLS and not lean.FULL_ONLY_TOOLS & lean.LEAN_TOOLS
    assert {"find_tools", "delegate_task", "update_todos"} <= lean.FULL_ONLY_TOOLS


def test_integrity_proves_the_lean_path_ran():
    arm, models = nine_b()["L"], {"qwen3.5:9b"}
    tools = {"read_file", "edit_file", "run_tests"}
    assert arms_mod.integrity_problem(arm, models, tools, "lean") == ""
    assert "harness field not applied" in arms_mod.integrity_problem(arm, models, tools, "full")
    assert "does not say which coding harness" in arms_mod.integrity_problem(arm, models, tools, None)
    assert "full-harness tools: find_tools" in arms_mod.integrity_problem(arm, models, tools | {"find_tools"}, "lean")
    assert arms_mod.integrity_problem(nine_b()["A"], models, tools | {"find_tools"}, None) == ""   # A: unchecked


# --------------------------------------------------------------------------- the lean verdict

CATS = {"t1": "bugfix", "t2": "bugfix", "t3": "shell", "t4": "shell"}


def rows_of(results: dict[str, dict[str, bool]]) -> list[dict]:
    return [{"task": task, "category": CATS[task], "arm": arm, "status": "graded", "passed": ok,
             "seconds": {"A": 400, "L": 250, "B": 180}[arm], "tokens_in": {"A": 95000, "L": 30000, "B": 6000}[arm]}
            for task, by_arm in results.items() for arm, ok in by_arm.items()]


def test_lean_matches_a_and_closes_part_of_the_gap_to_b():
    results = {"t1": {"A": True, "L": True, "B": True}, "t2": {"A": False, "L": True, "B": True},
               "t3": {"A": False, "L": False, "B": True}, "t4": {"A": True, "L": True, "B": True}}
    found = decision.decide(rows_of(results), ["A", "L", "B"], CATS)
    verdict = found["lean"]
    assert verdict["matches_A"] and verdict["categories_behind_A"] == [] and verdict["tasks_lost_to_A"] == []
    assert [(r["category"], r["vs_A"], r["behind_B"]) for r in verdict["categories"]] == [
        ("bugfix", "beats", 0), ("shell", "matches", 1)]
    assert verdict["passes"] == {"A": 2, "L": 3, "B": 4} and verdict["gap_closed"] == 0.5
    assert verdict["only_B_solved"] == ["t3"] and verdict["mean_s"]["L"] == 250
    assert [p["pair"] for p in found["pairs"]] == ["L vs A", "L vs B"]
    assert found["verdicts"] == [] and not found["combined_on"] and found["routing"]   # no C / D: routing only


def test_lean_behind_a_in_a_category_or_losing_a_task_does_not_match():
    results = {"t1": {"A": True, "L": False, "B": True}, "t2": {"A": False, "L": True, "B": False},
               "t3": {"A": True, "L": False, "B": False}, "t4": {"A": False, "L": False, "B": False}}
    verdict = decision.decide(rows_of(results), ["A", "L", "B"], CATS)["lean"]
    assert not verdict["matches_A"] and verdict["categories_behind_A"] == ["shell"]
    assert verdict["tasks_lost_to_A"] == ["t1", "t3"] and verdict["gap_closed"] is None     # B not ahead of A
    tolerated = decision.decide(rows_of({"t1": results["t1"], "t2": results["t2"]}), ["A", "L", "B"], CATS,
                                tolerance=1)["lean"]
    assert tolerated["matches_A"] and tolerated["tasks_lost_to_A"] == ["t1"]


def test_no_lean_verdict_without_l_and_the_combined_rule_is_unchanged():
    results = {"t1": {"A": True, "B": False, "C": True}, "t3": {"A": False, "B": True, "C": True}}
    rows = [{"task": t, "category": CATS[t], "arm": a, "status": "graded", "passed": ok, "seconds": 10}
            for t, by in results.items() for a, ok in by.items()]
    found = decision.decide(rows, ["A", "B", "C"], CATS)
    assert found["lean"] is None and found["combined_on"] and found["combined_arm"] == "C"


def summary_of(found: dict, arms: str) -> dict:
    return {"label": "t", "ended": "every planned task done", "budget_s": 7200, "used_s": 3600, "runs": 12,
            "arms": {a: {"kind": "engine", "model": "m", "label": a} for a in arms}, "dropped_arms": {},
            "decision": found, "pauses": {"heat": {"count": 3, "seconds": 1260, "rule": "paused at >= 92 °C"},
                                          "chat": {"count": 1, "seconds": 120}}}


def test_report_has_the_lean_section_the_routing_rule_and_the_pause_minutes(tmp_path):
    results = {"t1": {"A": True, "L": True, "B": True}, "t3": {"A": False, "L": False, "B": True}}
    write_summary(tmp_path / "s.md", summary_of(decision.decide(rows_of(results), ["A", "L", "B"], CATS), "ALB"))
    text = (tmp_path / "s.md").read_text()
    assert "## Lean verdict (L against A and B)" in text and "Lean matches A only if" in text
    assert "**Lean matches or beats A**" in text and "B - L = +1 pass(es) overall" in text
    assert "A-B gap closed: 0%" in text and "Combined ON only if" not in text and "Combined not ON" not in text
    assert "heat 3 (21 min), paused at >= 92 °C; chat 1 (2 min): 23 min lost to pauses." in text


def test_report_keeps_the_combined_rule_when_c_runs(tmp_path):
    rows = [{"task": "t1", "category": "bugfix", "arm": a, "status": "graded", "passed": a != "C", "seconds": 1}
            for a in "ABC"]
    write_summary(tmp_path / "s.md", summary_of(decision.decide(rows, ["A", "B", "C"], CATS), "ABC"))
    text = (tmp_path / "s.md").read_text()
    assert "Combined ON only if" in text and "**Combined not ON.**" in text and "Lean verdict" not in text


# --------------------------------------------------------------------------- the planner and the heat pause

def test_planner_lean_prior_sits_between_carlegid_and_the_harness():
    speeds = {arms_mod.SMALL_RESIDENCY: planner.Speeds(20.0, 800.0, 35.0)}
    estimator, arms = planner.Estimator(speeds), nine_b()
    a, l_, b = (estimator.formula(arms[n], 4.0) for n in "ALB")
    assert b < l_ < a
    assert planner.Estimator(speeds, {"engine": planner.PRIORS["engine"]}).formula(arms["L"], 4.0) == a   # fallback


def test_heat_pause_waits_until_below_the_resume_threshold():
    clock = VirtualClock()
    policy = HeatPolicy(pause_at_c=85, resume_at_c=75, poll_s=30)
    assert cool_down(policy, FakeSensor([90, 82, 76, 74]), clock, say=lambda text: None) == 90 and clock.now() == 90
    assert cool_down(policy, FakeSensor([84]), clock, say=lambda text: None) == 0           # below the start
    assert cool_down(policy, lambda: None, clock, say=lambda text: None) == 0               # no sensor


def test_heat_pause_is_bounded_by_its_maximum_and_the_deadline():
    said: list[str] = []
    hot = FakeSensor([95] * 100)
    clock = VirtualClock()
    assert cool_down(HeatPolicy(max_wait_s=60, poll_s=25), hot, clock, said.append) == 60
    assert "the block starts anyway" in said[-1]
    assert cool_down(HeatPolicy(poll_s=30), hot, VirtualClock(), said.append, limit_s=45) == 45
    assert cool_down(HeatPolicy(enabled=False), hot, VirtualClock(), said.append) == 0
    with pytest.raises(ValueError, match="resumes at 90"):
        HeatPolicy(pause_at_c=85, resume_at_c=90)


def test_pause_line_without_pauses():
    assert pause_line({}) == "Pauses: heat 0 (0 min); chat 0 (0 min): 0 min lost to pauses."


# --------------------------------------------------------------------------- the dry run of the owner's command

def dry(tmp_path, *extra: str) -> tuple[dict, list[dict]]:
    out = tmp_path / "out"
    assert cli.main(["--dry-run", "--out", str(out), *NIGHT, *extra]) == 0
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text().splitlines()] \
        if (out / "rows.jsonl").exists() else []
    return json.loads((out / "summary.json").read_text()), rows


def test_the_owners_command_gives_a_plan(tmp_path):
    summary, rows = dry(tmp_path, "--calibrate-only")
    plan = json.loads((tmp_path / "out" / "plan.json").read_text())
    assert rows == [] and summary["ended"] == "calibrate-only"
    assert plan["arms"] == ["A", "L", "B"] and plan["tasks"] and plan["switches"] == 0
    assert plan["estimate_s"] <= 120 * 60 and "scenarios" not in summary        # no 27B: no 27B speed table


def test_dry_run_with_lean_heat_and_chat_pauses(tmp_path):
    # poll 1 (the first block's guard) and 2 see a chat: two polls of 15 s; 95, 90, 85 are hot, 79 < 82: 3 polls of 30 s
    summary, rows = dry(tmp_path, "--fake-temps", "95,90,85,79", "--heat-resume-c", "82", "--fake-busy-at", "1",
                        "--fake-busy-at", "2")
    assert {r["harness"] for r in rows if r["arm"] == "L"} == {"lean"}
    assert {r["harness"] for r in rows if r["arm"] == "A"} == {"full"}
    assert all("harness" not in r for r in rows if r["arm"] == "B")
    heat, chat = summary["pauses"]["heat"], summary["pauses"]["chat"]
    assert heat["count"] == 1 and heat["seconds"] == 90 and "until < 82 °C" in heat["rule"]
    assert chat["count"] == 1 and chat["seconds"] == 30
    assert summary["decision"]["lean"] is not None and summary["used_s"] <= 120 * 60
    text = (tmp_path / "out" / "summary.md").read_text()
    assert "## Lean verdict (L against A and B)" in text and "2 min lost to pauses." in text


def test_dry_run_drops_arm_l_when_the_harness_field_is_ignored(tmp_path):
    summary, _ = dry(tmp_path, "--fake-broken-arm", "L")
    assert "L" in summary["dropped_arms"] and "harness field not applied" in summary["dropped_arms"]["L"]
    assert summary["decision"]["lean"] is None


def test_the_heat_thresholds_are_checked(capsys):
    assert cli.main(["--dry-run", *NIGHT, "--heat-pause-c", "70", "--heat-resume-c", "80"]) == 2
    assert "resumes at 80" in capsys.readouterr().out


class FakeAnswer:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class FakeClient:
    def __init__(self, chat_fields: list[str]):
        self.answers = {"/v1/models": {"data": [{"id": "qwen3.5:9b"}]},
                        "/openapi.json": {"components": {"schemas": {"ChatBody": {"properties": {
                            name: {} for name in ["message", *chat_fields]}}}}}}

    def get(self, url: str, timeout: float = 0):
        return FakeAnswer(self.answers[url.removeprefix("http://e")])


def test_preflight_leaves_out_l_when_the_engine_takes_no_harness_field(capsys):
    args = cli.build_parser().parse_args(NIGHT)
    arms = [nine_b()[n] for n in "ALB"]
    keep, problems = cli.preflight(FakeClient([]), "http://e", arms, args)
    assert [a.name for a in keep] == ["A", "B"] and problems == [] and "no harness field" in capsys.readouterr().out
    keep, _ = cli.preflight(FakeClient([cli.HARNESS_FIELD]), "http://e", arms, args)
    assert [a.name for a in keep] == ["A", "L", "B"]
