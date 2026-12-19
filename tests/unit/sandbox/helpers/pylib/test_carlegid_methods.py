"""
carlegid_math/methods.py (RSN-2): the solvers the method library needed and the laboratory lacked, standard library
only, so they run here as in the sandbox. Each one on a case with a known answer, its independent check agreeing, and
the case it must refuse or flag.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PYLIB = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "pylib"
sys.path.insert(0, str(PYLIB))

from carlegid_math import methods  # noqa: E402
from carlegid_math.core import MathLabError  # noqa: E402


def verified(answer: dict) -> dict:
    assert answer["status"] == "verified", answer["checks"]
    return answer["result"]


def test_knapsack_against_brute_force():
    result = verified(methods.knapsack([12, 7, 11, 8, 9], [24, 13, 23, 15, 16], 26, list("abcde")))
    assert result == {"value": 51, "items": ["b", "c", "d"], "weight": 26}
    assert verified(methods.knapsack([5], [10], 4))["items"] == []
    with pytest.raises(MathLabError):
        methods.knapsack([1.5], [2], 3)


def test_csp_tells_one_solution_from_several_and_none():
    domains = {"a": [1, 2, 3], "b": [1, 2, 3], "c": [1, 2, 3]}
    unique = verified(methods.csp_solve(domains, [["all_different", ["a", "b", "c"]], ["<", "a", "b"], ["<", "b", "c"]]))
    assert unique["unique"] and unique["solutions"] == [{"a": 1, "b": 2, "c": 3}]
    several = verified(methods.csp_solve(domains, [["!=", "a", "b"]]))
    assert several["count"] == 2 and several["unique"] is False
    assert verified(methods.csp_solve(domains, [["<", "a", "b"], ["<", "b", "a"]]))["count"] == 0
    with pytest.raises(MathLabError):
        methods.csp_solve(domains, [["~", "a", "b"]])


def test_arc_consistency_forces_values_and_finds_contradictions():
    forced = verified(methods.arc_consistency({"x": [1, 2, 3], "y": [1, 2, 3], "z": [1, 2, 3]},
                                              [["<", "x", "y"], ["<", "y", "z"]]))
    assert forced["forced"] == {"x": 1, "y": 2, "z": 3} and not forced["unsatisfiable"]
    partial = verified(methods.arc_consistency({"x": [1, 2, 3, 4], "y": [1, 2, 3, 4]}, [["<", "x", "y"], ["!=", "x", 1]]))
    assert partial["domains"] == {"x": [2, 3], "y": [3, 4]} and partial["removed"]["x"] == [1, 4]
    empty = verified(methods.arc_consistency({"x": [1, 2], "y": [1, 2]}, [["<", "x", "y"], ["<", "y", "x"]]))
    assert empty["unsatisfiable"]


def test_master_theorem_three_cases():
    assert verified(methods.master_theorem(2, 2, 1))["growth"] == "Theta(n^1 log^1 n)"        # merge sort
    binary = verified(methods.master_theorem(1, 2, 0))
    assert binary["case"] == 2 and binary["growth"] == "Theta(n^0 log^1 n)"                    # binary search
    assert verified(methods.master_theorem(8, 2, 2))["case"] == 1                               # n^3
    assert verified(methods.master_theorem(2, 2, 2))["growth"] == "Theta(n^2)"                 # case 3
    with pytest.raises(MathLabError):
        methods.master_theorem(2, 1, 1)


def test_monotone_search_finds_the_threshold_and_flags_a_non_monotone_test():
    found = verified(methods.monotone_search(lambda x: x >= 4321, 10, 60000))
    assert found["smallest"] == 4321 and found["calls"] <= 17
    assert methods.monotone_search(lambda x: False, 0, 10)["result"]["smallest"] is None
    bumpy = methods.monotone_search(lambda x: 20 <= x <= 30 or x >= 90, 0, 100)
    assert bumpy["status"] == "DISAGREEMENT"                     # true, then false, then true: reported, not hidden


def test_queue_mmc_against_closed_forms_and_refusing_an_unstable_queue():
    one = verified(methods.queue_mmc(4, 5, 1))
    assert one["Lq"] == pytest.approx(3.2) and one["W"] == pytest.approx(1.0)
    three = verified(methods.queue_mmc(12, 5, 3))
    assert three["utilisation"] == pytest.approx(0.8) and three["p_wait"] == pytest.approx(0.6472, abs=1e-4)
    with pytest.raises(MathLabError, match="unstable"):
        methods.queue_mmc(12, 5, 2)


def test_pareto_front_and_weighted_pick():
    options = {"S1": {"cost": 10, "days": 5}, "S2": {"cost": 8, "days": 7}, "S3": {"cost": 12, "days": 4},
               "S4": {"cost": 11, "days": 6}}
    result = verified(methods.pareto_front(options, {"cost": "min", "days": "min"}, {"cost": 1, "days": 0}))
    assert result["front"] == ["S1", "S2", "S3"] and result["dominated"] == ["S4"] and result["pick"] == "S2"
    assert verified(methods.pareto_front(options, {"cost": "min", "days": "min"}, {"cost": 0, "days": 1}))["pick"] == "S3"


def test_bayes_base_rate_and_sequential_evidence():
    result = verified(methods.bayes_update({"faulty": 0.01, "good": 0.99}, {"faulty": 0.9, "good": 0.05}))
    assert result["posterior"]["faulty"] == pytest.approx(0.009 / (0.009 + 0.0495))
    twice = verified(methods.bayes_update({"faulty": 0.01, "good": 0.99}, {"faulty": [0.9, 0.9], "good": [0.05, 0.05]}))
    assert twice["posterior"]["faulty"] > 0.7 and twice["most_probable"] == "faulty"
    with pytest.raises(MathLabError):
        methods.bayes_update({"a": 0.5, "b": 0.4}, {"a": 1, "b": 1})


def test_most_informative_measurement_by_mutual_information():
    priors = {h: 0.25 for h in ("M1", "M2", "M3", "M4")}
    tests = {"A": {"M1": "l", "M2": "l", "M3": "r", "M4": "r"}, "B": {"M1": "y", "M2": "n", "M3": "n", "M4": "n"},
             "noisy": {h: {"y": 0.5, "n": 0.5} for h in priors}}
    result = verified(methods.most_informative(priors, tests))
    assert result["best"] == "A" and result["gains_bits"]["A"] == pytest.approx(1.0)
    assert result["gains_bits"]["B"] == pytest.approx(0.8113, abs=1e-4) and result["gains_bits"]["noisy"] == pytest.approx(0)


def test_state_machine_reachability_dead_ends_and_routes():
    machine = {"new": {"pay": "paid", "cancel": "cancelled"}, "paid": {"ship": "shipped"}, "shipped": {"deliver": "done"},
               "refunded": {}}
    result = verified(methods.state_machine(machine, "new", ["done", "refunded"]))
    assert result["unreachable"] == ["refunded"] and result["routes"] == {"done": ["pay", "ship", "deliver"],
                                                                         "refunded": None}
    assert result["dead_ends"] == ["cancelled", "done", "refunded"]
