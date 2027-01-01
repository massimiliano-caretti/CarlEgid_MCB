"""
Automatic delegation only when the Agent Gate is certain (engine/domains/framework/gate_certainty.py, owner decision
2026-10-14): the certainty of a tier-A match by its source, the agent.gate_auto_certainty threshold, never a network
user, never a coding turn for a non-coding agent, never a near miss (the routing corpus and the delegation eval).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.framework import agent_gate as gate
from engine.domains.framework import gate_certainty, on_demand
from engine.domains.framework.on_demand import Decision, Offer

PROJECT_DIR = Path(__file__).resolve().parents[4]


def _settings(certainty=None):
    values = {"gate_auto_delegate": True, "harness_delegation": "auto", "gate_learning": False}
    if certainty is not None:
        values["gate_auto_certainty"] = certainty
    return SimpleNamespace(agent=SimpleNamespace(**values))


def _request(restricted=False):
    return SimpleNamespace(plan_mode=False, autonomous=False, fixed_tools=None, channel=None, restricted=restricted)


def _classify(offer, text, explicit=False, action="create", certainty=None, restricted=False):
    return gate.classify(gate.GateRecord(), Decision([offer]), [], text, [], explicit, action,
                         _request(restricted), _settings(certainty))


TEXT = "calcola gli autovalori e gli autovettori della matrice simmetrica [[2,1],[1,2]] con il determinante"


def _trigger(strength):
    return Offer("mathematics", "domain", on_demand.R_TRIGGER, "autovalori", strength=strength)


def test_certainty_by_source():
    named = _classify(Offer("mathematics", "domain", on_demand.R_NAMED, "named in words"), TEXT, explicit=True)
    assert (named.tier, named.certainty, named.auto) == ("A", 1.0, True)
    one_fits = _classify(_trigger(1), "usa un agente: " + TEXT, explicit=True)
    assert (one_fits.tier, one_fits.certainty, one_fits.auto) == ("A", 0.9, True)
    assert [_classify(_trigger(n), TEXT).certainty for n in (2, 3, 4, 7)] == [0.8, 0.9, 1.0, 1.0]
    assert gate_certainty.threshold(_settings()) == gate_certainty.DEFAULT_CERTAINTY == 0.9
    assert gate_certainty.threshold(_settings("bad")) == 0.9 and gate_certainty.threshold(_settings(4)) == 1.0


def test_below_the_threshold_stays_tier_a_without_moving():
    record = _classify(_trigger(2), TEXT)
    assert (record.tier, record.chosen, record.auto) == ("A", "mathematics", False)
    assert record.reasons[-1] == "not automatic: certainty 0.80 < 0.90" and record.guards == []
    assert _classify(_trigger(2), TEXT, certainty=0.8).auto                          # the owner's threshold
    assert _classify(_trigger(3), TEXT).auto


def test_never_for_a_network_user():
    record = _classify(Offer("mathematics", "domain", on_demand.R_NAMED, "named"), TEXT, explicit=True,
                       restricted=True)
    assert record.tier == "A" and not record.auto and record.reasons[-1] == "not automatic: network user"


def test_auto_delegation_off_sets_no_certainty():
    record = gate.classify(gate.GateRecord(), Decision([_trigger(4)]), [], TEXT, [], False, "create", _request(),
                           SimpleNamespace(agent=SimpleNamespace(gate_auto_delegate=False, harness_delegation="auto")))
    assert (record.tier, record.auto, record.certainty) == ("A", False, None)


def _loop(chosen, coding):
    record = gate.GateRecord(candidates=[Offer(chosen, "domain", on_demand.R_NAMED, "named")], tier="A",
                             chosen=chosen, auto=True, reasons=["explicit request"])
    ctx = SimpleNamespace(delegation=SimpleNamespace(gate=record), delegation_depth=0)
    loop = SimpleNamespace(_services=SimpleNamespace(settings=_settings()), _config=SimpleNamespace(coding=coding),
                           _ctx=ctx)
    return loop, record


@pytest.mark.parametrize("chosen,coding,moves", [("physics", False, True), ("physics", True, False),
                                                 ("sysadmin", True, True), ("julia", True, True),
                                                 ("security", True, True)])
def test_coding_turn_moves_only_for_a_coding_agent(monkeypatch, chosen, coding, moves):
    from engine.agents.loop import harness_delegation

    scheduled = []
    monkeypatch.setattr(harness_delegation, "allowed", lambda loop: True)
    monkeypatch.setattr(harness_delegation, "schedule", lambda loop, agent, why, **kw: scheduled.append(agent))
    loop, record = _loop(chosen, coding)
    asyncio.run(gate.open_turn(loop))
    assert scheduled == ([chosen] if moves else [])
    if not moves:
        assert not record.auto and record.guards == ["coding turn"]
        assert record.reasons[-1] == "not automatic: coding turn"


def test_coding_agents_are_the_computing_family_and_the_coder():
    assert gate_certainty.coding_agents() == {"coder", "julia", "security", "sysadmin"}


def _gate_eval():
    from tests.support.script_folders import add_script_folders
    add_script_folders("eval")
    import run_delegation_eval as ev
    return ev


def test_no_automatic_delegation_on_a_near_miss():
    """The routing corpus's near misses and the delegation eval's near misses / conversation questions: never an
    automatic delegation, even with every tier-A match moving (certainty 0)."""
    from tests.support.routing_corpus import NEAR_MISS

    ev = _gate_eval()
    for text in NEAR_MISS:
        assert ev.offline_gate({"message": text}, 0.0)[0] == "", text
    summary = ev.gate_summary(ev.load_cases(), gate_certainty.DEFAULT_CERTAINTY)
    assert summary["false_auto_near_miss"] == 0 and summary["wrong_auto"] == []
    assert summary["auto_precision"] == 1.0 and summary["auto_delegations"] >= 10
    assert summary["model_calls_added_by_gate"] == 0
