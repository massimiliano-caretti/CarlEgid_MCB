"""
RSN-2, the method library (engine/agents/reasoning/methods/, switch reasoning.method_hints): every card valid and
versioned, every seed solver on its worked example, the owner's six-activity case (2 shifts with proven optimality, 3
with A-C), misleading analogies refused with the failed conditions named, one optional hint in the single hint slot,
and nothing at all with the switch off.
"""

from __future__ import annotations

import copy
import itertools
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning import slot
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import NO_METHOD, Exposure
from engine.agents.reasoning.methods import library, matcher

ROOT = Path(__file__).resolve().parents[4]
PYLIB = ROOT / "engine" / "sandbox" / "helpers" / "pylib"
SEEDS = {"graph_colouring", "shortest_path", "dynamic_programming", "constraint_satisfaction", "divide_and_conquer",
         "monotone_binary_search", "queueing", "negative_feedback", "constraint_propagation", "inverse_problem",
         "multi_objective", "bayesian_inference", "most_informative_measurement", "state_machine", "monte_carlo",
         "bin_packing", "reuse_by_key", "widest_path"}          # the last three: RSN-2's recorded gaps, closed
OWNER = {"A": "DF", "B": "CE", "C": "BF", "D": "AE", "E": "BD", "F": "AC"}


def cards() -> dict[str, library.Card]:
    return {c.id: c for c in library.load()}


def structure(**data) -> rep.ProblemStructure:
    parsed, errors = rep.parse_object(data)
    assert parsed is not None, errors
    return parsed


def example(card_id: str, **changes) -> rep.ProblemStructure:
    data = copy.deepcopy(cards()[card_id]["example"]["structure"])
    for key, value in changes.items():
        data[key] = value
    return structure(**data)


def lookup(value, path: str):
    for part in path.split("."):
        value = value[part]
    return value


def agrees(result: dict, expected: list) -> None:
    for path, want, tolerance in expected:
        got = lookup(result, path)
        if isinstance(want, (int, float)) and not isinstance(want, bool):
            assert abs(float(got) - want) <= tolerance, (path, got, want)
        else:
            assert got == want, (path, got, want)


# --------------------------------------------------------------------------- #
# The cards
# --------------------------------------------------------------------------- #

def test_the_library_holds_the_seed_methods_as_versioned_cards():
    library.load.cache_clear()
    found = cards()
    assert set(found) == SEEDS
    for card in found.values():
        assert card.key == f"{card.id}@{card.version}" and card.version >= 1
        assert all(card[k].strip() for k in ("principle", "prerequisite", "counterexample"))
        assert card["limitations"] and card["domains"] and card["example"]["answer"]
    assert library.version().startswith(f"{len(SEEDS)} cards ")
    assert library.version() == library.version(library.load())          # deterministic


def test_validation_names_what_a_broken_card_lacks():
    good = copy.deepcopy(cards()["graph_colouring"].data)
    assert library.validate(good) == []
    for key, broken, expected in [
            ("principle", "", "principle must be a text"), ("version", 0, "version must be a positive integer"),
            ("signature", {"objective": ["min"], "any": ["relation:likes"]}, "signature atom relation:likes"),
            ("applicable_when", [{"id": "x", "text": "t", "test": {"no_relation": "likes"}}], "not in the structure"),
            ("solver", {"kind": "magic"}, "solver needs kind")]:
        card = copy.deepcopy(good)
        card[key] = broken
        assert any(expected in p for p in library.validate(card)), (key, library.validate(card))
    card = copy.deepcopy(good)
    del card["counterexample"]
    assert library.validate(card) == ["missing counterexample"]


def test_no_card_names_the_held_out_domain_or_a_held_out_problem():
    split = json.loads((ROOT / "eval" / "reasoning" / "split.json").read_text(encoding="utf-8"))
    for card in library.load():
        text = json.dumps(card.data).lower()
        assert split["held_out_domain"] not in text, card.id
        assert not any(problem_id in text for problem_id in split["held_out"]), card.id


def test_each_card_example_picks_its_own_method():
    for card in library.load():
        found = matcher.match(example(card.id))
        assert found.chosen is not None and found.chosen.key == card.key, (card.id, found.admissible)


# --------------------------------------------------------------------------- #
# The seed solvers on their worked examples
# --------------------------------------------------------------------------- #

def test_the_standard_library_solvers_reproduce_their_examples():
    sys.path.insert(0, str(PYLIB))
    from carlegid_math import methods

    ran = 0
    for card in library.load():
        solver = card["solver"]
        if solver["kind"] != "methods":
            continue
        assert solver["function"] in solver["call"]
        for run in [card["example"]] + list(card["example"].get("variants") or []):
            args = dict(run["solver_args"])
            if solver["function"] == "monotone_search":
                args["predicate"] = eval("lambda x: " + card["example"]["predicate"])  # noqa: S307 (the card's own)
            answer = getattr(methods, solver["function"])(**args)
            assert answer["status"] == "verified", (card.id, answer["checks"])
            agrees(answer["result"], run["expected"])
        ran += 1
    assert ran == 13


