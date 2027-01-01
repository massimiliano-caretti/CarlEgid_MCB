"""
The task set of the harness A/B (eval/harness_ab/tasks.yaml, scripts/eval/harness_ab_tasks.py): every reference
exists, the categories are balanced, the order is round-robin, and each of the A/B's own tasks
(eval/harness_ab/tasks/) fails its hidden check on the starting repository and passes it on the reference
solution (slow: real toolchains; the suites' own tasks are checked by tests/unit/agents/runs/test_bench_v2.py).
"""

from __future__ import annotations

from collections import Counter

import pytest
import yaml

from tests.support.script_folders import add_script_folders

add_script_folders("eval", "bench")

import harness_ab_tasks as tasks_mod  # noqa: E402

CATEGORIES, TASKS = tasks_mod.load_manifest()
OWN = [task for task in TASKS if task.key.startswith("own/")]


def test_manifest_is_balanced_and_complete():
    assert len(TASKS) >= 12
    counts = Counter(task.category for task in TASKS)
    assert set(counts) == set(CATEGORIES)
    assert max(counts.values()) - min(counts.values()) <= 1
    assert len({task.key for task in TASKS}) == len(TASKS)
    for task in TASKS:
        assert task.prompt and (task.task.path / "hidden").is_dir() and (task.task.path / "solution").is_dir()


def test_every_prefix_of_the_order_is_balanced():
    ordered = tasks_mod.balanced_order(TASKS, CATEGORIES, seed=3)
    assert sorted(t.key for t in ordered) == sorted(t.key for t in TASKS)
    for k in range(1, len(ordered) + 1):
        counts = Counter(t.category for t in ordered[:k])
        assert max(counts.values()) - min(counts.get(c, 0) for c in CATEGORIES) <= 1
    first = [t.category for t in ordered[:len(CATEGORIES)]]
    assert first == CATEGORIES                                   # one of each before any second one


def test_smaller_tasks_first_inside_a_category():
    ordered = tasks_mod.balanced_order(TASKS, CATEGORIES)
    for name in CATEGORIES:
        sizes = [t.minutes for t in ordered if t.category == name]
        assert sizes == sorted(sizes)


@pytest.mark.parametrize("task", [t for t in OWN if t.task.spec["check"]["kind"] == "mutation"], ids=lambda t: t.key)
def test_own_mutants_apply_once(task):
    mutants = yaml.safe_load((task.task.path / "hidden" / "mutants.yaml").read_text(encoding="utf-8"))
    assert len(mutants) >= 6 and len({m["id"] for m in mutants}) == len(mutants)
    for mutant in mutants:
        source = (task.task.path / "repo" / mutant["file"]).read_text(encoding="utf-8")
        assert source.count(mutant["find"]) == 1, mutant["id"]


@pytest.mark.slow                                 # real toolchains (bash, make, pytest, mutants): about two minutes
@pytest.mark.parametrize("task", OWN, ids=lambda t: t.key)
def test_own_task_fails_on_repo_and_passes_on_solution(task, tmp_path):
    missing = tasks_mod.unavailable(task)
    if missing:
        pytest.skip(f"missing toolchain: {missing}")
    start = tmp_path / "start"
    assert not tasks_mod.grade(task, start, tasks_mod.prepare(task, start))["passed"]
    solved = tmp_path / "solved"
    before = tasks_mod.prepare(task, solved)
    tasks_mod.apply_solution(task, solved)
    graded = tasks_mod.grade(task, solved, before)
    assert graded["passed"], graded["output"][-3000:]
    assert graded["constraints"]["protected_violations"] == []
    assert graded["constraints"]["out_of_scope"] == []
    if task.task.spec["check"]["kind"] == "mutation":
        assert graded["mutation"]["kill_ratio"] == 1.0 and not graded["mutation"]["invalid"]
