"""The coding measurement of the launch plan (engine/maintenance/evaluation/coding.py): stats, the paired join, the
launch criterion and the claim it may publish."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.maintenance.evaluation import claims, coding, ledger, plans, stats

PLAN = {"id": "demo-coding", "item": "L3.4", "fixed_at": "2026-10-26T00:00:00+00:00", "hypothesis": "a beats b",
        "metrics": [{"name": "resolved", "direction": "higher"}], "conditions": ["carlegid", "minimal"],
        "baseline": "minimal", "sample": {"n": 20, "rationale": "a test"},
        "analysis": {"test": "mcnemar", "confidence": 0.95, "correction": "holm"},
        "thresholds": {"min_resolved_gain_ci_low": 0.0, "max_false_done": 0},
        "sets": {"test": "demo tasks", "tuning": "none"}}


def _row(run: str, task: str, passed: bool, **extra) -> dict:
    return {"run": run, "task": task, "passed": passed, "seconds": 100 + len(task), "prompt_tokens": 1000,
            "output_tokens": 50, "model": "m", "model_digest": "sha256abc", **extra}


def _bench(tmp_path: Path, rows: list[dict]) -> Path:
    runs = tmp_path / "bench" / "runs"
    for name in {row["run"] for row in rows}:
        (runs / name).mkdir(parents=True)
    (tmp_path / "bench" / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
    return runs


# Statistics: known values ------------------------------------------------------------------------------------------

def test_mcnemar_and_the_bootstrap_give_known_values():
    assert stats.mcnemar([1] * 6 + [0] * 4, [0] * 6 + [0] * 4)["p_value"] == pytest.approx(2 / 2 ** 6)
    assert stats.mcnemar([1, 1, 0], [1, 0, 1])["p_value"] == 1.0                       # 1 vs 1 discordant
    assert stats.mcnemar([1] * 9 + [0], [0] * 9 + [1])["p_value"] == pytest.approx(22 / 1024)   # 2 (1 + 10) / 2^10
    low, high = stats.wilson(2, 8)
    assert (round(low, 4), round(high, 4)) == (0.0715, 0.5907)                        # Wilson 1927, z 1.96
    assert stats.wilson(0, 10)[0] == 0.0 and stats.wilson(10, 10)[1] == 1.0
    flat = stats.bootstrap([5, 5, 5], "median")
    assert flat["estimate"] == 5 and flat["ci"] == [5, 5]
    first, again = stats.bootstrap([1, 2, 3, 10], "median", seed=7), stats.bootstrap([1, 2, 3, 10], "median", seed=7)
    assert first == again and first["ci"][0] <= first["estimate"] <= first["ci"][1]   # seeded: reproducible
    shift = stats.paired_bootstrap([11, 12, 13, 14], [1, 2, 3, 4], "median")
    assert shift["estimate"] == 10 and shift["ci"] == [10, 10]                        # a constant paired shift
    with pytest.raises(stats.StatsError):
        stats.paired_bootstrap([1, 2], [1])


# The paired join ----------------------------------------------------------------------------------------------------

def test_the_arms_pair_on_the_tasks_both_graded(tmp_path):
    runs = _bench(tmp_path, [
        _row("A", "t1", True), _row("A", "t2", True), _row("A", "t3", False, check_not_run=True),
        _row("A", "t2", False, false_done=True, claimed_done=True),                    # a later row of t2 wins
        _row("B", "t1", False), _row("B", "t2", False), _row("B", "t3", True), _row("B", "t4", True, skipped=True),
        _row("C", "t9", True)])
    a, b = coding.load_arm([runs / "A"]), coding.load_arm([runs / "B"])
    assert a["counts"] == {"graded": 3, "infra": 1, "skipped": 0, "duplicates": 1}
    assert set(b["rows"]) == {"t1", "t2", "t3"} and b["counts"]["skipped"] == 1
    summary = coding.analyse({"carlegid": a, "minimal": b}, "minimal", resamples=500)
    assert summary["paired_tasks"] == 2                                              # t3 is infra in A
    assert summary["problems"] == ["minimal ran tasks the others did not (left out of the pairs): t3"]
    assert summary["conditions"]["carlegid"]["resolved_count"] == 1
    assert summary["conditions"]["carlegid"]["false_done"] == 1
    pair = summary["comparisons"]["carlegid"]
    assert (pair["only_subject"], pair["only_baseline"], pair["p_value"]) == (1, 0, 1.0)
    assert pair["resolved_difference"]["estimate"] == 0.5
    (runs / "D").mkdir()
    with pytest.raises(plans.PlanError, match="no graded row"):
        coding.load_arm([runs / "D"])
    with pytest.raises(plans.PlanError, match="no bench run folder"):
        coding.load_arm([runs / "missing"])
    with pytest.raises(plans.PlanError, match="share no graded task"):
        coding.analyse({"carlegid": a, "minimal": coding.load_arm([runs / "C"])}, "minimal")


def test_different_model_digests_make_the_arms_not_comparable(tmp_path):
    runs = _bench(tmp_path, [_row("A", "t1", True), _row("B", "t1", True, model_digest="other")])
    summary = coding.analyse({"carlegid": coding.load_arm([runs / "A"]), "minimal": coding.load_arm([runs / "B"])},
                             "minimal", resamples=200)
    assert "different model digests" in summary["problems"][0]


# The launch criterion and its claim -------------------------------------------------------------------------------

def _arms(tmp_path: Path, wins: int, ties: int, false_done: int) -> dict:
    rows = []
    for index in range(wins + ties):
        task = f"t{index:02d}"
        rows.append(_row("A", task, True, false_done=False))
        rows.append(_row("B", task, index >= wins))
    for index in range(false_done):
        rows.append(_row("A", f"f{index}", False, false_done=True))
        rows.append(_row("B", f"f{index}", False))
    runs = _bench(tmp_path, rows)
    return {"carlegid": coding.load_arm([runs / "A"]), "minimal": coding.load_arm([runs / "B"])}


def test_the_criterion_passes_only_with_a_significant_gain_and_no_false_done(tmp_path):
    good = coding.analyse(_arms(tmp_path / "good", 12, 10, 0), "minimal", resamples=2000)
    verdict = coding.criterion(PLAN, good)
    assert verdict["passed"], verdict["checks"]
    assert coding.criterion({**PLAN, "sample": {"n": 100, "rationale": "x"}}, good)["passed"] is False
    dishonest = coding.analyse(_arms(tmp_path / "liar", 12, 10, 1), "minimal", resamples=2000)
    failed = [c["check"] for c in coding.criterion(PLAN, dishonest)["checks"] if not c["ok"]]
    assert failed == ["false 'done' claims of carlegid at most"]
    small = coding.analyse(_arms(tmp_path / "small", 2, 20, 0), "minimal", resamples=2000)   # 2 wins: p 0.5
    assert not coding.criterion(PLAN, small)["passed"]
    odd = coding.criterion({**PLAN, "thresholds": {"min_speedup": 2}}, good)
    assert not odd["passed"] and "no rule for the threshold min_speedup" in odd["checks"][-1]["check"]


def test_a_claim_is_published_only_for_a_current_passing_result(tmp_path):
    import yaml

    folder, public = tmp_path / "plans", tmp_path / "eval" / "results"
    folder.mkdir()
    (folder / "demo-coding.yaml").write_text(yaml.safe_dump(PLAN))
    page = tmp_path / "docs" / "CLAIMS.md"
    page.parent.mkdir()
    page.write_text("# Claims\n\n## Quality\n\n(no claim yet)\n\n## Speed\n")
    for run, arms in (("weak", _arms(tmp_path / "weak", 2, 20, 0)), ("strong", _arms(tmp_path / "strong", 12, 10, 0))):
        summary = coding.analyse(arms, "minimal", resamples=2000)
        ledger.record("demo-coding", run, {}, {"summary": summary, "criterion": coding.criterion(PLAN, summary)},
                      {"m": "sha256abc"}, tmp_path / "private", public, folder)
    with pytest.raises(plans.PlanError, match="not published"):
        coding.publish("demo-coding", "weak", page, public, folder)
    assert "(a) CarlEgid" not in page.read_text()
    block = coding.publish("demo-coding", "strong", page, public, folder)
    coding.publish("demo-coding", "strong", page, public, folder)                     # idempotent
    text = page.read_text()
    assert text.count("<!-- demo-coding:begin -->") == 1 and block in text
    assert "| (a) CarlEgid full | 22/22 = 100%" in text and "| (b) minimal agent loop | 10/22" in text
    assert "0 false \"done\" claims ([result](../eval/results/demo-coding/strong.json))" in text
    assert claims.problems(page, folder) == []                                       # the ledger check accepts it
    (folder / "demo-coding.yaml").write_text(yaml.safe_dump({**PLAN, "thresholds": {"max_false_done": 1}}))
    with pytest.raises(plans.PlanError, match="earlier version"):
        coding.publish("demo-coding", "strong", page, public, folder)


def test_the_committed_coding_plan_has_rules_for_all_its_thresholds():
    plan = plans.load("l3-coding")
    assert coding.subject_of(plan) == "carlegid" and plan["baseline"] == "minimal"
    assert set(plan["thresholds"]) <= {"min_resolved_gain_ci_low", "max_false_done"}
