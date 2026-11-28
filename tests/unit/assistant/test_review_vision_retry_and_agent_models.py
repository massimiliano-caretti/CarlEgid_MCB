"""
- A failed image description is not saved: the attachment is described again after DESCRIPTION_RETRY_S (not at
  every step in between); a placeholder saved by older versions is described again.
- A non-Ollama model chosen for a domain agent (agent.specialists.<name>.model) is ignored and logged once.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from engine.assistant import vision_service as vs
from engine.llm.catalogue.model_registry import ModelInfo


class FakeStore:
    def __init__(self, description: str | None = None):
        self.rows = {"f1": {"id": "f1", "description": description}}
        self.saved: list[str] = []

    def get(self, file_id):
        return self.rows.get(file_id)

    def set_description(self, file_id, description):
        self.rows[file_id]["description"] = description
        self.saved.append(description)


class FlakyClient:
    def __init__(self, failures: int):
        self.failures = failures
        self.calls = 0

    async def chat(self, model, messages, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("vision model not loaded")
        return {"content": "A cat on a sofa."}


class Registry:
    async def first_with(self, capability, preferred=None):
        return SimpleNamespace(name="m-vision")


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    return {"id": "f1", "path": str(path)}


def make(store, failures):
    client = FlakyClient(failures)
    return vs.VisionService(client, Registry(), store, preferred_model="m-vision"), client


def test_failure_is_retried_after_the_delay_not_before(image, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(vs.time, "monotonic", lambda: now[0])
    store = FakeStore()
    service, client = make(store, failures=1)
    assert asyncio.run(service.describe_attachment(image)) == vs.DESCRIPTION_UNAVAILABLE
    assert store.saved == []                                        # the failure is never saved
    now[0] += vs.DESCRIPTION_RETRY_S - 1
    assert asyncio.run(service.describe_attachment(image)) == vs.DESCRIPTION_UNAVAILABLE
    assert client.calls == 1                                        # not retried at every step
    now[0] += 2
    assert asyncio.run(service.describe_attachment(image)) == "A cat on a sofa."
    assert client.calls == 2 and store.saved == ["A cat on a sofa."]
    assert asyncio.run(service.describe_attachment(image)) == "A cat on a sofa."
    assert client.calls == 2                                        # saved: reused


def test_placeholder_of_older_versions_is_described_again(image):
    store = FakeStore(vs.DESCRIPTION_UNAVAILABLE)
    service, client = make(store, failures=0)
    assert asyncio.run(service.describe_attachment(image)) == "A cat on a sofa."
    assert client.calls == 1


def test_retry_delay_is_ten_minutes():
    assert vs.DESCRIPTION_RETRY_S == 600


# --------------------------------------------------------------------------- domain agent models

def context_with(models: dict, configured: str | None):
    async def get(name):
        return models.get(name)

    specialists = {"skywatch": {"model": configured}} if configured else {}
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(specialists=specialists)),
                               models=SimpleNamespace(get=get))
    return SimpleNamespace(services=services, model_name="chat-model")


def test_non_ollama_model_is_ignored_and_logged_once(caplog):
    from engine.domains.framework import registry

    registry._IGNORED_MODELS_LOGGED.clear()
    models = {"remote-gguf": ModelInfo(name="remote-gguf", source="importable", capabilities=["tools"]),
              "pref:7b": ModelInfo(name="pref:7b", capabilities=["tools"]),
              "chat-model": ModelInfo(name="chat-model", capabilities=["tools"])}
    agent = SimpleNamespace(name="skywatch", models=("pref:7b",))
    context = context_with(models, "remote-gguf")
    with caplog.at_level(logging.WARNING, logger=registry.logger.name):
        assert asyncio.run(registry.choose_model(agent, context)).name == "pref:7b"
        assert asyncio.run(registry.choose_model(agent, context)).name == "pref:7b"
    warnings = [r for r in caplog.records if "ignored for the skywatch agent" in r.getMessage()]
    assert len(warnings) == 1 and "remote-gguf" in warnings[0].getMessage()


def test_ollama_model_set_by_the_owner_still_wins():
    from engine.domains.framework import registry

    models = {"mine:14b": ModelInfo(name="mine:14b", capabilities=["tools"]),
              "pref:7b": ModelInfo(name="pref:7b", capabilities=["tools"])}
    agent = SimpleNamespace(name="skywatch", models=("pref:7b",))
    assert asyncio.run(registry.choose_model(agent, context_with(models, "mine:14b"))).name == "mine:14b"
