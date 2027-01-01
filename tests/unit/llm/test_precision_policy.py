"""
The quantization policy applied by the runtime (engine/llm/residency/precision.py, audit 2026-10-14 item 11):

  - precision_state: the installed higher-precision variant of the same model that fits the memory (free + what its
    own variants hold), the advice, Ollama's KV cache below the small-model floor;
  - turn_model: suggest (default) never changes the model and checks it once; prefer runs the variant with a note;
    off reads nothing; a model opted into llama.cpp is never renamed; nothing is ever pulled;
  - the llama.cpp KV cache type raised to q8_0 for a small model only, and the backend's start options use it;
  - the chat's routing (_route) goes through turn_model.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.llm.residency import ollama_tuning, precision
from engine.llm.residency.gpu_memory import GpuMemory

GB = 10 ** 9


def _model(name, size_gb, quant, params="4.0B", caps=("completion", "tools")):
    return SimpleNamespace(name=name, size_bytes=int(size_gb * GB), quantization=quant, parameter_size=params,
                           family="qwen3", capabilities=list(caps), source="ollama")


Q4 = _model("qwen3:4b", 2.5, "Q4_K_M")
Q8 = _model("qwen3:4b-q8_0", 4.3, "Q8_0")
OTHER = _model("llama3:8b", 4.7, "Q4_K_M", "8.0B")
BIG = _model("qwen3:32b", 20, "Q4_K_M", "32.8B")


class Residency:
    def __init__(self, loaded=()):
        self._loaded = list(loaded)

    async def loaded(self):
        return self._loaded


def _services(models, free_mb=8000, mode="suggest", loaded=(), llamacpp=()):
    by_name = {m.name: m for m in models}

    async def get(name):
        return by_name.get(name)

    async def list_models():
        return list(models)

    async def gpu(fresh=False):
        return GpuMemory(12000, 12000 - free_mb, free_mb, True)

    settings = SimpleNamespace(ollama=SimpleNamespace(precision_variant=mode), agent=SimpleNamespace(),
                               llamacpp=SimpleNamespace(models=list(llamacpp)))
    return SimpleNamespace(settings=settings, models=SimpleNamespace(get=get, list_models=list_models),
                           residency=Residency(loaded), memory_planner=SimpleNamespace(gpu=gpu))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    precision._CHECKED.clear()
    precision._RAISED.clear()
    monkeypatch.setattr(ollama_tuning, "known_cache_type", lambda: None)


def test_state_finds_the_installed_variant_that_fits():
    state = asyncio.run(precision.precision_state(_services([Q4, Q8, OTHER]), "qwen3:4b"))
    assert state["variant"] == "qwen3:4b-q8_0" and "installed variant qwen3:4b-q8_0" in state["advice"]
    assert state["size_class"] == "small" and state["quantization"] == "q4_k_m"
    # Not enough memory: no variant, the generic advice only when a Q6/Q8 would fit (it does not here)
    state = asyncio.run(precision.precision_state(_services([Q4, Q8], free_mb=3000), "qwen3:4b"))
    assert state["variant"] == "" and state["advice"] == ""
    # The memory its own loaded variant holds counts: 3000 MB free + the loaded Q4 (2.5 GB in VRAM)
    loaded = [SimpleNamespace(name="qwen3:4b", size=int(2.6 * GB), size_vram=int(2.6 * GB))]
    state = asyncio.run(precision.precision_state(_services([Q4, Q8], free_mb=3000, loaded=loaded), "qwen3:4b"))
    assert state["variant"] == "qwen3:4b-q8_0"
    # Already at Q8 / a large model: nothing to say
    assert asyncio.run(precision.precision_state(_services([Q4, Q8]), "qwen3:4b-q8_0"))["variant"] == ""
    big = asyncio.run(precision.precision_state(_services([BIG]), "qwen3:32b"))
    assert big["advice"] == "" and big["kv_floor"] == ""
    assert asyncio.run(precision.precision_state(_services([Q4]), "absent:1b")) == {}


def test_variant_without_the_same_capabilities_is_not_offered():
    no_tools = _model("qwen3:4b-q8_0", 4.3, "Q8_0", caps=("completion",))
    assert asyncio.run(precision.precision_state(_services([Q4, no_tools]), "qwen3:4b"))["variant"] == ""


def test_generic_advice_names_a_pull_but_never_pulls():
    state = asyncio.run(precision.precision_state(_services([Q4]), "qwen3:4b"))
    assert state["variant"] == "" and "ollama pull qwen3:4b-q8_0" in state["advice"]


def test_kv_cache_below_the_floor(monkeypatch):
    monkeypatch.setattr(ollama_tuning, "known_cache_type", lambda: "q4_0")
    state = asyncio.run(precision.precision_state(_services([Q4]), "qwen3:4b"))
    assert state["kv_below_floor"] and state["kv_floor"] == "q8_0" and state["ollama_kv_cache"] == "q4_0"
    monkeypatch.setattr(ollama_tuning, "known_cache_type", lambda: "q8_0")
    assert not asyncio.run(precision.precision_state(_services([Q4]), "qwen3:4b"))["kv_below_floor"]


def test_turn_model_modes(caplog):
    caplog.set_level("INFO", logger="engine.llm.residency.precision")
    services = _services([Q4, Q8])
    assert asyncio.run(precision.turn_model(services, "qwen3:4b")) == ("qwen3:4b", "")          # suggest
    assert "qwen3:4b-q8_0" in caplog.text
    caplog.clear()
    assert asyncio.run(precision.turn_model(services, "qwen3:4b")) == ("qwen3:4b", "")
    assert caplog.text == ""                                                                    # once per model
    model, note = asyncio.run(precision.turn_model(_services([Q4, Q8], mode="prefer"), "qwen3:4b"))
    assert model == "qwen3:4b-q8_0" and "qwen3:4b-q8_0" in note
    assert asyncio.run(precision.turn_model(_services([Q4, Q8], mode="prefer", llamacpp=["qwen3:4b"]),
                                            "qwen3:4b")) == ("qwen3:4b", "")
    calls = []
    off = _services([Q4, Q8], mode="off")
    off.models.get = lambda name: calls.append(name)
    assert asyncio.run(precision.turn_model(off, "qwen3:4b")) == ("qwen3:4b", "") and calls == []
    assert precision.precision_mode(SimpleNamespace(ollama=SimpleNamespace(precision_variant="bogus"))) == "suggest"
    assert precision.precision_mode(SimpleNamespace()) == "suggest"


def test_llamacpp_cache_type_floor():
    assert precision.llamacpp_cache_type("q4_0", "qwen3:4b") == "q8_0"
    assert precision.llamacpp_cache_type("q4_0", "qwen3:32b") == "q4_0"
    assert precision.llamacpp_cache_type("q8_0", "qwen3:4b") == "q8_0"
    assert precision.llamacpp_cache_type("f16", "qwen3:4b") == "f16"
    assert precision.llamacpp_cache_type("q4_0", "") == "q4_0"
    # agent.assist_off switches the floor off
    assert precision.llamacpp_cache_type("q4_0", "qwen3:4b", SimpleNamespace(assist_off="kv_cache_floor")) == "q4_0"


def test_llamacpp_backend_uses_the_floor(tmp_path):
    from engine.llm.backends.llamacpp.backend import LlamaCppBackend

    backend = LlamaCppBackend(SimpleNamespace(cache_type="q4_0", models=[]), ollama=None, data_dir=tmp_path)
    assert backend._cache_type("qwen3:4b") == "q8_0" and backend._cache_type("qwen3:32b") == "q4_0"
    assert backend._cache_type() == "q4_0"


def test_chat_routing_applies_the_policy(monkeypatch):
    from engine.agents.chat import preparation

    seen = []

    async def turn_model(services, model):
        seen.append(model)
        return "qwen3:4b-q8_0", "runs as its variant"

    async def route_choice(self, request, conversation_id, user_text, project_open=None):
        return "qwen3:4b", None, {"model": "qwen3:4b", "reason": "chosen"}

    monkeypatch.setattr(precision, "turn_model", turn_model)
    owner = SimpleNamespace(_services=None, _route_choice=lambda *a: route_choice(None, *a))
    model, note, part = asyncio.run(preparation.TurnPreparationMixin._route(owner, None, "c", "hi"))
    assert (model, note, part["model"], part["precision_variant"]) == ("qwen3:4b-q8_0", "runs as its variant",
                                                                       "qwen3:4b", "qwen3:4b-q8_0")
    assert seen == ["qwen3:4b"]
