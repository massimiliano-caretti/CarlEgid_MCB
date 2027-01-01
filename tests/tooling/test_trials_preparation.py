"""
scripts/trials/trial_preparation.py: a run prepares only what its trials read, each step timed apart from the trial
time, and the wall time a scheduler should allow. No GPU, no process, no sample made: fakes and a fake clock.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("trials", "bench")
import plan_waiting  # noqa: E402
import trial_plan as plan  # noqa: E402
import trial_preparation as preparation  # noqa: E402
import trial_summary as summary  # noqa: E402


def _trial(trial_id: str):
    return next(trial for trial in (*plan.PLAN, *plan.IF_TIME, *plan.OPTIONAL) if trial.id == trial_id)


def test_the_decode_trial_needs_no_preparation():
    """inf7-decode reads only the --base-model folder: no samples, no GGUF, no image, no staging copy."""
    decode = _trial("inf7-decode")
    assert preparation.steps_for([decode]) == () and not decode.staging
    assert preparation.plan_line((), ["inf7-decode"]) == "Preparation: none needed by these trials (inf7-decode)"
    assert preparation.wall_min((), 8) == preparation.RUNNER_OVERHEAD_MIN + 8


def test_each_trial_names_only_steps_that_exist_and_the_readers_name_them():
    for trial in (*plan.PLAN, *plan.IF_TIME, *plan.OPTIONAL, *plan_waiting.WAITING):
        assert set(trial.prepares) <= set(preparation.STEPS), trial.id
        command = " ".join(trial.command(plan.Ctx(out=Path("/o"), work=Path("/w"), base_model="/m")))
        if "--samples" in command:
            assert preparation.SAMPLES in trial.prepares, trial.id
        if plan.Ctx(out=Path("/o"), work=Path("/w")).yarn_gguf().name in command:
            assert preparation.YARN_GGUF in trial.prepares, trial.id


def test_the_steps_are_the_union_in_run_order_and_agent_as_trials_add_its_step():
    screens, calibration = _trial("screens-engine"), _trial("llamacpp-calibration")
    assert preparation.steps_for([calibration, screens]) == ("samples", "yarn_gguf")
    assert preparation.steps_for([_trial("inf7-decode")], {"inf7-decode"}) == ("cpu_extra",)
    assert preparation.estimate_min(("samples", "yarn_gguf")) == 8.0
    assert "samples ~7 min, yarn_gguf ~1 min (about 8 min)" in preparation.plan_line(("samples", "yarn_gguf"), [])


def test_each_step_is_timed_and_a_failing_step_is_its_why_not_an_abort():
    ticks, said = iter([0.0, 420.0, 420.0, 465.0]), []
    def broken() -> str:
        raise OSError("disk full")
    found = preparation.run(("samples", "yarn_gguf"), {"samples": lambda: "", "yarn_gguf": broken},
                            log=said.append, clock=lambda: next(ticks))
    assert found == {"samples": {"why": "", "seconds": 420.0},
                     "yarn_gguf": {"why": "OSError: disk full", "seconds": 45.0}}
    assert preparation.total_s(found) == 465.0
    assert said[-1] == "Preparation took 7.8 min (outside the 5 hours, not trial time)"
    assert preparation.run((), {}, log=said.append) == {} and len(said) == 3       # nothing to do: nothing said


def test_summary_md_keeps_the_preparation_apart_from_the_trial_time(tmp_path):
    found = {"samples": {"why": "", "seconds": 420.0}, "yarn_gguf": {"why": "no folder", "seconds": 1.0}}
    line = preparation.summary_line(found)
    assert line.startswith("Preparation (outside the 5 hours, before the first trial): 7.0 min: ")
    assert "yarn_gguf 0.0 min (no folder)" in line
    assert preparation.summary_line({}) == "Preparation: none needed by these trials."
    assert preparation.summary_line(None) == ""
    path = summary.write_summary(tmp_path, [], [], [], 600, 0, False, now=datetime(2026, 12, 23, 1, 0),
                                 preparation=line)
    text = path.read_text(encoding="utf-8")
    assert "Trial time 10.0 min" in text and line in text
    assert "Preparation" not in summary.write_summary(tmp_path, [], [], [], 0, 0, False).read_text(encoding="utf-8")
