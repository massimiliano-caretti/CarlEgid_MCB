"""
The reasoning layer changes nothing on a turn that is not hard: with EVERY reasoning switch on (RSN-1..RSN-10,
RSN-M1, RSN-M4, every bool of ReasoningSettings), the golden coding turn and a simple turn of the real ChatRunner
(tests/unit/agents/chat/test_turn_characterisation.py, scripted model) emit the same events and send the same
requests, byte for byte, as recorded with every switch off (tests/fixtures/chat/turn_golden.json).
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from engine.core.settings.lab import ReasoningSettings
from tests.unit.agents.chat.test_turn_characterisation import GOLDEN, scenario_coding, scenario_normal

SWITCHES = [item.name for item in dataclasses.fields(ReasoningSettings) if item.type in (bool, "bool")]


def test_every_switch_is_off_by_default():
    assert len(SWITCHES) == 12 and not any(getattr(ReasoningSettings(), name) for name in SWITCHES)
    assert {"problem_structure", "method_hints", "subtask_memory", "exposure_counters", "simulation",
            "rule_induction", "backward_planning", "causal_hypotheses", "edge_probes", "assistant_model",
            "method_ranker"} <= set(SWITCHES)


@pytest.mark.parametrize("name", ["coding", "normal"])
def test_with_every_switch_on_a_turn_that_is_not_hard_is_byte_identical(name, services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for switch in SWITCHES:
        setattr(services.settings.reasoning, switch, True)
    from engine.agents.reasoning import turn as reasoning_turn

    asked, original = [], reasoning_turn.asks
    monkeypatch.setattr(reasoning_turn, "asks", lambda loop, text: asked.append(original(loop, text)) or asked[-1])
    result = scenario_coding(services, tmp_path) if name == "coding" else scenario_normal(services)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))[name]
    assert json.loads(json.dumps(result)) == golden
    assert all(found == {"structure": False} for found in asked)     # consulted (when the turn has the side
                                                                       # question) and bypassed: not hard


def test_each_items_cost_on_a_hard_turn_is_measured():
    """scripts/eval/reasoning_overhead.py --items: each item's own time on the turn path, the slot's winner."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts" / "eval"))
    import reasoning_overhead as overhead

    cases = {case["id"]: case for case in overhead.load()}
    rule = overhead.measure(cases["ov-rule"], items=True)
    assert rule["source"] == "rule" and rule["hint"] == "rule@1:2 * x + 5"
    assert set(rule["item_ms"]) == {"method", "rule", "plan", "simulation"} and rule["item_ms"]["rule"] < 200
    assert rule["refused"] == ["monotone_binary_search@1"] and rule["suppressed"] == {}   # no admissible method
