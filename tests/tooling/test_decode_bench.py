"""
INF-7 / INF-8: the pure parts of scripts/bench/inf7_decode_bench.py (the owner's GPU measurement of the own decode loop
and the INT4 GEMV): the dry run and its estimate within the 15 minutes, the fixed verdict rules, the summary. No GPU,
no model, no torch: the measurement itself needs the GPU and is never run here.
"""

from __future__ import annotations

import sys

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
import inf7_decode_bench as bench  # noqa: E402


def test_the_dry_run_prints_the_plan_and_an_estimate_within_fifteen_minutes(capsys):
    assert bench.main(["--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "3 arms x 3 prompts x 2 rounds, 128 greedy tokens" in text and "round 2: current, own, own_int4" in text
    assert bench.estimate_s(2, 3, 128) <= bench.CAP_MIN * 60


def test_the_dry_run_and_a_missing_model_never_import_torch(capsys, tmp_path):
    before = "torch" in sys.modules
    assert bench.main(["--model", str(tmp_path / "missing")]) == 2
    assert ("torch" in sys.modules) == before
    assert "config.json is needed" in capsys.readouterr().err


@pytest.mark.parametrize("own, agree, verdict", [
    (90.0, 0.995, "KEEP"),          # 1.64x, agrees
    (90.0, 0.98, "DROP"),           # fast, but disagrees with the current path too often
    (80.0, 0.999, "DROP"),          # agrees, 1.45x only
])
def test_the_inf7_rule(own, agree, verdict):
    arms = {"current": {"median_tok_s": 55.0}, "own": {"median_tok_s": own}, "own_int4": {"median_tok_s": None}}
    found = bench.verdicts(arms, {"own_vs_current": agree}, {})
    assert found["INF-7"] == verdict and found["INF-8"] == "ERROR"


def test_the_inf8_rule():
    arms = {"current": {"median_tok_s": 55.0}, "own": {"median_tok_s": 100.0}, "own_int4": {"median_tok_s": 125.0}}
    agree = {"own_vs_current": 1.0, "current_vs_bf16": 0.93, "own_int4_vs_bf16": 0.92}
    kernel = {"2048x2048": 0.004, "2048x6144": 0.006}
    assert bench.verdicts(arms, agree, kernel)["INF-8"] == "KEEP"
    assert bench.verdicts(arms, {**agree, "own_int4_vs_bf16": 0.90}, kernel)["INF-8"] == "DROP"   # 3 points below
    assert bench.verdicts(arms, agree, {**kernel, "1024x2048": 0.02})["INF-8"] == "DROP"         # kernel off
    slow = {**arms, "own_int4": {"median_tok_s": 110.0}}
    assert bench.verdicts(slow, agree, kernel)["INF-8"] == "DROP"


def test_the_summary_takes_medians_and_keeps_errors():
    rows = [{"arm": "own", "tok_s": rate, "first_s": 0.1, "peak_mb": mb} for rate, mb in ((90, 2100), (100, 2200),
                                                                                         (110, 2150))]
    rows.append({"arm": "own_int4", "error": "RuntimeError: no triton"})
    found = bench.summarise(rows)
    assert found["own"]["median_tok_s"] == 100 and found["own"]["peak_mb"] == 2200 and found["own"]["answers"] == 3
    assert found["own_int4"]["errors"] == ["RuntimeError: no triton"] and found["own_int4"]["median_tok_s"] is None
    assert bench.agreement([1, 2, 3, 4], [1, 2, 0, 4]) == 0.75
    text = "\n".join(bench.table(found, {"own_vs_current": 1.0}, {}, {"INF-7": "ERROR"}))
    assert "own" in text and "verdicts: INF-7 ERROR" in text
