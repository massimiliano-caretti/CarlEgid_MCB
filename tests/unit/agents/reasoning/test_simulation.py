"""
RSN-3, executable simulation and counterfactuals (engine/agents/reasoning/simulation.py, switch reasoning.simulation;
the runs: engine/sandbox/helpers/pylib/carlegid_math/simulation.py through mathlab_engine.py "simulate"): the model
built from the structure only when an admissible card fits, the "what if" as the same model with one parameter
changed and the rest listed as held, the computed result in the single slot above the bare method (recorded), any
failure leaving the slot as it was, and the cost (the helper process, measured).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from engine.agents.intent import IntentContract
from engine.agents.reasoning import simulation, slot
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import Exposure
from engine.agents.reasoning.methods import matcher

ROOT = Path(__file__).resolve().parents[4]
HELPER = ROOT / "engine" / "sandbox" / "helpers" / "mathlab_engine.py"
PYLIB = HELPER.parent / "pylib"
QUEUE = {"entities": ["jobs", "workers"], "objective": {"sense": "estimate", "of": "average wait in line"},
         "properties": ["random_arrivals", "memoryless", "steady_state"],
         "constraints": [{"kind": "other", "text": "first come, first served"}],
         "quantities": {"arrival_rate": 4, "service_rate": 5, "servers": 1, "shift_hours": 8}}
REQUEST = "Jobs arrive at 4 per minute, one worker serves 5 per minute. What if the arrival rate were 4.5?"


def structure(data: dict) -> rep.ProblemStructure:
    parsed, errors = rep.parse_object(data)
    assert parsed is not None and not errors, errors
    return parsed


async def local(runs: list[dict]) -> list[dict]:
    """The helper's code in this process (the sandbox's job; its own test below runs the real helper process)."""
    if str(PYLIB) not in sys.path:
        sys.path.insert(0, str(PYLIB))
    from carlegid_math.simulation import run_models

    return run_models(runs)


def hard_loop(request: str = REQUEST, **switches):
    settings = SimpleNamespace(reasoning=SimpleNamespace(**{"problem_structure": True, **switches}))
    return SimpleNamespace(intent=IntentContract(goal="average wait"), _trace=None, _request_text=request,
                           _services=SimpleNamespace(settings=settings))


# --------------------------------------------------------------------------- #
# The model and its counterfactual
# --------------------------------------------------------------------------- #

def test_the_model_is_built_from_the_structure_and_lists_its_assumptions():
    model = simulation.build(structure(QUEUE))
    assert model.card == "queueing" and model.key == "queueing@1" and model.call == "methods.queue_mmc"
    assert model.args == {"arrival_rate": 4, "service_rate": 5, "servers": 1}
    assert "first come, first served" in model.assumptions and "shift_hours=8" in model.assumptions
    assert model.source() == ("from carlegid_math import methods\n"
                              "result = methods.queue_mmc(arrival_rate=4, service_rate=5, servers=1)")
    assert simulation.what_if(REQUEST, model) == ("arrival_rate", 4.5)
    assert simulation.what_if("e se i servers fossero 2?", model) == ("servers", 2.0)
    assert simulation.what_if("Make it faster.", model) is None
    counter = model.counterfactual("servers", 2.0)
    assert counter.args == {**model.args, "servers": 2} and counter.changed == ("servers", 1, 2)
    assert "arrival_rate=4" in counter.assumptions and "service_rate=5" in counter.assumptions
    assert model.args["servers"] == 1                                         # the original model is untouched


def test_a_structure_without_an_admissible_fitting_card_has_no_model():
    unstable = {**QUEUE, "properties": ["random_arrivals", "steady_state"]}          # not memoryless: refused
    assert simulation.build(structure(unstable)) is None
    no_numbers = {**QUEUE, "quantities": {}}
    assert simulation.build(structure(no_numbers)) is None
    colouring = {"entities": list("ABCDEF"), "objective": {"sense": "min", "of": "shifts"},
                 "relations": [{"kind": "conflict", "between": list(p)} for p in ("AC", "AD", "BE")]}
    model = simulation.build(structure(colouring))
    assert model.call == "lab.coloring" and model.args == {"edges": [["A", "C"], ["A", "D"], ["B", "E"]]}


def test_the_runs_refuse_anything_but_the_laboratory():
    answers = asyncio.run(local([{"call": "methods.queue_mmc", "args": {"arrival_rate": 4, "service_rate": 5}},
                                 {"call": "os.system", "args": {"command": "true"}},
                                 {"call": "methods.deque", "args": {}}, {"call": "methods._exact_bins", "args": {}}]))
    assert answers[0]["ok"] and answers[0]["result"]["utilisation"] == 0.8
    assert [a["ok"] for a in answers[1:]] == [False, False, False]


# --------------------------------------------------------------------------- #
# The turn: the slot, the record, failures
# --------------------------------------------------------------------------- #

def test_the_simulation_takes_the_slot_above_the_method_and_records_the_what_if():
    loop = hard_loop(method_hints=True)
    contract, shape = loop.intent, structure(QUEUE)
    exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
    matcher.apply(contract, shape, exposure)
    assert exposure.hint_source == slot.METHOD
    asyncio.run(simulation.apply_turn(loop, contract, shape, exposure, runner=local))
    assert exposure.hint_source == slot.SIMULATION and exposure.suppressed == {slot.METHOD: "queueing@1"}
    assert "run on your numbers" in contract.hint and "utilisation 0.8" in contract.hint
    assert "if arrival_rate=4.5: utilisation 0.9" in contract.hint and contract.note().count(slot.PREFIX) == 1
    record = exposure.simulation
    assert record["what_if"]["held"][:2] == ["service_rate=5", "servers=1"] and record["results"][1]["ok"]
    assert exposure.item_ms["simulation"] > 0


def test_a_failed_run_leaves_the_slot_as_it_was():
    async def broken(runs):
        raise RuntimeError("no sandbox")

    loop = hard_loop(method_hints=True)
    exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
    matcher.apply(loop.intent, structure(QUEUE), exposure)
    before = loop.intent.hint
    asyncio.run(simulation.apply_turn(loop, loop.intent, structure(QUEUE), exposure, runner=broken))
    assert loop.intent.hint == before and exposure.hint_source == slot.METHOD and "no sandbox" in exposure.simulation["error"]


def test_the_turn_entry_point_runs_it_only_with_the_switch(monkeypatch):
    calls = []

    async def counting(runs):
        calls.append(runs)
        return await local(runs)
    monkeypatch.setattr(simulation, "sandbox_runner", lambda loop: counting)
    fields = {"structure": json.dumps(QUEUE)}
    off = hard_loop(method_hints=True, simulation=False)
    off_exposure = asyncio.run(reasoning_turn.after_contract_async(off, dict(fields)))
    assert not calls and off_exposure.simulation == {} and off_exposure.hint_source == slot.METHOD
    on = hard_loop(method_hints=True, simulation=True)
    on_exposure = asyncio.run(reasoning_turn.after_contract_async(on, dict(fields)))
    assert len(calls) == 1 and on_exposure.hint_source == slot.SIMULATION and on_exposure.hint_delivered
    assert on.intent.note().startswith(off.intent.note().rsplit("\n", 1)[0])  # only the slot's line differs
    assert asyncio.run(reasoning_turn.after_contract_async(on, {})) is None and len(calls) == 1


def test_the_helper_process_runs_the_model_and_its_cost_is_measured():
    """The real helper (mathlab_engine.py "simulate") as the sandbox runs it, without the sandbox's own start."""
    model = simulation.build(structure(QUEUE))
    runs = [{"call": m.call, "args": m.args} for m in (model, model.counterfactual("servers", 2))]
    timings, answer = [], {}
    for _ in range(3):
        started = time.perf_counter()
        done = subprocess.run([sys.executable, "-I", str(HELPER), json.dumps({"operation": "simulate",
                                                                              "args": {"runs": runs}})],
                              capture_output=True, text=True, timeout=60)
        timings.append((time.perf_counter() - started) * 1000)
        answer = json.loads(done.stdout.strip().splitlines()[-1].split(" ", 1)[1])
    assert answer["ok"] and [r["ok"] for r in answer["result"]] == [True, True]
    assert answer["result"][1]["result"]["utilisation"] == 0.4
    print(f"\nRSN-3 helper process (model + counterfactual): median {sorted(timings)[1]:.0f} ms")
    assert sorted(timings)[1] < 5000
