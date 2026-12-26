"""
Plans of scripts/bench/coding_engine_ab.py without stage 1 (their arms go straight to whole tasks), with fakes only:
the ceiling (eval/plans/ca0-ceiling.yaml: which tasks are in reach, named, no arm wins) and other settings on the same
engine and model (engines.arms.<name>.sets), each task twice.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest

from engine.maintenance.evaluation import plans
from tests.tooling.test_coding_engine_ab import Clock, Stage, _lab, ab, engine_arms, tasks

BASE, MOE, OTHER = "ollama-9b", "moe-35b", "ollama-9b-all"
SETS = ['agent.think_budget_carry="auto"', "agent.coding_embed_wait_cap=true"]


@pytest.fixture()
def ceiling() -> dict:
    return copy.deepcopy(plans.load("ca0-ceiling"))


@pytest.fixture()
def settings(ceiling) -> dict:
    """The same six tasks at 300 s, twice, the 9B against itself with two more settings."""
    ceiling["engines"]["arms"] = {BASE: {"engine": "ollama", "model": "qwen3.5:9b"},
                                  OTHER: {"engine": "ollama", "model": "qwen3.5:9b", "sets": list(SETS)}}
    ceiling.update(conditions=[BASE, OTHER], questions={"settings": {"arms": [OTHER]}})
    ceiling["tasks"].update(repeats=2, block=2, budget_s=300)
    ceiling["thresholds"].update(min_tasks=4, max_runs_lost=1, max_false_done_rise=1)
    return ceiling


def _run(plan, root, outcome):
    clock = Clock()
    stage, phases = Stage(clock, outcome), []
    lab = _lab(plan, root, clock)
    state = SimpleNamespace(update=lambda **fields: phases.append(fields.get("phase")))
    found = asyncio.run(ab.run_stages(plan, engine_arms.arms_of(plan), [], lab, None, stage, state))
    return found, stage, phases


def test_the_ceiling_plan_is_valid_and_fits_as_its_header_says(ceiling):
    assert ab.plan_problems(ceiling) == [] and round(ab.longest_s(ceiling, 2) / 60) == 212
    text = ab.dry_run(ceiling, [], [])
    assert "no stage 1" in text and "whole tasks: 6 tasks x 1 repeats x 2 arms = 12 runs of 900 s" in text
    for task in ceiling["tasks"]["order"]:
        assert task[:2] in ceiling["sets"]["tuning"]


def test_the_ceiling_names_the_tasks_and_no_arm_wins(ceiling, tmp_path):
    first, second, *others = ceiling["tasks"]["order"]
    solved = {BASE: {first}, MOE: {first, second}}
    found, stage, phases = _run(ceiling, tmp_path / "root", lambda arm, task: (task in solved[arm], 500.0))
    verdict = found["verdicts"]["ceiling"]
    assert phases == ["stage 2"] and len(stage.labels) == 12 and found["steps"] == {}
    assert verdict["verdict"] == "2 of 6 in reach" and verdict["solved"] == [[first], sorted([first, second])]
    assert verdict["by_nobody"] == others
    text = ab.format_result(found)
    assert "2 OF 6 IN REACH" in text and f"solved by nobody: {', '.join(others)}" in text and "stage 1" not in text


def test_a_settings_arm_changes_only_its_settings(settings):
    assert ab.plan_problems(settings) == []
    arms = engine_arms.arms_of(settings)
    base, other = (engine_arms.staging_sets(arms[name], settings) for name in (BASE, OTHER))
    assert other == (*base, *SETS) and SETS[0] in ab.dry_run(settings, [], [])


@pytest.mark.parametrize("gained, verdict", [(2, "candidate"), (1, "not shown"), (-1, "harm")])
def test_the_settings_verdict(settings, tmp_path, gained, verdict):
    order = settings["tasks"]["order"]
    solved = {BASE: set(order[:2]), OTHER: set(order[:2 + gained])}
    found, stage, _phases = _run(settings, tmp_path / "root", lambda arm, task: (task in solved[arm], 200.0))
    assert found["verdicts"]["settings"]["verdict"] == verdict and len(stage.labels) == 24


@pytest.mark.parametrize("change, said", [
    (lambda plan: plan["tasks"].update(repeats=1), "at least 2"),
    (lambda plan: plan.update(questions={"speed": {"arms": [OTHER]}}), "questions: some of"),
    (lambda plan: plan["engines"]["arms"][OTHER].update(sets=["agent.finish_when_green=false"]), "every arm already gets"),
    (lambda plan: plan["engines"]["arms"][OTHER].update(sets=["agent.think_budget_carry"]), "dotted.key=VALUE"),
    (lambda plan: plan["thresholds"].pop("min_tasks"), "missing ['min_tasks']"),
    (lambda plan: plan["tasks"].update(budget_s=900), "the very longest run"),
])
def test_a_direct_plan_that_breaks_a_rule_is_refused(settings, change, said):
    change(settings)
    assert said in " ".join(ab.plan_problems(settings))