def find_python(*modules: str) -> str | None:
    for candidate in (os.environ.get("CARLEGID_AGENT_PYTHON"),
                      str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable):
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


LAB_RUNNER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import carlegid_math as gm
out = {}
for key, name, args in json.loads(sys.argv[2]):
    out[key] = gm.run(name, args, gm.Context(digits=15, outputs="", seed=0))
print(json.dumps(out, default=str))
"""


@pytest.mark.skipif(find_python("networkx", "sympy", "numpy", "scipy") is None, reason="no laboratory Python")
def test_the_laboratory_solvers_reproduce_their_examples_and_the_owner_case():
    calls, expected = [], {}
    for card in library.load():
        if card["solver"]["kind"] == "math_lab":
            runs = [card["example"]] + list(card["example"].get("variants") or [])
            for index, run in enumerate(runs):
                key = f"{card.id}#{index}"
                calls.append((key, card["solver"]["operation"], run["solver_args"]))
                expected[key] = run["expected"]
    assert len({key.split("#")[0] for key in expected}) == 5
    done = subprocess.run([find_python("networkx", "sympy", "numpy", "scipy"), "-c", LAB_RUNNER, str(PYLIB),
                           json.dumps(calls)], capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-2000:]
    out = json.loads(done.stdout)
    for key, want in expected.items():
        assert out[key]["status"] == "verified", (key, out[key]["checks"])
        agrees(out[key]["result"], want)
    shifts = out["graph_colouring#0"]["result"]["colouring"]                  # the owner's case: the two shifts
    groups = sorted(sorted(n for n, c in shifts.items() if c == colour) for colour in set(shifts.values()))
    assert groups == [["A", "C", "E"], ["B", "D", "F"]]
    assert out["graph_colouring#1"]["result"]["chromatic_number"] == 3


def fewest_shifts(conflicts: dict[str, str]) -> tuple[int, list[list[str]]]:
    """An independent exhaustive search: the smallest k with a proper k-colouring, and its groups."""
    names = sorted(conflicts)
    for k in range(1, len(names) + 1):
        for colours in itertools.product(range(k), repeat=len(names)):
            given = dict(zip(names, colours))
            if all(given[a] != given[b] for a in names for b in conflicts[a]):
                return k, sorted(sorted(n for n in names if given[n] == c) for c in range(k))
    raise AssertionError("unreachable")


def test_the_owner_case_two_shifts_proven_and_three_with_a_c():
    k, groups = fewest_shifts(OWNER)
    assert (k, groups) == (2, [["A", "C", "E"], ["B", "D", "F"]])
    assert "D" in OWNER["A"]                     # the lower bound: A and D cannot share, so one shift is impossible
    with_ac = {**OWNER, "A": OWNER["A"] + "C", "C": OWNER["C"] + "A"}
    assert fewest_shifts(with_ac)[0] == 3        # the triangle A-C-F needs three
    assert {"C", "F"} <= set(with_ac["A"]) and "F" in with_ac["C"]
    # the card's example is exactly this case, and its variant adds A-C
    card = cards()["graph_colouring"]["example"]
    edges = {frozenset(e) for e in card["solver_args"]["edges"]}
    assert edges == {frozenset((a, b)) for a, others in OWNER.items() for b in others}
    assert {frozenset(e) for e in card["variants"][0]["solver_args"]["edges"]} == edges | {frozenset("AC")}
    assert "{A, C, E} and {B, D, F}" in card["answer"]


# --------------------------------------------------------------------------- #
# Misleading analogies: refused, with the failed condition named
# --------------------------------------------------------------------------- #

MISLEADING = [
    ("graph_colouring", dict(constraints=[{"kind": "capacity", "text": "at most 3 per shift"}]), "no_group_capacity"),
    ("graph_colouring", dict(relations=[{"kind": "conflict", "between": ["A", "D"]},
                                        {"kind": "together", "between": ["B", "C"]}]), "only_pairwise_conflicts"),
    ("shortest_path", dict(properties=["bottleneck"]), "costs_add"),
    ("shortest_path", dict(properties=["visit_all"]), "one_route"),
    ("monotone_binary_search", dict(properties=["threshold"]), "monotone"),
    ("queueing", dict(quantities={"arrival_rate": 6, "service_rate": 5, "servers": 1}), "stable"),
    ("negative_feedback", dict(properties=["feedback", "positive_feedback", "model_known"]), "corrective_loop"),
    ("bayesian_inference", dict(properties=["uncertain", "likelihood_known", "observations_given"]), "prior_known"),
    ("divide_and_conquer", dict(properties=["independent_subproblems", "combinable", "overlapping_subproblems"]),
     "no_shared_work"),
    ("monte_carlo", dict(properties=["uncertain", "sampling_ok", "model_known", "exact_needed"]), "not_exact"),
    ("bin_packing", dict(properties=["batchable", "order_dependent"]), "independent_items"),
    ("bin_packing", dict(relations=[{"kind": "conflict", "between": ["P1", "P2"]}]), "no_pairwise_conflicts"),
    ("reuse_by_key", dict(properties=["repeated_inputs", "immutable_inputs", "context_dependent"]),
     "same_answer_per_key"),
    ("reuse_by_key", dict(properties=["repeated_inputs"]), "immutable"),
    ("widest_path", dict(properties=["nonnegative_costs"]), "weakest_link"),
]


@pytest.mark.parametrize("card_id, change, condition", MISLEADING, ids=[m[2] for m in MISLEADING])
def test_a_misleading_analogy_is_refused_with_its_failed_condition(card_id, change, condition):
    key = cards()[card_id].key
    assert matcher.match(example(card_id)).chosen.key == key                 # the honest case is offered
    found = matcher.match(example(card_id, **change))
    assert key in found.refused and condition in found.refused[key], found.refused
    assert found.chosen is None or found.chosen.key != key
    assert found.reasons(key) and all("(" in r for r in found.reasons(key))


def test_an_unknown_quantity_is_not_established_and_refused():
    found = matcher.match(example("queueing", quantities={"service_rate": 5, "servers": 1}))
    assert found.refused == {"queueing@1": ["stable"]}
    assert found.reasons("queueing@1")[0].endswith(f"({matcher.UNKNOWN})")
    # the number of servers being what is minimised makes the stability a choice, not a precondition
    sizing = {"arrival_rate": 6, "service_rate": 5}
    assert matcher.match(example("queueing", quantities=sizing)).refused == {"queueing@1": ["stable"]}
    found = matcher.match(example("queueing", quantities=sizing, objective={"sense": "min", "of": "servers"}))
    assert found.chosen.key == "queueing@1"


def test_no_method_is_a_recorded_gap_not_a_forced_hint():
    batching = {"entities": ["keys", "records API"], "objective": {"sense": "min", "of": "API calls"},
                "relations": [{"kind": "depends_on", "between": ["rows", "records API"]}],
                "variables": [{"name": "batch", "domain": "set"}],
                "constraints": [{"kind": "capacity", "text": "at most 200 keys per call"}]}
    contract = IntentContract(goal="batch the calls")
    exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
    found = matcher.apply(contract, structure(**batching), exposure)
    assert found.chosen is None and contract.hint == "" and not exposure.hint_sent
    assert exposure.matched and exposure.failure_kind() == NO_METHOD


# --------------------------------------------------------------------------- #
# The single hint slot and the switch
# --------------------------------------------------------------------------- #

def test_the_hint_is_one_short_optional_line_and_the_slot_takes_one():
    for card in library.load():
        contract = IntentContract(goal="g")
        exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
        matcher.apply(contract, example(card.id), exposure)
        assert contract.hint.startswith(slot.PREFIX) and "\n" not in contract.hint
        assert len(contract.hint) <= slot.HINT_CHARS and matcher.solver_name(card) in contract.hint
        assert exposure.chosen == card.key and exposure.hint_sent and 20 <= exposure.hint_tokens <= 80
        assert exposure.library_version == library.version()
        assert not slot.offer(contract, "another hint", slot.EXPERIENCE)       # one slot: the first offer wins
    assert not slot.offer(IntentContract(goal="g"), "x", "elsewhere") and not slot.offer(None, "x", slot.METHOD)


def loop_with(method_hints: bool, structure_data: dict):
    events = []
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, method_hints=method_hints))
    loop = SimpleNamespace(intent=IntentContract(goal="assign the sessions"), _services=SimpleNamespace(
        settings=settings), _trace=SimpleNamespace(event=lambda kind, text, **data: events.append((kind, data))))
    exposure = reasoning_turn.after_contract(loop, {"structure": json.dumps(structure_data)})
    return loop, exposure, events


def test_the_switch_off_leaves_no_hint_and_on_ends_the_note_with_it():
    data = cards()["graph_colouring"]["example"]["structure"]
    loop, exposure, events = loop_with(False, data)
    assert loop.intent.structure is not None and loop.intent.hint == "" and not exposure.matched
    off_note = loop.intent.note()
    assert slot.PREFIX not in off_note and events[0][1]["matched"] is False

    loop, exposure, events = loop_with(True, data)
    note = loop.intent.note()
    assert exposure.chosen == "graph_colouring@1" and note.rstrip().splitlines()[-1] == loop.intent.hint
    assert note.count(slot.PREFIX) == 1 and note.replace("\n" + loop.intent.hint, "") == off_note
    assert events[0][1]["chosen"] == "graph_colouring@1" and events[0][1]["hint_sent"] is True
    assert IntentContract.from_state(loop.intent.to_state()).hint == loop.intent.hint
    # a structure that fails the schema: no matcher, no hint
    loop, exposure, _events = loop_with(True, {"entities": ["a"]})
    assert loop.intent.hint == "" and not exposure.matched


def test_matching_is_deterministic_and_fast():
    structures = [example(card.id) for card in library.load()]
    first = [matcher.match(s).chosen.key for s in structures]
    started = time.perf_counter()
    for _ in range(20):
        assert [matcher.match(s).chosen.key for s in structures] == first
    assert (time.perf_counter() - started) / (20 * len(structures)) < 0.005     # well under 5 ms a structure
