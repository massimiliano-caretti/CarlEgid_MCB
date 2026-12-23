"""
OFF-Q: one decision rule for every trial wrapper (scripts/trials/trial_rule.py, the lab's LAB-2c rule). A wrapper
that writes "adopt" or "keep_off" by itself fails here twice: statically (no such literal outside the rule, the
contract and the adopter) and at run time (verdicts.row / standins.verdict refuse a decided row whose reason is not
the rule's line).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("trials")
import measure_queue  # noqa: E402
import standins  # noqa: E402
import trial_plan as plan  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

TRIALS = Path(__file__).resolve().parents[2] / "scripts" / "trials"
OWNERS = {"trial_rule.py", "verdicts.py", "adopt.py"}      # the rule, the contract, the adopter (reads verdicts)
DECIDED = {"adopt", "keep_off"}


def _lone_decisions(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and node.body and isinstance(node.body[0], ast.Expr)
                  and isinstance(node.body[0].value, ast.Constant)}
    compared = {id(side) for node in ast.walk(tree) if isinstance(node, ast.Compare)
                for side in (node.left, *node.comparators)}
    compared |= {id(node.slice) for node in ast.walk(tree) if isinstance(node, ast.Subscript)}   # counts["adopt"]
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in DECIDED and id(node) not in docstrings | compared:
            found.append(f"{path.name}:{node.lineno} literal {node.value!r}")
        elif isinstance(node, ast.Attribute) and node.attr in ("ADOPT", "KEEP_OFF") and id(node) not in compared:
            found.append(f"{path.name}:{node.lineno} {node.attr} outside a comparison")
    return found


def test_no_wrapper_decides_alone():
    wrappers = sorted(path for path in TRIALS.rglob("*.py") if path.name not in OWNERS)
    assert len(wrappers) > 30
    found = [item for path in wrappers for item in _lone_decisions(path)]
    assert not found, "decide with trial_rule (OFF-Q): " + "; ".join(found)


def test_the_scan_catches_a_lone_decision(tmp_path):
    lone = tmp_path / "trial_lone.py"
    lone.write_text('def verdict(ok):\n    """adopt when ok"""\n    return "adopt" if ok else "keep_off"\n')
    assert len(_lone_decisions(lone)) == 2


def test_a_lone_row_is_refused_at_run_time():
    with pytest.raises(ValueError, match="trial_rule"):
        vd.row("x.y", "t", "adopt", "faster, so on")
    with pytest.raises(ValueError, match="trial_rule"):
        standins.verdict("x.y", "t", "keep_off", "slower", "")
    assert vd.row("x.y", "t", "not_measured", "no run")["verdict"] == "not_measured"
    assert trial_rule.row("x.y", "t", no_loss=True, gain=True)["verdict"] == "adopt"


@pytest.mark.parametrize("measures, verdict", [
    ({"no_loss": True, "gain": True}, "adopt"),
    ({"no_loss": True, "gain": False}, "keep_off"),
    ({"no_loss": False}, "keep_off"),                      # a loss alone keeps it off: quality first
    ({"no_loss": False, "gain": True}, "keep_off"),        # never traded for a gain
    ({"no_loss": True}, "not_measured"),
    ({"gain": True}, "not_measured"),                      # a gain without the quality answer decides nothing
    ({}, "not_measured"),
    ({"both": True}, "adopt"), ({"both": False}, "keep_off"),
    ({"no_loss": True, "gain": True, "opt_in": True}, "keep_off"),
])
def test_the_rule_quality_first(measures, verdict):
    kind, reason = trial_rule.decide(figure="the figure", **measures)
    assert kind == verdict and reason.startswith(trial_rule.RULE) and reason.endswith("; the figure")
    assert f"-> {verdict}" in reason


def test_counts_cite_the_lab_rule_numbers():
    # the LAB-2c counterexample: a faster arm with a lower pass rate never wins
    on, off = trial_rule.counts(8, 6, 8 * 180), trial_rule.counts(8, 8, 8 * 900)
    kind, reason = trial_rule.decide(on=on, off=off)
    assert kind == "keep_off" and "pass 6/8 vs 8/8" in reason and "(pass_rate)" in reason
    # equal quality on a few runs: non-inferiority is not shown, it stays off with the bound cited
    kind, reason = trial_rule.decide(on=trial_rule.counts(4, 4, 400), off=trial_rule.counts(4, 4, 4000))
    assert kind == "keep_off" and "NI upper" in reason
    # enough runs, no loss, many more solutions per hour: adopt
    kind, reason = trial_rule.decide(on=trial_rule.counts(64, 64, 64 * 180), off=trial_rule.counts(64, 64, 64 * 900))
    assert kind == "adopt" and "per hour p" in reason
    kind, _ = trial_rule.decide(on=trial_rule.counts(0, 0, 0), off=trial_rule.counts(0, 0, 0), needed=1)
    assert kind == "not_measured"


@pytest.mark.parametrize("measures", [
    {"no_loss": True, "gain": True}, {"no_loss": False}, {"both": True}, {"opt_in": True, "no_loss": True},
    {"on": trial_rule.counts(64, 64, 64 * 180), "off": trial_rule.counts(64, 64, 64 * 900)},
])
def test_a_broken_baseline_is_never_a_verdict(measures):
    """The baseline gate: whatever the other arm shows, a baseline that could not run what the trial compares is
    not measured (RT-10 2026-12-23: vLLM and Strata never started in the OFF arm, and 'keep_off' came out)."""
    kind, reason = trial_rule.decide(baseline="switch to vllm: 0/18 in the baseline arm", figure="f", **measures)
    assert kind == "not_measured" and trial_rule.UNAVAILABLE in reason and "vllm: 0/18" in reason
    assert reason.startswith(trial_rule.RULE) and reason.endswith("; f")
    assert vd.row("x.y", "t", kind, reason)["verdict"] == "not_measured"


def test_baseline_gap_words_an_action_the_baseline_never_completed():
    assert trial_rule.baseline_gap("summary calls", 0, 112) == "summary calls: 0/112 in the baseline arm"
    assert trial_rule.baseline_gap("switch", 0, 0) == "switch: never tried in the baseline arm"
    assert trial_rule.baseline_gap("switch", 1, 18) == ""


def test_figure_of_strips_the_rule_line():
    _, reason = trial_rule.decide(no_loss=True, gain=False, figure="probe: no gain")
    assert trial_rule.figure_of(reason) == "probe: no gain"
    assert trial_rule.figure_of("plain words") == "plain words"


def test_the_queue_ranks_waiting_switches_by_value_over_cost():
    trials = list(plan.PLAN + plan.OPTIONAL)
    known = {"agent.best_of_n": {"status": "waiting for its GPU run"}, "agent.yarn": {"status": "measured, adopted"},
             "presence.*": {"status": "opt-in by design"}}
    assert measure_queue.status_of("presence.here_and_now", known) == "opt-in by design"
    assert measure_queue.status_of("nowhere.at_all", known) == "not evaluated yet"
    rows = measure_queue.queue(trials, known)
    ratios = [row["ratio"] for row in rows]
    assert ratios == sorted(ratios, reverse=True) and rows[0]["trial"].id == "screens-code"
    assert all(row["value"] == measure_queue.value_of(row["trial"]) * len(row["waiting"]) for row in rows)
    assert not any("agent.yarn" in row["waiting"] or "presence.here_and_now" in row["waiting"] for row in rows)
    assert "not a measurement" in measure_queue.lines(trials, known)[1]
    assert measure_queue.lines([], known)[-1] == "  - nothing waiting"


def test_no_off_setting_is_left_not_evaluated():
    """OFF-Q: every default-off setting has a status and an on_when in eval/off_status.yaml."""
    from engine.maintenance.evaluation import off_features

    known = off_features.statuses()
    missing = [row["setting"] for row in off_features.off_settings()
               if not off_features.status_of(row["setting"], known).get("status")]
    assert not missing, missing
