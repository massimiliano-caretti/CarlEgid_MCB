"""
The engine selector inside a real chat turn (engine/agents/chat/turn_phases/prepare.py -> engine/llm/engines/
routing.py): with the selector ON, a turn on Auto and a turn with Ollama chosen by hand emit and send exactly what the
recorded golden turn does (tests/fixtures/chat/turn_golden.json, the "normal" scenario): Auto is today's choice.
"""

from __future__ import annotations

import json

from tests.unit.agents.chat.test_turn_characterisation import GOLDEN, MODEL, scenario_normal


def _golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))["normal"]


def test_auto_with_the_selector_on_is_the_golden_turn(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    services.settings.engines.selector = True
    assert json.loads(json.dumps(scenario_normal(services))) == _golden()
    assert services.engines is not None and services.engines.preferences.get(None, MODEL) == "auto"


def test_ollama_chosen_by_hand_is_the_golden_turn(services, tmp_path, monkeypatch):
    from engine.llm.engines.registry import selector_of

    monkeypatch.chdir(tmp_path)
    services.settings.engines.selector = True
    selector_of(services).preferences.set(None, MODEL, "ollama")
    assert json.loads(json.dumps(scenario_normal(services))) == _golden()
