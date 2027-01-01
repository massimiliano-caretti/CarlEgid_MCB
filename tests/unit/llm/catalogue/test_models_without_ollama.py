"""With Ollama off, the models that do not need it stay usable; Ollama's come back when it answers again."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.llm.catalogue import model_registry as R
from engine.llm.catalogue.model_registry import ModelInfo


class Client:
    def __init__(self, on: bool):
        self.on, self.calls = on, 0

    async def list_models(self):
        self.calls += 1
        if not self.on:
            raise httpx.ConnectError("All connection attempts failed", request=httpx.Request("GET", "http://o/api/tags"))
        return [{"name": "qwen3.5:4b", "details": {}}]

    async def show_model(self, name):
        return {"capabilities": ["completion"], "model_info": {}}


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(R.time, "monotonic", lambda: now[0])
    return now


def _registry(tmp_path, on, *sources):
    registry = R.ModelRegistry(Client(on), tmp_path)
    registry.extra_sources.append(lambda: [ModelInfo(name=f"{source}-model", source=source) for source in sources])
    return registry


def _names(registry, check=False):
    return sorted(m.name for m in asyncio.run(registry.list_models(check=check)))


def test_the_other_engines_models_are_listed_and_found(tmp_path, clock):
    registry = _registry(tmp_path, False, "llamacpp", "remote")
    asked = []

    async def endpoints():
        asked.append(1)

    registry.refresh_hooks.append(endpoints)
    assert _names(registry) == ["llamacpp-model", "remote-model"] and asked == [1]   # the endpoints' lists are read
    assert asyncio.run(registry.get("llamacpp-model")).source == "llamacpp"


def test_ollama_is_asked_again_now_and_then_and_its_models_come_back(tmp_path, clock):
    registry = _registry(tmp_path, False, "llamacpp")
    _names(registry)
    calls = registry._client.calls
    assert _names(registry, check=True) == ["llamacpp-model"] and registry._client.calls == calls     # not every time
    registry._client.on = True
    clock[0] += R.OLLAMA_RETRY_S
    assert _names(registry) == ["llamacpp-model", "qwen3.5:4b"]                       # whoever asks, no restart
    calls = registry._client.calls
    clock[0] += R.OLLAMA_RETRY_S
    assert _names(registry) and registry._client.calls == calls                       # back to the daily check


def test_a_name_only_ollama_could_know_says_that_it_does_not_answer(tmp_path, clock):
    registry = _registry(tmp_path, False, "llamacpp")
    with pytest.raises(httpx.ConnectError):
        asyncio.run(registry.get("qwen3.5:4b"))
    registry._client.on = True
    assert asyncio.run(registry.get("qwen3.5:4b")).name == "qwen3.5:4b"               # found as soon as it is back


def test_with_no_other_model_the_error_stays(tmp_path, clock):
    for sources in ((), ("convertible",)):                                            # a folder still to convert is no model
        with pytest.raises(httpx.ConnectError):
            _names(_registry(tmp_path, False, *sources))


def test_ollama_stopped_later_keeps_what_was_known(tmp_path, clock):
    registry = _registry(tmp_path, True, "llamacpp")
    assert _names(registry) == ["llamacpp-model", "qwen3.5:4b"]
    registry._client.on = False
    assert sorted(m.name for m in asyncio.run(registry.refresh())) == ["llamacpp-model", "qwen3.5:4b"]
