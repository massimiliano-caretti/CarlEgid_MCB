"""
RSN-M2's 12 development problems (eval/reasoning/pilot/), offline, CPU only, no model: every grader is executable and
right (the starting code passes its visible tests and FAILS the hidden ones, the reference solution PASSES them, a
contrast problem's decoy, the obvious method, FAILS them), all through the lab's own grader
(scripts/eval/lab_tasks.py, the coding bench's grade_any); the set has its four families, its contrast and silence
cases; and nothing leaks from or into the other sets (bench/suite_v2, suite_micro, bench/tasks, eval/lab/task_pairs,
the eval plans' task orders such as ca0-new3arm, the lab's registered split).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import yaml

from tests.support.script_folders import add_script_folders

add_script_folders("eval", "bench")
import lab_tasks  # noqa: E402
import reasoning_pilot_plan as pp  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CASES = pp.problems()
IDS = [c["task"] for c in CASES]


def test_twelve_problems_in_four_families_with_contrast_and_silence_cases():
    from engine.agents.reasoning.methods.library import load

    assert len(CASES) == 12
    assert {f: sum(c["family"] == f for c in CASES) for f in pp.FAMILIES} == {f: 3 for f in pp.FAMILIES}
    assert all(sum(c["contrast"] for c in CASES if c["family"] == f) == 1 for f in pp.FAMILIES)
    silence = [c["task"] for c in CASES if not c["expected"]]
    assert len(silence) >= 3 and all(c["contrast"] for c in CASES if not c["expected"])
    assert sum(len(c["expected"]) >= 2 for c in CASES) >= 4                   # cases where several methods qualify
    cards = {card.id for card in load()}
    for case in CASES:
        assert all(e.startswith("gap:") or e in cards for e in case["expected"]), case["task"]
        assert not case["contrast"] or case["obvious"], case["task"]           # a contrast names its obvious method
        assert case["pairs_with"] in IDS, case["task"]
        assert case["set"] == "development" and case["id"] == f"task-rsn-{case['task']}"
        assert (pp.PILOT_DIR / case["task"] / "decoy").is_dir() is case["contrast"], case["task"]


def _files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


def test_no_leakage_from_or_into_the_other_sets():
    from engine.agents.lab import task_cases

    others = {}
    for relative in ("bench/suite_v2", "bench/suite_micro", "bench/tasks", "eval/lab/task_pairs"):
        for folder in sorted((ROOT / relative).iterdir()):
            if folder.is_dir():
                others[f"{relative}/{folder.name}"] = folder
    names = {Path(key).name for key in others}
    assert not set(IDS) & names
    ordered = set()
    for plan in (ROOT / "eval" / "plans").glob("*.yaml"):
        found = yaml.safe_load(plan.read_text(encoding="utf-8")) or {}
        ordered |= set(((found.get("stopping") or {}).get("task_order")) or [])
    assert "17_monorepo_geo_units" in ordered and not set(IDS) & ordered      # ca0-new3arm's 19 tasks among them
    digests = {hashlib.sha256(data).hexdigest() for folder in others.values() for data in _files(folder).values()
               if len(data) > 64}
    prompts = {str((yaml.safe_load((f / "task.yaml").read_text(encoding="utf-8")) or {}).get("prompt") or "").strip()
               for f in others.values() if (f / "task.yaml").is_file()}
    for case in CASES:
        mine = _files(pp.PILOT_DIR / case["task"])
        assert not {hashlib.sha256(d).hexdigest() for d in mine.values() if len(d) > 64} & digests, case["task"]
        assert case["source"]["request"] not in prompts, case["task"]
    split = json.loads((ROOT / task_cases.SPLIT_FILE).read_text(encoding="utf-8"))["cases"]
    assert not [c["id"] for c in CASES if c["id"] in split]
    assert not [c for c in task_cases.load() if c["id"].startswith("task-rsn-")]     # never a lab task case
    assert lab_tasks.EXTRA_SUITES[pp.SUITE] == "eval/reasoning/pilot" and pp.SUITE not in task_cases.SUITES


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_the_grader_fails_the_start_passes_the_reference_and_fails_the_decoy(case):
    task = lab_tasks.bench_task(case)
    assert lab_tasks.task_folder(case) == pp.PILOT_DIR / case["task"]
    assert lab_tasks.reference_folder(case) == pp.PILOT_DIR / case["task"] / "solution"
    row = lab_tasks.smoke_case(case)                          # the starting repository, then the reference
    assert row["skipped"] == "" and row["untouched_fails"] and row["reference_passes"], row
    with tempfile.TemporaryDirectory(prefix="carlegid-rsn-pilot-") as folder:
        work = Path(folder) / "start"
        lab_tasks.prepared(task, work)
        visible = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=work,
                                 capture_output=True, text=True, timeout=300)
        assert visible.returncode == 0, visible.stdout[-1500:]            # the visible tests pass at the start
        decoy = pp.PILOT_DIR / case["task"] / "decoy"
        if decoy.is_dir():
            work = Path(folder) / "decoy"
            before = lab_tasks.prepared(task, work)
            lab_tasks.apply_overlay(decoy, work)
            assert lab_tasks.grade(case, task, work, before)["passed"] is False    # the obvious method fails
