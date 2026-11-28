"""ON / OFF switch of the chat bar (engine/llm/residency/ollama_power.py, routes_ollama_power.py) with a fake Ollama client."""

import asyncio
from types import SimpleNamespace

from engine.llm.residency import ollama_power
from engine.llm.residency.ollama_power import OllamaPower


class FakeOllama:
    def __init__(self):
        self.up = True
        self.loaded = [{"name": "qwen3.5:4b"}, {"name": "bge-m3:latest"}]
        self.unloaded = []

    async def is_available(self):
        return self.up

    async def loaded_models(self, max_age=0):
        return list(self.loaded)

    async def unload_model(self, name):
        self.unloaded.append(name)
        self.loaded = [m for m in self.loaded if m["name"] != name]


def _services():
    return SimpleNamespace(ollama=FakeOllama(), residency=None, settings=SimpleNamespace())


def test_status_on_when_a_model_is_loaded(monkeypatch):
    monkeypatch.setattr(ollama_power, "management", lambda: "snap")
    state = asyncio.run(OllamaPower(_services()).status())
    assert state["running"] and state["on"] and state["loaded"] == ["qwen3.5:4b", "bge-m3:latest"]


def test_off_unloads_every_model_and_explains_a_protected_service(monkeypatch):
    monkeypatch.setattr(ollama_power, "management", lambda: "snap")
    calls = []
    monkeypatch.setattr(ollama_power, "_run", lambda args, timeout=20.0: (calls.append(args) or (False, "a password is required")))
    services = _services()
    answer = asyncio.run(OllamaPower(services).off())
    assert services.ollama.unloaded == ["qwen3.5:4b", "bge-m3:latest"] and answer["unloaded"] == services.ollama.unloaded
    assert answer["on"] is False and answer["server_stopped"] is False
    assert ["sudo", "-n", "snap", "stop", "ollama"] in calls and "NOPASSWD" in answer["note"]


def test_on_loads_the_chosen_model(monkeypatch):
    monkeypatch.setattr(ollama_power, "management", lambda: "snap")
    loaded = []

    async def fake_load(services, name, evict=False):
        loaded.append((name, evict))
        services.ollama.loaded = [{"name": name}]
        return True

    import engine.app.warm_up as warm_up                 # importing it gives the switch its loader
    monkeypatch.setattr(warm_up, "load_model", fake_load)
    assert ollama_power.WARM_UP is not None
    services = _services()
    services.ollama.loaded = []
    answer = asyncio.run(OllamaPower(services).on("gemma3:4b"))
    assert loaded == [("gemma3:4b", True)] and answer["loaded_model"] == "gemma3:4b" and answer["on"]


def test_route_is_owner_only():
    from engine.api.routes.system import ollama_power as routes_ollama_power
    from engine.api.dependencies import require_owner
    assert any(getattr(dep, "dependency", None) is require_owner for dep in routes_ollama_power.router.dependencies)


def test_off_waits_until_ollama_has_freed_the_memory(monkeypatch):
    """Ollama answers the unload at once and frees a large model tens of seconds later: OFF waits, then shows OFF."""
    monkeypatch.setattr(ollama_power, "management", lambda: "snap")
    monkeypatch.setattr(ollama_power, "_run", lambda args, timeout=20.0: (False, "a password is required"))
    services = _services()
    fake = services.ollama
    pending = {"polls": 0}
    real_unload = fake.unload_model

    async def slow_unload(name):                       # still listed for the next three reads
        pending["polls"] = 3
        pending["name"] = name
        await real_unload(name)

    async def loaded_models(max_age=0):
        if pending["polls"]:
            pending["polls"] -= 1
            return list(fake.loaded) + [{"name": pending["name"]}]
        return list(fake.loaded)

    async def no_sleep(_seconds):
        return None

    fake.unload_model, fake.loaded_models = slow_unload, loaded_models
    fake.loaded = [{"name": "qwen3-coder:30b"}]
    monkeypatch.setattr(ollama_power.asyncio, "sleep", no_sleep)
    answer = asyncio.run(OllamaPower(services).off())
    assert answer["unloaded"] == ["qwen3-coder:30b"] and answer["loaded"] == [] and answer["on"] is False
