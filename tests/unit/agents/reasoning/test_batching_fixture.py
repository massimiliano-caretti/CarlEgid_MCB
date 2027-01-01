"""
The method-ranker report's batching fixture (docs/research/2026-12-19-coding-method-ranker.md §1) as a test of the
RSN-2 matcher: "a service is slow because it requests thousands of records".

  many distinct keys, bulk reads supported       -> bounded batches (bin_packing)
  repeated keys within one immutable snapshot    -> reuse by key (reuse_by_key)
  neither condition established                  -> silence (a recorded "no method" gap, no hint)

and each row's deliberately misleading variant: reads that must observe the writes made in between (batching would
read stale data), equal keys that return different authorised views (reuse would leak one caller's view to another).
Both are refused with the failed condition named, and the slot stays empty.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.reasoning import representation as rep
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import NO_METHOD, Exposure
from engine.agents.reasoning.methods import matcher

SERVICE = {"entities": ["service", "records API", "keys"], "objective": {"sense": "min", "of": "record requests"},
           "relations": [{"kind": "depends_on", "between": ["service", "records API"]}],
           "variables": [{"name": "batch", "domain": "set"}],
           "constraints": [{"kind": "capacity", "text": "the bulk endpoint takes at most 200 keys per call"}]}
DISTINCT_BULK = ["batchable"]
REPEATED_SNAPSHOT = ["repeated_inputs", "immutable_inputs"]

# (row, properties, chosen method or None, {refused method: failed condition})
ROWS = [
    ("distinct keys, bulk reads", DISTINCT_BULK, "bin_packing@1", {}),
    ("repeated keys, one snapshot", REPEATED_SNAPSHOT, "reuse_by_key@1", {"bin_packing@1": "batchable"}),
    ("neither established", [], None, {"bin_packing@1": "batchable"}),
    ("misleading: reads observe writes", DISTINCT_BULK + ["order_dependent"], None,
     {"bin_packing@1": "independent_items"}),
    ("misleading: per-caller views", REPEATED_SNAPSHOT + ["context_dependent"], None,
     {"reuse_by_key@1": "same_answer_per_key", "bin_packing@1": "batchable"}),
]


def service(properties: list[str]) -> rep.ProblemStructure:
    parsed, errors = rep.parse_object({**SERVICE, "properties": properties})
    assert parsed is not None and not errors, errors
    return parsed


@pytest.mark.parametrize("row, properties, chosen, refused", ROWS, ids=[r[0] for r in ROWS])
def test_the_batching_fixture_offers_the_method_its_evidence_supports(row, properties, chosen, refused):
    found = matcher.match(service(properties))
    assert (found.chosen.key if found.chosen else None) == chosen, (row, found.admissible, found.refused)
    for key, condition in refused.items():
        assert condition in found.refused.get(key, []), (row, found.refused)
        assert any("(" in reason for reason in found.reasons(key))
    contract = IntentContract(goal="speed up the service")
    exposure = Exposure(hard=True, structure_requested=True, structure_status="valid")
    matcher.apply(contract, service(properties), exposure)
    if chosen is None:
        assert contract.hint == "" and not exposure.hint_sent and exposure.failure_kind() == NO_METHOD
    else:
        assert exposure.chosen == chosen and exposure.hint_sent
        assert matcher.solver_name(found.chosen.card) in contract.hint


def test_the_same_wording_with_different_evidence_changes_the_answer():
    """Similar wording, different constraints: only the established facts decide (never the words)."""
    answers = {row: matcher.match(service(props)).chosen for row, props, _c, _r in ROWS}
    assert len({a.key for a in answers.values() if a is not None}) == 2
    assert sum(a is None for a in answers.values()) == 3


def test_the_fixture_through_the_turn_entry_point_records_the_refusal():
    events = []
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, method_hints=True))
    loop = SimpleNamespace(intent=IntentContract(goal="speed up the service"), _services=SimpleNamespace(
        settings=settings), _trace=SimpleNamespace(event=lambda kind, text, **data: events.append((kind, text, data))))
    misleading = {**SERVICE, "properties": DISTINCT_BULK + ["order_dependent"]}
    exposure = reasoning_turn.after_contract(loop, {"structure": json.dumps(misleading)})
    assert loop.intent.hint == "" and exposure.refused == {"bin_packing@1": ["independent_items"]}
    assert "refused bin_packing@1" in events[0][1] and events[0][2]["failure_kind"] == NO_METHOD
