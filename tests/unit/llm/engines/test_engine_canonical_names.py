"""
The one alias map of an engine's identity (engine/llm/engines/__init__.py canonical / meter_name): the live metrics'
names ("llama-server", "ollama", "") and the selector's ("llamacpp", "ollama") are one engine each, and every user of
the call meter's names (turn_route, engine_health, load_profile, the RT-10 rig) reads them through it.
"""

from __future__ import annotations

import pytest

from engine.llm.backends.call_metering import ENGINE_NAMES
from engine.llm.engines import ENGINES, LLAMACPP, OLLAMA, canonical, meter_name


@pytest.mark.parametrize("spelling, engine", [
    ("llama-server", LLAMACPP), ("llamacpp", LLAMACPP), ("LLAMA-SERVER", LLAMACPP), (" llama.cpp ", LLAMACPP),
    ("", OLLAMA), (None, OLLAMA), ("ollama", OLLAMA), ("vllm", "vllm"), ("strata", "strata"), ("colibrì", "colibri"),
])
def test_every_spelling_of_an_engine_is_one_canonical_name(spelling, engine):
    assert canonical(spelling) == engine


def test_unknown_names_stay_as_they_are():
    assert canonical("unknown") == "unknown" and canonical("my-endpoint") == "my-endpoint"


def test_the_call_meter_names_map_back_to_the_selector_engines():
    for backend, label in ENGINE_NAMES.items():
        if label != "endpoint":                         # an endpoint is named by its own "@<name>"
            assert canonical(label) in ENGINES, (backend, label)
    assert meter_name(LLAMACPP) == ENGINE_NAMES["llamacpp"] and meter_name(OLLAMA) == ENGINE_NAMES[""]
    for engine in ENGINES:
        assert canonical(meter_name(engine)) == engine


def test_turn_route_and_engine_health_read_the_meter_names_canonically():
    from engine.llm.engines import engine_health, turn_route

    assert not hasattr(turn_route, "USED") and not hasattr(engine_health, "USED")    # no second alias map
    records = [{"engine": "llama-server", "status": "ok", "e2e_ms": 2000},
               {"engine": "llamacpp", "status": "ok", "e2e_ms": 4000}]
    assert engine_health.typical_e2e(LLAMACPP, records) == 3.0
