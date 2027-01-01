"""The travel tools' input schemas and action catalogues under strict argument validation (tool_schemas.py)."""

from __future__ import annotations

import pytest

from engine.domains.everyday.travel.tools import (
    TravelDocumentsTool, TravelPricesTool, TravelReadTool, TravelTransitTool, TravelTripTool, TravelWatchTool)
from engine.tools.framework.arguments import tool_argument_check


def _violations(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (TravelReadTool(), {"path": "ticket.pkpass"}),
    (TravelTripTool(), {"action": "list"}),
    (TravelTripTool(), {"action": "create", "name": "Rome", "start": "2026-05-01", "end": "2026-05-04",
                        "travellers": "Anna"}),
    (TravelTripTool(), {"action": "add", "name": "Rome", "segments": [
        {"kind": "plane", "title": "Flight AZ610", "start": "2026-05-01T09:30", "seat": 12}]}),
    (TravelTripTool(), {"action": "export", "name": "Rome", "format": "PKPASS", "segment": "1"}),
    (TravelTransitTool(), {"action": "journey", "origin": "Centrale", "destination": "Duomo", "count": "2"}),
    (TravelTransitTool(), {"action": "departures", "stop": "Centrale"}),
    (TravelDocumentsTool(), {"action": "passport", "expiry": "2027-01-10", "entry": "2026-06-01"}),
    (TravelDocumentsTool(), {"action": "packing", "days": 5, "activities": ["beach", "snorkelling"]}),
    (TravelDocumentsTool(), {"action": "sources"}),
    (TravelPricesTool(), {"action": "compare", "offers": [{"name": "A", "url": "https://shop.example/a",
                                                           "price": 12.5, "currency": "EUR"}]}),
    (TravelWatchTool(), {"action": "record", "id": "3", "price": 99}),
    (TravelWatchTool(), {"action": "add", "url": "https://shop.example/a", "target": "80"}),
])
def test_calls_models_make_still_validate(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [
    (TravelTripTool(), {"action": "show"}, "name"),
    (TravelDocumentsTool(), {"action": "passport", "expiry": "2027-01-10"}, "entry"),
    (TravelDocumentsTool(), {"action": "passport", "expiry": "2027-01-10", "entry": "2026-06-01",
                             "rule": "ninety_days"}, "rule"),
    (TravelDocumentsTool(), {"action": "packing"}, "days"),
    (TravelPricesTool(), {"action": "compare"}, "offers"),
    (TravelWatchTool(), {"action": "record", "id": 3}, "price"),
    (TravelWatchTool(), {"action": "add", "label": "TV"}, "url"),
])
def test_calls_the_tool_would_refuse_are_refused_before_it_runs(tool, arguments, field):
    violations = _violations(tool, arguments)
    assert violations and any(field in item for item in violations)


def test_values_the_code_ignores_or_clamps_are_not_refused():
    # rain_days <= 0 adds no rain items; count is clamped by the tool (1-30, journeys 1-10)
    assert _violations(TravelDocumentsTool(), {"action": "packing", "days": 3, "rain_days": -1}) == []
    assert _violations(TravelTransitTool(), {"action": "journey", "origin": "A", "destination": "B", "count": 99}) == []


@pytest.mark.parametrize("arguments", [
    {"action": "passport", "expiry": "2027-01-10", "entry": "2026-06-01", "rule": "custom", "months": -3,
     "anchor": "entry"},                                   # a negative validity rule gives a wrong answer
    {"action": "packing", "days": 0},                      # the tool raises: days must be at least 1
])
def test_values_the_code_rejects_or_misreads_stay_refused(arguments):
    assert _violations(TravelDocumentsTool(), arguments)
