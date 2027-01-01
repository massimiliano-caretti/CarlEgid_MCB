"""
RSN-5, backward planning and dependency decomposition (engine/agents/reasoning/backward.py, switch
reasoning.backward_planning): the precondition graph from the goal back to what exists, the forward waves, the
sub-problems independent only when they share no produced data, cycles refused, the project planner's own format and
validation, the slot below method and rule (recorded), the switch, and the cost.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.projects import plan as project_plan
from engine.agents.reasoning import backward, slot
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import Exposure

# A report: the report needs a summary and a chart; both read the cleaned rows (a produced value they share)
REPORT = {"entities": ["raw rows", "clean rows", "summary", "chart", "report", "style sheet"],
          "objective": {"sense": "find", "of": "report"},
          "relations": [{"kind": "flows_to", "between": ["raw rows", "clean rows"]},
                        {"kind": "flows_to", "between": ["clean rows", "summary"]},
                        {"kind": "flows_to", "between": ["clean rows", "chart"]},
                        {"kind": "depends_on", "between": ["report", "summary"]},
                        {"kind": "depends_on", "between": ["report", "chart"]},
                        {"kind": "depends_on", "between": ["chart", "style sheet"]}]}
# Two branches that share only a GIVEN input (the config): independent
SPLIT = {"entities": ["config", "api client", "db schema", "service"], "objective": {"sense": "find", "of": "service"},
         "relations": [{"kind": "depends_on", "between": ["service", "api client"]},
                       {"kind": "depends_on", "between": ["service", "db schema"]},
                       {"kind": "precedes", "between": ["config", "api client"]},
                       {"kind": "precedes", "between": ["config", "db schema"]}]}


def structure(data: dict) -> rep.ProblemStructure:
    parsed, errors = rep.parse_object(data)
    assert parsed is not None and not errors, errors
    return parsed


def test_the_graph_is_worked_back_from_the_goal_to_what_exists():
    found = backward.plan(structure(REPORT))
    assert found.ok() and found.goal == "report"
    assert found.given == ["raw rows", "style sheet"]
    assert found.waves == [["raw rows", "style sheet"], ["clean rows"], ["chart", "summary"], ["report"]]
    assert found.produced == ["clean rows", "chart", "summary", "report"]
    assert found.needs["report"] == ["chart", "summary"] and found.needs["chart"] == ["clean rows", "style sheet"]


def test_sub_problems_sharing_produced_data_are_not_independent():
    found = backward.plan(structure(REPORT))
    assert found.subproblems == {"chart": ["chart", "clean rows"], "summary": ["clean rows", "summary"]}
    assert found.independent == [["chart", "summary"]]                     # one group: they share "clean rows"
    assert backward.hint_text(found) == ("Worked back from report: from raw rows, style sheet, then clean rows -> "
                                         "chart, summary -> report; its parts share produced data: do them in this "
                                         "order")


def test_sub_problems_sharing_only_a_given_input_are_independent():
    found = backward.plan(structure(SPLIT))
    assert found.given == ["config"] and found.independent == [["api client"], ["db schema"]]
    assert backward.hint_text(found).endswith("independent (no shared produced data): api client | db schema")


@pytest.mark.parametrize("data, problem", [
    ({"entities": ["a"], "objective": {"sense": "find", "of": "a"}}, "no precondition relations"),
    ({"entities": ["a", "b", "c"], "objective": {"sense": "find", "of": "nothing named"},
      "relations": [{"kind": "depends_on", "between": ["a", "c"]}, {"kind": "depends_on", "between": ["b", "c"]}]},
     "no single goal"),
    ({"entities": ["a", "b"], "objective": {"sense": "find", "of": "a"},
      "relations": [{"kind": "depends_on", "between": ["a", "b"]}, {"kind": "depends_on", "between": ["b", "a"]}]},
     "a cycle"),
    ({"entities": ["a", "b"], "objective": {"sense": "find", "of": "a"},
      "relations": [{"kind": "depends_on", "between": ["a", "b"]}, {"kind": "feeds_back", "between": ["a", "b"]}]},
     "a cycle"),
])
def test_no_plan_is_given_when_the_graph_does_not_support_one(data, problem):
    found = backward.plan(structure(data))
    assert not found.ok() and found.problem.startswith(problem)
    assert backward.as_project_plan(found) == []


def test_the_goal_falls_back_to_the_single_sink():
    data = {**SPLIT, "objective": {"sense": "find", "of": "a working thing"}}
    assert backward.plan(structure(data)).goal == "service"


def test_the_plan_is_written_in_the_project_planners_format_and_passes_its_validation():
    tasks = backward.as_project_plan(backward.plan(structure(REPORT)))
    assert [task["id"] for task in tasks] == ["clean-rows", "chart", "summary", "report"]
    assert tasks[-1] == {"id": "report", "title": "Produce report", "role": "implementer",
                         "needs": ["chart", "summary"]}
    assert tasks[1]["needs"] == ["clean-rows"]                    # a given input is not a task
    parsed = project_plan.parse_plan(tasks)                        # the planner's own validation, again
    assert [task.depends for task in parsed][-1] == ["chart", "summary"]


def test_the_order_takes_the_slot_below_method_and_rule_with_its_record():
    contract, exposure = IntentContract(goal="report"), Exposure()
    found = backward.apply(contract, structure(REPORT), exposure)
    assert exposure.hint_source == slot.PLAN and exposure.chosen == "plan@1:report"
    assert contract.hint.startswith(slot.PREFIX + "Worked back from report")
    assert exposure.plan == found.record() and exposure.plan["waves"][-1] == ["report"]
    # a higher source displaces it (recorded); a lower one is suppressed
    assert slot.place(contract, exposure, slot.METHOD, "graph_colouring@1", "colour it")
    assert exposure.suppressed == {slot.PLAN: "plan@1:report"} and exposure.hint_source == slot.METHOD
    assert not backward.apply(contract, structure(REPORT), exposure).problem
    assert exposure.hint_source == slot.METHOD                     # plan < method: never sent


def hard_loop(**switches):
    settings = SimpleNamespace(reasoning=SimpleNamespace(**{"problem_structure": True, **switches}))
    return SimpleNamespace(intent=IntentContract(goal="report"), _trace=None,
                           _services=SimpleNamespace(settings=settings))


def test_the_switch_decides_and_the_cost_is_measured():
    import json

    line = json.dumps(REPORT)
    off = hard_loop()
    reasoning_turn.after_contract(off, {"structure": line})
    assert off.intent.hint == "" and off.reasoning_exposure.plan == {} and "plan" not in off.reasoning_exposure.item_ms
    on = hard_loop(backward_planning=True)
    reasoning_turn.after_contract(on, {"structure": line})
    assert on.reasoning_exposure.hint_source == slot.PLAN and on.reasoning_exposure.item_ms["plan"] >= 0
    times = []
    for _ in range(200):
        started = time.perf_counter()
        backward.plan(structure(REPORT))
        times.append((time.perf_counter() - started) * 1000)
    times.sort()
    print(f"\nbackward plan: median {times[100]:.3f} ms, max {times[-1]:.3f} ms")
    assert times[100] < 5
