"""
The blueprints A/B (scripts/bench/blueprints_ab.py, blueprints_ab_report.py) with fake runs only: no model, no GPU,
no engine. The statistics against hand-computed values, the schedule (interleaved, resumable), the thermal guard,
the decision rule clause by clause, and the per-turn override of the engine (blueprint_turn.enabled).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import blueprints_ab as ab  # noqa: E402
import blueprints_ab_report as rep  # noqa: E402


# -- statistics ---------------------------------------------------------------------------------------------------------

def test_wilcoxon_exact_and_normal_against_hand_values():
    assert rep.wilcoxon([1, 2, 3, 4, 5]) == {"n": 5, "w_plus": 15.0, "p": pytest.approx(2 / 32), "method": "exact"}
    assert rep.wilcoxon([-1, 2, 3, -4, 5])["p"] == pytest.approx(2 * 10 / 32)   # W- = 5: 10 of 32 sign sets <= 5
    assert rep.wilcoxon([0, 0])["p"] == 1.0                                       # zeros dropped
    tied = rep.wilcoxon([1, 1, 2, 2, 3] * 6)                                     # 30 ties: the normal approximation
    assert tied["method"] == "normal" and tied["p"] < 1e-5


def test_sign_test_and_mcnemar():
    assert rep.sign_test(6, 0) == pytest.approx(2 / 64)
    assert rep.sign_test(3, 3) == 1.0 and rep.sign_test(0, 0) == 1.0


def test_median_difference_interval_is_deterministic():
    first = rep.median_diff_interval([1.0, 2.0, 3.0, 4.0], samples=500)
    assert first == rep.median_diff_interval([1.0, 2.0, 3.0, 4.0], samples=500)
    assert first[0] == 2.5 and first[1] <= 2.5 <= first[2]


# -- rows and decision ------------------------------------------------------------------------------------------------

def _row(task, seed, arm, passed, seconds=100, tokens=10000, size="light", violations=0, killed=None):
    row = {"task": task, "passed": passed, "seconds": seconds, "prompt_tokens": tokens, "eval_tokens": 0,
           "protected_violations": ["x"] * violations, "out_of_scope": [], "run": f"r{seed}{arm}",
           "plan": {"id": rep.PLAN, "arm": arm, "seed": seed}}
    if arm == rep.ARM_B:
        row["blueprint"] = {"size": size, "prompt_tokens": 0, "eval_tokens": 0}
    if killed is not None:
        row["mutation"] = {"killed": killed, "total": 10}
    return row


def _arms(pass_a, pass_b, tasks=20, seeds=3, **b_extra):
    rows = []
    for t in range(tasks):
        for s in range(1, seeds + 1):
            rows.append(_row(f"v2/{t:02d}", s, rep.ARM_A, pass_a(t)))
            rows.append(_row(f"v2/{t:02d}", s, rep.ARM_B, pass_b(t), **b_extra))
    return rows


def test_a_clearly_better_b_within_cost_is_switched_on(tmp_path):
    result = rep.analyse(_arms(lambda t: t < 8, lambda t: t < 16, seconds=110), tmp_path, samples=400)
    assert result["decision"]["on"] and "pass rate" in result["decision"]["better"]
    assert result["overall"]["mcnemar"]["only_b"] == 24 and result["overall"]["mcnemar"]["p"] < 0.05


def test_identical_arms_stay_off_and_say_why(tmp_path):
    result = rep.analyse(_arms(lambda t: t % 2 == 0, lambda t: t % 2 == 0), tmp_path, samples=400)
    assert not result["decision"]["on"]
    assert any("better on none" in reason for reason in result["decision"]["failed"])


def test_too_slow_or_too_costly_b_stays_off_even_when_better(tmp_path):
    slow = rep.analyse(_arms(lambda t: t < 8, lambda t: t < 16, seconds=140), tmp_path, samples=400)
    assert not slow["decision"]["on"] and any("wall time" in r for r in slow["decision"]["failed"])
    costly = rep.analyse(_arms(lambda t: t < 8, lambda t: t < 16, tokens=16000), tmp_path, samples=400)
    assert not costly["decision"]["on"] and any("tokens" in r for r in costly["decision"]["failed"])


def test_a_worse_b_is_not_non_inferior(tmp_path):
    result = rep.analyse(_arms(lambda t: t < 16, lambda t: t < 6), tmp_path, samples=400)
    assert not result["decision"]["on"] and any("non-inferior" in r for r in result["decision"]["failed"])


def test_fewer_violations_count_as_better_and_infra_rows_stay_out(tmp_path):
    rows = _arms(lambda t: True, lambda t: True)
    for row in rows:
        if row["plan"]["arm"] == rep.ARM_A and row["task"] == "v2/00":
            row["protected_violations"] = ["a.py"]
    rows.append({**_row("v2/00", 1, rep.ARM_B, False), "check_not_run": True, "run": "zz"})   # infra: ignored
    result = rep.analyse(rows, tmp_path, samples=400)
    assert result["decision"]["on"] and result["decision"]["better"] == ["violations"]
    assert result["counts"]["b"]["infra"] == 1


def test_per_size_split_uses_the_size_arm_b_recorded(tmp_path):
    rows = _arms(lambda t: t < 8, lambda t: t < 16)
    for row in rows:
        if row["plan"]["arm"] == rep.ARM_B and int(row["task"][-2:]) >= 10:
            row["blueprint"]["size"] = "full"
    result = rep.analyse(rows, tmp_path, samples=300)
    assert set(result["per_size"]) == {"light", "full"} and result["per_size"]["full"]["tasks"] == 10
    assert "# Blueprints A/B" in rep.render(result) and "Size full" in rep.render(result)


def test_review_lines_read_from_the_kept_diff(tmp_path):
    (tmp_path / "run1").mkdir()
    (tmp_path / "run1" / "changes.diff").write_text("--- a/x\n+++ b/x\n@@\n-old\n+new\n+more\n context\n")
    assert rep.review_lines({"artifacts": "run1"}, tmp_path) == 3 and rep.review_lines({}, tmp_path) is None


# -- schedule, resume, thermal guard ----------------------------------------------------------------------------------

def test_the_schedule_interleaves_both_arms_per_task_and_repetition():
    blocks = ab.schedule([("v2/01", "01"), ("v2/02", "02")], 3)
    assert len(blocks) == 12
    for i in range(0, 12, 2):
        assert {blocks[i]["arm"], blocks[i + 1]["arm"]} == set(ab.ARMS) and blocks[i]["task"] == blocks[i + 1]["task"]
    assert len({tuple(b["arm"] for b in blocks[i:i + 2]) for i in range(0, 12, 2)}) == 2    # both orders occur


def test_resume_skips_done_blocks_and_retries_infra_once(tmp_path):
    results = tmp_path / "results.jsonl"
    blocks = ab.schedule([("v2/01", "01")], 1)
    ran = []

    def executor(block, model, effort, extra, path):
        ran.append(block["arm"])
        row = _row(block["task"], block["seed"], block["arm"], True)
        if block["arm"] == rep.ARM_A and ran.count(rep.ARM_A) == 1:
            row["check_not_run"] = True                     # an infrastructure failure: retried once
        path.open("a").write(json.dumps(row) + "\n")
    quiet = {"guard": lambda: 0.0, "say": lambda text: None}
    assert ab.run(blocks, results, executor, "m", "normal", [], **quiet) == 2
    assert ab.run(blocks, results, executor, "m", "normal", [], **quiet) == 1       # the infra one again
    assert ab.run(blocks, results, executor, "m", "normal", [], **quiet) == 0       # all done
    assert ab.command(blocks[0], "qwen3-coder:30b", "normal", [])[-4:] == ["--model", "qwen3-coder:30b", "--effort",
                                                                            "normal"]


def test_the_thermal_guard_pauses_hot_and_resumes_cool():
    readings = iter([95.0, 90.0, 85.0, 79.0])
    slept = []
    waited = ab.cool_down(read=lambda: next(readings), sleep=slept.append, say=lambda text: None)
    assert waited == 3 * ab.POLL_S and len(slept) == 3
    assert ab.cool_down(read=lambda: 70.0, sleep=slept.append, say=lambda text: None) == 0.0
    assert ab.cool_down(read=lambda: None, sleep=slept.append, say=lambda text: None) == 0.0


def test_the_fake_dry_run_end_to_end(tmp_path):
    results = tmp_path / "results.jsonl"
    blocks = ab.schedule([("v2/01_a", "01_a"), ("v2/02_b", "02_b")], 2)
    ab.run(blocks, results, ab.fake_block, "fake", "normal", [], guard=lambda: 0.0, say=lambda text: None)
    result = rep.analyse(rep.load_rows(results), tmp_path, samples=200)
    assert result["overall"]["units"] == 4 and result["counts"]["a"]["graded"] == 4


# -- the engine's per-turn choice -------------------------------------------------------------------------------------

def test_the_request_chooses_the_arm_over_the_setting():
    from engine.agents.modes import blueprint_turn

    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(blueprints=False)))
    assert not blueprint_turn.enabled(services)
    assert blueprint_turn.enabled(services, SimpleNamespace(blueprints=True))
    assert not blueprint_turn.enabled(SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(blueprints=True))),
                                      SimpleNamespace(blueprints=False))
    assert blueprint_turn.enabled(SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(blueprints=True))),
                                  SimpleNamespace(blueprints=None))
