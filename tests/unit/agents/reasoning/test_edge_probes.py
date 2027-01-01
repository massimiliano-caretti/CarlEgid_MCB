"""
RSN-7, edge cases as probes (engine/agents/reasoning/edge_probes.py, switch reasoning.edge_probes): the minimal,
maximal, symmetric, degenerate and unconstrained cases drawn from the problem's structure, added to the coding turn's
runtime probes (engine/coding/assist/probes, ProbeOptions.extra_cases) and judged by the same edge-case rules: a crash
found only by a structural case is reported, a deliberate raise is not; off (or no structure) the probe job is as
before; the cost of building the cases.
"""

from __future__ import annotations

import asyncio
import ast
import json
import textwrap
import time
from types import SimpleNamespace

from engine.agents.intent import IntentContract
from engine.agents.reasoning import edge_probes
from engine.agents.reasoning import representation as rep
from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.report import EDGE_CRASH
from engine.coding.assist.probes.runner import ProbeOptions, build_config, local_executor, probe_changes

SEATS = {"entities": ["guests", "tables"], "objective": {"sense": "find", "of": "a seat for every guest"},
         "variables": [{"name": "seat", "domain": "integer"}],
         "constraints": [{"kind": "capacity", "text": "at most 100 guests"}, {"kind": "all_different", "text": "one per seat"},
                         {"kind": "order", "text": "arrival order kept"}],
         "properties": ["nonnegative_costs"], "quantities": {"tables": 10}}
CODE = textwrap.dedent('''\
    def seat(n: int) -> int:
        if n > 1000:
            raise ValueError("too many guests")
        table = [0] * 100
        return table[n]


    def spread(seats: list[int]) -> int:
        return 10 // (max(seats) - min(seats) + 1)
''')
FAST = dict(budget_s=40, call_timeout_s=0.5, sizes=(128, 256), repeats=1, complexity_cap_s=0.5)


def structure(data: dict = SEATS) -> rep.ProblemStructure:
    parsed, errors = rep.parse_object(data)
    assert parsed is not None and not errors, errors
    return parsed


def signature(source: str) -> inputs.Signature:
    return inputs.signature_from_ast(ast.parse(source).body[0])


def test_the_problems_numbers_and_the_cases_of_each_kind():
    found = structure()
    assert edge_probes.numbers(found) == [10.0, 100.0]
    ints = [(kind, value.label) for kind, value in edge_probes.values_for({"t": "int"}, found)]
    assert ints == [("minimal", "10"), ("maximal", "100"), ("unconstrained", "101"), ("unconstrained", "-1")]
    lists = [(kind, value.label) for kind, value in edge_probes.values_for({"t": "list", "of": {"t": "int"}}, found)]
    assert lists == [("symmetric", "[1, 2, 3, 2, 1]"), ("degenerate", "[0, 0, 0]"), ("unconstrained", "[2, 1, 2]"),
                     ("unconstrained", "[5, 4, 3, 2, 1]"), ("unconstrained", "[3, -1, 2]"),
                     ("maximal", "list(100 random int)")]
    assert [kind for kind, _ in edge_probes.values_for({"t": "str"}, found)] == ["symmetric", "degenerate"]
    assert edge_probes.values_for({"t": "dict"}, found) == []


def test_cases_vary_one_parameter_then_swap_two_of_the_same_type_and_stay_bounded():
    cases = edge_probes.structure_cases(structure())(signature("def f(a: int, b: int): pass"), "f")
    labels = [case.label for case in cases]
    assert len(cases) == edge_probes.MAX_CASES and len(set(labels)) == len(labels)
    assert labels[0] == "f(10, 1)  # structure: minimal" and cases[0].varied == "a"
    plain = edge_probes.structure_cases(structure({"entities": ["x"], "objective": {"sense": "find", "of": "x"}}))
    assert [c.label for c in plain(signature("def f(a: int, b: int): pass"), "f")] == [
        "f(1, 3)  # structure: symmetric (swapped)"]
    assert edge_probes.structure_cases(structure())(signature("def f(a: 'Weird'): pass"), "f") == []


def test_off_or_without_a_structure_the_probe_job_is_unchanged(tmp_path):
    def loop(on: bool, with_structure: bool):
        settings = SimpleNamespace(reasoning=SimpleNamespace(edge_probes=on), agent=SimpleNamespace())
        contract = IntentContract(goal="seats")
        contract.structure = structure() if with_structure else None
        return SimpleNamespace(_services=SimpleNamespace(settings=settings), intent=contract)

    assert edge_probes.options_for(loop(False, True)) == {}
    assert edge_probes.options_for(loop(True, False)) == {}
    options = edge_probes.options_for(loop(True, True))["options"]
    assert options.extra_cases is not None and options.budget_s == ProbeOptions().budget_s
    (tmp_path / "calc.py").write_text(CODE, encoding="utf-8")
    from engine.coding.assist.probes.runner import select_targets

    targets, _ = select_targets(tmp_path, [(tmp_path / "calc.py", None)], max_functions=8)
    plain = build_config(tmp_path, targets, tmp_path / "a", ProbeOptions(), ["edge"])
    again = build_config(tmp_path, targets, tmp_path / "b", ProbeOptions(extra_cases=None), ["edge"])
    assert json.dumps(plain["targets"]) == json.dumps(again["targets"])
    more = build_config(tmp_path, targets, tmp_path / "c", options, ["edge"])
    assert len(more["targets"][0]["cases"]) > len(plain["targets"][0]["cases"])


def test_a_crash_only_a_structural_case_finds_is_reported_by_the_same_rules(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "calc.py").write_text(CODE, encoding="utf-8")
    changes = [(root / "calc.py", None)]
    plain = asyncio.run(probe_changes(None, root, changes, modes=["edge"], options=ProbeOptions(**FAST),
                                      executor=local_executor, work_dir=tmp_path / "plain"))
    assert not [f for f in plain.findings if f.kind == EDGE_CRASH and "seat(" in f.text]       # types alone: none
    with_structure = ProbeOptions(**FAST, extra_cases=edge_probes.structure_cases(structure()))
    started = time.perf_counter()
    found = asyncio.run(probe_changes(None, root, changes, modes=["edge"], options=with_structure,
                                      executor=local_executor, work_dir=tmp_path / "structure"))
    elapsed = (time.perf_counter() - started) * 1000
    crashes = [f.text for f in found.findings if f.kind == EDGE_CRASH]
    assert any("seat(100)  # structure: maximal" in text and "IndexError" in text for text in crashes), crashes
    assert not any("too many guests" in text for text in crashes)                # the deliberate raise stays silent
    print(f"\nprobe job with the structural cases: {elapsed:.0f} ms (local executor, two functions)")


def test_the_cost_of_building_the_cases():
    build = edge_probes.structure_cases(structure())
    target = signature("def f(a: int, b: list[int], c: str): pass")
    times = []
    for _ in range(200):
        started = time.perf_counter()
        build(target, "f")
        times.append((time.perf_counter() - started) * 1000)
    times.sort()
    print(f"\nstructural cases for three parameters: median {times[100]:.3f} ms, max {times[-1]:.3f} ms")
    assert times[100] < 5
