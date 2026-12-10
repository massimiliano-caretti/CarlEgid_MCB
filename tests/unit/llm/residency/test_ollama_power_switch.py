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


class FakeLlamaServer:
    """What the switch uses of CarlEgid's llama-server backend (engine/llm/backends/llamacpp/backend.py)."""

    def __init__(self, served=None, handled=("inkling-2-mini-base",), busy=False, fail=None):
        self.serving, self.handled, self.busy, self.fail = served, set(handled), busy, fail
        self.started = []

    def served_model(self):
        return {"name": self.serving, "model": self.serving} if self.serving else None

    def handles(self, model, messages=None):
        return model in self.handled

    async def load_for_switch(self, model):
        if self.fail:
            raise RuntimeError(self.fail)
        self.started.append(model)
        self.serving = "inkling-2-mini"
        return True

    async def stop_for_switch(self):
        if self.busy or not self.serving:
            return None
        stopped, self.serving = self.serving, None
        return stopped


def test_a_model_on_carlegids_llama_server_is_seen_stopped_and_started(monkeypatch):
    """The owner, 2026-12-10: the switch knew only Ollama, so Inkling on llama-server read "off" while it filled the GPU."""
    monkeypatch.setattr(ollama_power, "management", lambda: "user")
    monkeypatch.setattr(ollama_power, "_run", lambda args, timeout=20.0: (True, ""))
    import engine.app.warm_up  # noqa: F401                    the switch's loader (WARM_UP)
    services = _services()
    services.ollama.loaded = []
    services.ollama.dispatch = FakeLlamaServer(served="inkling-2-mini")
    power = OllamaPower(services)
    state = asyncio.run(power.status())
    assert state["on"] and state["loaded"] == ["inkling-2-mini"]          # Ollama empty, the GPU taken by llama-server

    monkeypatch.setattr(power, "_stop_server", lambda: (True, ""))
    answer = asyncio.run(power.off())
    assert answer["unloaded"] == ["inkling-2-mini"] and answer["on"] is False and services.ollama.dispatch.serving is None

    services.ollama.up = False                                            # Ollama stopped: not needed for this model
    answer = asyncio.run(power.on("inkling-2-mini-base"))
    assert services.ollama.dispatch.started == ["inkling-2-mini-base"] and answer["loaded_model"] == "inkling-2-mini-base"
    assert answer["on"] and answer["loaded"] == ["inkling-2-mini"]


def test_off_never_stops_llama_server_under_a_request_and_on_reports_a_failed_start(monkeypatch):
    monkeypatch.setattr(ollama_power, "management", lambda: "user")
    import engine.app.warm_up  # noqa: F401
    services = _services()
    services.ollama.dispatch = FakeLlamaServer(served="inkling-2-mini", busy=True)
    power = OllamaPower(services)
    monkeypatch.setattr(power, "_stop_server", lambda: (True, ""))
    answer = asyncio.run(power.off())
    assert "inkling-2-mini" not in answer["unloaded"] and services.ollama.dispatch.serving == "inkling-2-mini"

    services.ollama.dispatch = FakeLlamaServer(fail="out of memory")
    answer = asyncio.run(power.on("inkling-2-mini-base"))
    assert answer["loaded_model"] == "" and "out of memory" in answer["note"]
