"""
The offline coding-turn overhead harness (scripts/bench/coding_turn_overhead.py): its pure parts on fabricated
values, then one short scripted turn of a 9B through the real ChatRunner (no Ollama, no GPU, no network).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("coding_turn_overhead", ROOT / "scripts/bench/coding_turn_overhead.py")
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)


def test_parts_of_the_turn():
    assert harness.part_of(0.5, 1.0, 5.0) == "before"
    assert harness.part_of(2.0, 1.0, 5.0) == "steps"
    assert harness.part_of(5.0, 1.0, 5.0) == "end"
    assert harness.part_of(2.0, None, None) == "before"


def test_scripts_end_with_the_final_answer_and_edit_the_bug():
    for name in harness.SCENARIOS:
        steps = harness.script(name)
        assert steps[-1]["message"]["content"] == harness.FINAL
        edits = [s for s in steps if (s["message"].get("tool_calls") or [{}])[0].get("function", {}).get("name")
                 == "edit_file"]
        assert len(edits) == 1 and harness.FIXED_OLD in harness.BUGGY


def test_median_turn_and_the_priced_model_calls():
    turn = {"total_s": 2.0, "before_first_step_s": 0.1, "between_steps_s": 1.0, "after_final_answer_s": 0.5,
            "test_run_s": 0.4, "steps": 5, "extra_steps": 1, "extra_step_phases": ["x"], "side_calls": 2,
            "side_by_phase": {"y": 2}, "test_runs": {"baseline/baseline": 1}, "fixed": True,
            "decisions": ["safe_mode: no valid patch"], "phases": {"p": {"calls": 2, "s": 0.3,
                                                                       "parts": {"before": 1, "end": 1}}}}
    summary = harness.median_turn([turn, {**turn, "total_s": 4.0, "decisions": []}])
    assert summary["total_s"] == 3.0 and summary["safe_mode_turns"] == 1
    assert summary["phases"]["p"] == {"s": 0.3, "calls": 2, "parts": "b1 e1"}
    assert harness.model_equivalent(summary, 8.0, 10.0) == 28.0
    text = harness.report({"repeats": 2, "settings": [], "missing": [], "price_step_s": 8.0, "price_side_s": 10.0,
                           "scenarios": {"fix": summary}})
    assert "== fix: total 3.0 s" in text and "about +28.0 s" in text


def test_a_short_scripted_turn_through_the_real_chat_runner(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(scenarios=["fix"], repeats=1, warm_up=0, step_s=0.0, side_s=0.0, price_step_s=8.0,
                              price_side_s=10.0, setting=['agent.agentless_mode="off"'], trace=False)
    results = asyncio.run(harness.measure(services, args, tmp_path))
    fix = results["scenarios"]["fix"]
    assert fix["fixed"] and fix["steps"] >= 4 and results["missing"] == []
    assert fix["phases"]["turn: loop run"]["calls"] == 1 and "tests: baseline" in fix["phases"]
    assert fix["side_by_phase"] == {} and fix["side_calls"] == 0          # a 9B: no side question in the turn
