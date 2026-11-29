"""
Claude's effort names (the owner, 2026-11-28): low / medium / high / xhigh / max are accepted wherever an effort comes
in (engine/agents/strategy/effort_names.py) and become CarlEgid's fast / normal / deep / deep / heavy.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.custom.definition import clean_effort
from engine.agents.strategy.difficulty import resolve_effort
from engine.agents.strategy.effort_names import normalize_effort
from engine.api.compat.common import requested_effort


def test_claudes_names_map_onto_carlegids_levels():
    assert [normalize_effort(name) for name in ("low", "medium", "high", "xhigh", "max")] == \
        ["fast", "normal", "deep", "deep", "heavy"]
    assert normalize_effort(" High ") == "deep" and normalize_effort("deep") == "deep" and normalize_effort(None) == ""
    assert normalize_effort("auto") == "auto" and normalize_effort("nope") == "nope"


def test_every_entry_point_accepts_them():
    assert resolve_effort("max", "hello") == ("heavy", None)
    assert resolve_effort("nope", "hello") == ("normal", None)                  # unknown: normal, as before
    assert clean_effort("high") == "deep" and clean_effort("nope") is None and clean_effort("") == ""
    header = SimpleNamespace(headers={"x-carlegid-effort": "low"})
    assert requested_effort(header) == "fast"
    assert requested_effort(SimpleNamespace(headers={"x-carlegid-effort": "bogus"}), "normal") == "normal"
    assert ChatTurnRequest(conversation_id=None, message="hi", effort="medium").effort == "normal"
    assert ChatTurnRequest(conversation_id=None, message="hi", effort="auto").effort == "auto"
