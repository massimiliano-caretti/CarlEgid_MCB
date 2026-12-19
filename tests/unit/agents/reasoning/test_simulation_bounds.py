"""
Two gaps of RSN-3 and RSN-7 closed (engine/agents/reasoning/simulation.py, edge_probes.py model_bounds and regime_line,
carlegid_math/simulation.py bounds):

  min servers   a problem that MINIMISES the number of servers or workers is searched before it runs: the smallest
                stable count (utilisation < 1), not the default of one server that the queue refuses as unstable
  bounds        with reasoning.edge_probes on too, the model is probed at each argument's degenerate, minimal and
                maximal values in the same sandboxed run, and the points where the answer changes regime are found by
                bisection and reported (exposure.simulation["bounds"], ["regimes"]); off, the run is as before
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.reasoning import edge_probes, simulation, slot
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning.exposure import Exposure

PYLIB = Path(__file__).resolve().parents[4] / "engine" / "sandbox" / "helpers" / "pylib"
WORKERS = {"entities": ["jobs", "workers"], "objective": {"sense": "min", "of": "number of workers"},
           "properties": ["random_arrivals", "memoryless", "steady_state"],
           "quantities": {"arrival_rate": 12, "service_rate": 5}}


def structure(data: dict) -> rep.ProblemStructure:
    parsed, errors = rep.parse_object(data)
    assert parsed is not None and not errors, errors
    return parsed


def run_models(runs: list[dict]) -> list[dict]:
    if str(PYLIB) not in sys.path:
        sys.path.insert(0, str(PYLIB))
    from carlegid_math.simulation import run_models as local

    return local(runs)


async def local(runs: list[dict]) -> list[dict]:
    return run_models(runs)


def turn(edge: bool, request: str = "") -> tuple[SimpleNamespace, Exposure, list]:
    calls = []

    async def counting(runs):
        calls.append(runs)
        return run_models(runs)
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, simulation=True, edge_probes=edge))
    loop = SimpleNamespace(intent=IntentContract(goal="fewest workers"), _trace=None, _request_text=request,
                           _services=SimpleNamespace(settings=settings))
    exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
    asyncio.run(simulation.apply_turn(loop, loop.intent, structure(WORKERS), exposure, runner=counting))
    return loop, exposure, calls


# --------------------------------------------------------------------------- #
# The smallest stable server count
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("arrival, service, servers", [(12, 5, 3), (10, 5, 3), (4, 5, 1), (0.5, 0.1, 6)])
def test_the_smallest_stable_count_is_searched(arrival, service, servers):
    assert simulation.stable_servers({"arrival_rate": arrival, "service_rate": service}) == servers
    assert arrival / (servers * service) < 1 and (servers == 1 or arrival / ((servers - 1) * service) >= 1)
    assert simulation.stable_servers({"arrival_rate": 0, "service_rate": 5}) is None


def test_a_minimised_server_count_runs_instead_of_failing_at_one_server():
    model = simulation.build(structure(WORKERS))
    assert model.args == {"arrival_rate": 12, "service_rate": 5, "servers": 3}
    assert model.searched == {"servers": "the smallest stable (utilisation < 1)"}
    assert model.assumptions[0] == "servers=3: the smallest stable (utilisation < 1) (searched)"
    old = run_models([{"call": model.call, "args": {**model.args, "servers": 1}}])[0]    # the default of before
    assert not old["ok"] and "unstable" in old["error"]
    loop, exposure, _calls = turn(edge=False)
    assert exposure.hint_source == slot.SIMULATION and exposure.simulation["searched"] == model.searched
    assert "servers=3 searched" in loop.intent.hint and "utilisation 0.8" in loop.intent.hint
    named = {**WORKERS, "quantities": {**WORKERS["quantities"], "workers": 7}}      # given, yet what is minimised
    assert simulation.build(structure(named)).args["servers"] == 3
    estimate = {**WORKERS, "objective": {"sense": "estimate", "of": "average wait"},
                "quantities": {**WORKERS["quantities"], "servers": 4}}
    assert simulation.build(structure(estimate)).args["servers"] == 4 and not simulation.build(
        structure(estimate)).searched                                              # not minimised: as given


# --------------------------------------------------------------------------- #
# The model at its boundary values
# --------------------------------------------------------------------------- #

def test_the_boundary_values_come_from_the_problem():
    bounds = edge_probes.model_bounds({"arrival_rate": 12, "service_rate": 5, "servers": 3}, structure(WORKERS),
                                      ("servers",))
    assert bounds["servers"] == {"values": [0, 3, 12], "integer": True}
    assert bounds["arrival_rate"] == {"values": [0.0, 5.0, 120.0], "integer": False}     # ten times: none larger
    assert bounds["service_rate"] == {"values": [0.0, 5.0, 12.0], "integer": False}
    assert edge_probes.model_bounds({"edges": [["a", "b"]]}, structure(WORKERS)) == {}


def test_the_regime_changes_are_found_by_bisection():
    queue = run_models([{"call": "methods.queue_mmc", "args": {"arrival_rate": 12, "service_rate": 5, "servers": 3},
                         "bounds": {"servers": {"values": [0, 3, 12], "integer": True},
                                    "arrival_rate": {"values": [0, 5, 120]}}}])[0]
    assert queue["ok"] and queue["status"] == "probed"
    servers = [(c["at"], c["from"], c["to"]) for c in queue["result"]["servers"]["changes"]]
    assert servers[1] == (3.0, "refused: unstable", "computed") and servers[0][2] == "refused: unstable"
    rate = queue["result"]["arrival_rate"]["changes"][-1]
    assert rate["from"] == "computed" and rate["to"] == "refused: unstable" and rate["at"] == pytest.approx(15.0)
    growth = run_models([{"call": "methods.master_theorem", "args": {"a": 2, "b": 2, "d": 1},
                          "bounds": {"d": {"values": [0, 2]}}}])[0]["result"]["d"]
    assert [(c["from"], c["to"]) for c in growth["changes"]] == [("computed, case 1", "computed, case 2"),
                                                                 ("computed, case 2", "computed, case 3")]
    assert all(c["at"] == pytest.approx(1.0) for c in growth["changes"])          # the critical exponent log2(2)
    line = edge_probes.regime_line({"servers": queue["result"]["servers"]})
    assert line.startswith("servers 3: refused: unstable -> computed")         # away from the degenerate 0 first


def test_the_turn_reports_the_bounds_only_with_edge_probes_on():
    _loop, off, off_calls = turn(edge=False, request="What if the arrival rate were 14?")
    assert len(off_calls[0]) == 2 and "bounds" not in off.simulation
    loop, on, on_calls = turn(edge=True, request="What if the arrival rate were 14?")
    assert len(on_calls[0]) == 3 and "bounds" in on_calls[0][2]
    assert len(on.simulation["results"]) == 2 and on.simulation["results"][1]["ok"]     # the what-if is unchanged
    assert on.simulation["bounds"]["arrival_rate"]["changes"][-1]["at"] == pytest.approx(15.0)
    assert "arrival_rate 15: computed -> refused: unstable" in on.simulation["regimes"]
    assert on.hint_source == slot.SIMULATION and loop.intent.note().count(slot.PREFIX) == 1
