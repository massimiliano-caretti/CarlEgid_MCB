"""
LAB-1b, real problems in the lab (engine/agents/lab/task_cases.py, ab.py, gate.py, scripts/eval/lab_tasks.py,
scripts/eval/lab_ab.py --cases tasks):

  - the task cases load from bench/suite_v2, bench/suite_micro and bench/tasks: at least 30, at least 20 unseen, each
    with a reference; their split is the pre-registered file, its digest and its rule (an edit by hand is seen);
  - unseen stays unseen: no tuning plan names an unseen task, the tuning tasks are development, the gate's listing
    and the smoke's rows carry no unseen title or error;
  - the offline smoke on real tasks: the untouched repository fails its hidden tests, the reference passes;
  - the A/B: k = 3 seeded runs per arm, worse = passes fewer of the 3, the verdict reproducible; a task case through
    the real ChatRunner with the reference agent (a scripted model writing the reference) passes its hidden tests,
    and the same case with an agent that writes nothing fails them.
"""

from __future__ import annotations

import asyncio
import json
import shutil

import pytest
import yaml

from engine.agents.lab import ab, case_sets, task_cases
from engine.core.settings.config_files import PROJECT_ROOT
from tests.support.script_folders import add_script_folders

TUNING_PLANS = ("ca0-1h.yaml", "ca0-trials4.yaml", "ca0-lean3.yaml")     # the plans the harness was tuned on
CASES = task_cases.load()
BY_ID = {c["id"]: c for c in CASES}
HAS_GIT = shutil.which("git") is not None


def lab_tasks():
    import importlib

    add_script_folders("eval")
    return importlib.import_module("lab_tasks")


# --------------------------------------------------------------------------- #
# The cases and the split
# --------------------------------------------------------------------------- #

def test_the_task_cases_load_with_a_preregistered_split():
    counts = case_sets.counts(CASES)
    assert len(CASES) >= 30 and counts[case_sets.UNSEEN] >= 20
    assert {c["suite"] for c in CASES} == {"v2", "micro", "v1", "pairs"}
    assert all(c["kind"] == task_cases.KIND_TASK for c in CASES)
    assert all(c["reference"] and c["source"]["request"] and len(c["content"]) == 16 for c in CASES)
    written = task_cases.read_split()
    assert set(written["cases"]) == set(BY_ID) and task_cases.check() == []
    assert written["counts"] == counts and written["digest"] == task_cases.digest(written["cases"])
    assert all(BY_ID[i]["set"] == s for i, s in written["cases"].items())


def test_an_edited_split_is_seen(tmp_path):
    written = task_cases.read_split()
    target = tmp_path / task_cases.SPLIT_FILE
    target.parent.mkdir(parents=True)
    some = next(i for i, s in written["cases"].items() if s == case_sets.UNSEEN)
    edited = {**written, "cases": {**written["cases"], some: case_sets.DEVELOPMENT}}
    target.write_text(json.dumps(edited))
    assert "digest does not match" in task_cases.check(tmp_path)[0]
    target.write_text(json.dumps({**edited, "digest": task_cases.digest(edited["cases"])}))
    assert "not where the rule puts them" in task_cases.check(tmp_path)[0]
    target.write_text("{}")
    assert "missing or empty" in task_cases.check(tmp_path)[0]


def test_unseen_never_reaches_the_tuning_and_the_listing_hides_it():
    tuned = set()
    for name in TUNING_PLANS:
        plan = yaml.safe_load((PROJECT_ROOT / "eval" / "plans" / name).read_text(encoding="utf-8"))
        tuned |= {task_cases.case_id("v2", t) for t in (plan.get("stopping") or {}).get("task_order") or []}
    assert tuned and tuned <= task_cases.CONTAMINATED
    assert all(BY_ID[i]["set"] == case_sets.DEVELOPMENT for i in tuned)
    assert all(c["set"] == case_sets.DEVELOPMENT for c in CASES if c["suite"] == "micro")
    listing = task_cases.listing(CASES)
    unseen = [r for r in listing["rows"] if r["set"] == case_sets.UNSEEN]
    assert len(unseen) >= 20 and all(r["title"] == "" and r["hidden"] for r in unseen)
    titles = {c["title"] for c in CASES if c["set"] == case_sets.UNSEEN}
    assert not titles & {r["title"] for r in listing["rows"]}


# --------------------------------------------------------------------------- #
# The offline smoke
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(not HAS_GIT, reason="the task's working copy is a git repository")
def test_the_smoke_fails_the_untouched_repository_and_passes_the_reference():
    script = lab_tasks()
    for identifier in ("task-v1-01_off_by_one", "task-micro-m01_clamp_order"):
        row = script.smoke_case(BY_ID[identifier])
        assert row["untouched_fails"] is True and row["reference_passes"] is True and not row["skipped"], row
    unseen = next(c for c in CASES if c["set"] == case_sets.UNSEEN and c["suite"] == "v1")
    row = script.smoke_case(unseen)
    assert row["title"] == "" and row["error"] == "" and row["hidden"]


# --------------------------------------------------------------------------- #
# The A/B: k = 3 seeded runs
# --------------------------------------------------------------------------- #

def fake_runner(fails_on_seed):
    """A fake model's runs: deterministic by seed (the same seed, the same result)."""
    async def task_run(services, runner, case, seed):
        return {"passed": seed not in fails_on_seed, "seconds": 10.0 + seed % 3, "error": ""}
    return task_run


def arms(off_fails, on_fails):
    case = BY_ID["task-v1-01_off_by_one"]
    off = asyncio.run(ab.run_arm(None, None, [case], seed=42, task_run=fake_runner(off_fails)))
    on = asyncio.run(ab.run_arm(None, None, [case], seed=42, task_run=fake_runner(on_fails)))
    return ab.decide(asyncio.run(ab.compare_arms(off, on))), off, on


def test_three_seeded_runs_per_arm_and_worse_is_fewer_passes():
    verdict, off, on = arms(set(), {43})
    run = off["task-v1-01_off_by_one"]
    assert run["after"] == {"task": True, "passes": 3, "runs": 3, "passed": [True, True, True]}
    assert run["set"] == BY_ID["task-v1-01_off_by_one"]["set"] and run["case_fingerprint"]
    assert verdict["decision"] == ab.REJECT and verdict["worse_cases"] == ["task-v1-01_off_by_one"]
    assert arms(set(), {43})[0] == verdict                                              # reproducible
    assert arms({42}, set())[0]["decision"] == ab.KEEP
    assert arms({44}, {42})[0]["decision"] == ab.NO_GAIN                               # 2 of 3 on both arms
    missing = asyncio.run(ab.run_arm(None, None, [BY_ID["task-v1-01_off_by_one"]]))   # no task runner given
    assert missing["task-v1-01_off_by_one"]["after"] is None


@pytest.mark.skipif(not HAS_GIT, reason="the task's working copy is a git repository")
def test_a_task_case_through_the_real_chat_runner_with_the_reference_agent(services, monkeypatch):
    from engine.agents.chat.runner import ChatRunner

    script = lab_tasks()
    case = BY_ID["task-v1-01_off_by_one"]
    runner = ChatRunner(services)
    passed = asyncio.run(script.run_task(services, runner, case, seed=42))
    assert passed["passed"] is True, passed
    monkeypatch.setattr(script, "reference_script", lambda case: [{"content": "I changed nothing."}])
    nothing = asyncio.run(script.run_task(services, runner, case, seed=42))
    assert nothing["passed"] is False
