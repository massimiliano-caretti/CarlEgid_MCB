"""
A chat turn's engine (engine/llm/engines/routing.py), with fake services: "auto" is exactly today's choice (nothing
read, nothing bound) until a calibration is installed, and then only an engine that can serve these weights; a manual
choice is honoured (Ollama / llama.cpp bound for the turn, colibrì started and the turn's model swapped to its name of
the same weights); a choice that cannot be honoured is today's path with a status event. The real llama.cpp backend
and Ollama client follow the turn's binding and only it.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.core.settings.models import ColibriSettings, EnginesSettings, LlamaCppSettings, VllmSettings
from engine.llm.engines import identity, routing, turn_route
from engine.llm.engines.lifecycle import Outcome
from engine.llm.engines.registry import selector_of

BLOB = "sha256-" + "cd" * 32


class Models:
    def __init__(self, infos):
        self.infos, self.gets, self.synced = {i.name: i for i in infos}, [], 0

    async def get(self, name):
        self.gets.append(name)
        return self.infos.get(name)

    async def list_models(self):
        return list(self.infos.values())

    def sync_extra(self):
        self.synced += 1


class Llama:
    def __init__(self, enabled=(), local=None):
        self.enabled, self.local, self.routed, self._server = set(enabled), dict(local or {}), False, None

    def local_model(self, name):
        return self.local.get(name)

    @property
    def local_names(self):
        return list(self.local)

    def handles(self, model, messages=None):
        return model in self.enabled or model in self.local

    def binary(self):
        return "/usr/bin/llama-server"

    def route_turns(self):
        self.routed = True


def info(name, source="ollama", size=0):
    return SimpleNamespace(name=name, source=source, size_bytes=size)


@pytest.fixture()
def world(tmp_path):
    blob = tmp_path / "blobs" / BLOB
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF-inkling" + b"\0" * 4000)
    source = tmp_path / "models" / "Inkling-Q4.gguf"
    source.parent.mkdir()
    source.write_bytes(blob.read_bytes())                      # the same weights, another file
    folder = tmp_path / "colibri" / "Inkling-Q4.colibri"
    folder.mkdir(parents=True)
    (folder / "gguf.json").write_text(json.dumps({"format": identity.COLIBRI_FORMAT, "gguf": str(source),
                                                  "parts": 1, "size": source.stat().st_size}))
    settings = SimpleNamespace(
        paths=SimpleNamespace(data_dir=tmp_path / "data"), engines=EnginesSettings(selector=True),
        remote_models=SimpleNamespace(colibri=ColibriSettings(enabled=True, url="http://127.0.0.1:8788/v1",
                                                              model_path=str(folder)),
                                      vllm=VllmSettings(enabled=True)))

    class Ollama:
        async def show_model(self, model):
            return {"modelfile": f"FROM {blob}"} if model == "inkling:q4" else {"modelfile": "FROM /none"}

    class Remote:
        endpoints = {"colibri": object(), "vllm": object()}
        probed: list = []

        async def probe(self, name):
            self.probed.append(name)
            return {"ok": True}

    models = Models([info("inkling:q4", size=blob.stat().st_size), info("qwen3.5:9b"),
                     info("Inkling-Q4@colibri", "remote"), info("gpt@work", "remote")])
    services = SimpleNamespace(settings=settings, models=models, ollama=Ollama(), llamacpp=Llama(enabled={"qwen3.5:9b"}),
                               remote_models=Remote())
    selector = selector_of(services)
    starts: list = []

    async def ensure(engine, model_id=""):
        starts.append((engine, model_id))
        return Outcome(True, engine, started=True, model_id=model_id)

    async def healthy(url):
        return False

    selector.lifecycle.ensure = ensure
    selector.lifecycle.probe.healthy = healthy
    selector.lifecycle.plan = lambda engine, model_id="": (["coli"], None, {})
    return SimpleNamespace(services=services, selector=selector, starts=starts, blob=blob, source=source)


def turn(world, model, user_id=None, restricted=False):
    events = []

    async def emit(event):
        events.append(event.data["text"])

    request = SimpleNamespace(user_id=user_id, restricted=restricted)

    async def run():
        chosen = await routing.apply(world.services, world.services.models.infos[model], request, emit)
        await asyncio.sleep(0)
        return chosen, turn_route.snapshot()

    chosen, bound = asyncio.run(run())
    return chosen, bound, events


# ------------------------------------------------------------------ auto == today
def test_without_calibration_auto_is_todays_choice():
    context = routing.ChoiceContext(model="m", kind="ollama", today="llamacpp", options=("ollama", "llamacpp"))
    assert routing.choose_engine("m", context) == routing.EngineChoice("llamacpp", False, "today's choice")


def test_a_calibration_is_honoured_only_for_an_engine_that_can_serve():
    context = routing.ChoiceContext(model="m", kind="ollama", today="ollama", options=("ollama", "colibri"))
    try:
        routing.set_calibration(lambda ctx: "colibri")
        assert routing.choose_engine("m", context).engine == "colibri" and routing.calibrated()
        routing.set_calibration(lambda ctx: "vllm")             # cannot serve these weights: today's
        assert routing.choose_engine("m", context).engine == "ollama"

        def broken(ctx):
            raise ZeroDivisionError

        routing.set_calibration(broken)
        assert routing.choose_engine("m", context) == routing.EngineChoice("ollama", False, "today's choice")
    finally:
        routing.set_calibration(None)
    assert not routing.calibrated()


def test_auto_reads_nothing_and_binds_nothing(world):
    chosen, bound, events = turn(world, "qwen3.5:9b")
    assert chosen.name == "qwen3.5:9b" and bound == {} and events == [] and world.services.models.gets == []
    assert world.starts == [] and not world.services.llamacpp.routed


def test_with_the_selector_off_nothing_happens(world):
    world.services.settings.engines.selector = False
    world.selector.preferences.set(None, "qwen3.5:9b", "ollama")
    chosen, bound, events = turn(world, "qwen3.5:9b")
    assert chosen.name == "qwen3.5:9b" and bound == {} and events == []


# ------------------------------------------------------------------ manual choices
def test_manual_ollama_and_llamacpp_are_bound_for_the_turn(world):
    world.selector.preferences.set(None, "qwen3.5:9b", "ollama")
    chosen, bound, events = turn(world, "qwen3.5:9b")
    assert chosen.name == "qwen3.5:9b" and bound == {"qwen3.5:9b": "ollama"} and events == []
    world.selector.preferences.set(None, "inkling:q4", "llamacpp")
    chosen, bound, events = turn(world, "inkling:q4")
    assert bound == {"inkling:q4": "llamacpp"} and world.services.llamacpp.routed and events == []


def test_manual_colibri_starts_it_and_swaps_to_the_same_weights(world):
    world.selector.preferences.set(None, "inkling:q4", "colibri")
    chosen, bound, events = turn(world, "inkling:q4")
    assert chosen.name == "Inkling-Q4@colibri" and world.starts == [("colibri", "Inkling-Q4")]
    assert world.services.remote_models.probed == ["colibri"] and world.services.models.synced == 1
    assert bound == {} and events[0].startswith("Starting colibrì") and "Answering with colibrì" in events[-1]


def test_a_failed_start_is_todays_path_with_a_status(world):
    async def ensure(engine, model_id=""):
        return Outcome(False, engine, "colibrì exited at start: CUDA out of memory")

    world.selector.lifecycle.ensure = ensure
    world.selector.preferences.set(None, "inkling:q4", "colibri")
    chosen, bound, events = turn(world, "inkling:q4")
    assert chosen.name == "inkling:q4" and bound == {}
    assert "CUDA out of memory" in events[-1] and "default path" in events[-1]


def test_other_weights_are_never_the_same_model(world):
    world.source.write_bytes(b"GGUF-q8-other" + b"\0" * 9000)    # the import's GGUF is now another quantisation
    world.selector.preferences.set(None, "inkling:q4", "colibri")
    chosen, bound, events = turn(world, "inkling:q4")
    assert chosen.name == "inkling:q4" and world.starts == [] and "cannot serve it" in events[-1]
    option = asyncio.run(world.selector.option("inkling:q4", "vllm"))
    assert not option.available and "Hugging Face" in option.reason


def test_network_users_never_get_colibri_and_each_user_has_his_choice(world):
    world.selector.preferences.set("guest", "inkling:q4", "colibri")       # stored before, now refused at the turn
    chosen, _, events = turn(world, "inkling:q4", user_id="guest", restricted=True)
    assert chosen.name == "inkling:q4" and world.starts == [] and "network" in events[-1]
    chosen, bound, events = turn(world, "inkling:q4", user_id="other")     # another user: auto
    assert chosen.name == "inkling:q4" and bound == {} and events == []


def test_the_options_of_a_model(world):
    rows = {o.engine: o for o in asyncio.run(world.selector.options("inkling:q4", probe=False))}
    assert rows["ollama"].target == "inkling:q4" and rows["llamacpp"].target == "inkling:q4"
    assert rows["colibri"].available and rows["colibri"].target == "Inkling-Q4@colibri" and rows["colibri"].startable
    assert not rows["vllm"].available
    back = {o.engine: o for o in asyncio.run(world.selector.options("Inkling-Q4@colibri", probe=False))}
    assert back["ollama"].target == "inkling:q4"                  # the Ollama model with the same blob bytes
    assert back["llamacpp"].target == "inkling:q4"                # llama-server reads that blob
    assert back["colibri"].target == "Inkling-Q4@colibri"
    assert not any(o.available for o in asyncio.run(world.selector.options("gpt@work", probe=False)))
    assert world.selector.today("qwen3.5:9b", "ollama") == "llamacpp"     # switched on for llama.cpp today


# ------------------------------------------------------------------ the real llama.cpp backend and Ollama client
def test_the_llamacpp_backend_follows_the_turns_binding(tmp_path):
    from engine.llm.backends.llamacpp.backend import LlamaCppBackend
    from engine.llm.backends.ollama_client import OllamaClient

    client = OllamaClient("http://127.0.0.1:9")
    backend = LlamaCppBackend(LlamaCppSettings(models=["opted:7b"]), client, tmp_path)
    client.dispatch = backend
    assert backend.handles("opted:7b") and not backend.handles("plain:7b") and not backend.routed

    told = []

    async def run():
        backend.route_turns()
        assert client.dispatch is backend
        assert backend.handles("opted:7b") and not backend.handles("plain:7b")    # nothing bound: as before

        async def on_fallback(reason):
            told.append(reason)

        turn_route.bind(turn_route.Binding("plain:7b", "llamacpp", on_fallback=on_fallback))
        turn_route.bind(turn_route.Binding("opted:7b", "ollama"))
        assert client._backends_for("plain:7b", []) == [backend] and client._backends_for("opted:7b", []) == []
        backend._fallback("plain:7b", "no GPU detected")
        backend._fallback("plain:7b", "no GPU detected")           # told once per reason
        await asyncio.sleep(0)

    asyncio.run(run())
    assert told == ["no GPU detected"]
    assert backend.handles("opted:7b") and not backend.handles("plain:7b")   # outside the turn: as before


def test_a_backend_never_routed_never_reads_the_binding(tmp_path):
    from engine.llm.backends.llamacpp.backend import LlamaCppBackend

    backend = LlamaCppBackend(LlamaCppSettings(models=["opted:7b"]), SimpleNamespace(dispatch=None), tmp_path)

    async def run():
        turn_route.bind(turn_route.Binding("opted:7b", "ollama"))
        return backend.handles("opted:7b")

    assert asyncio.run(run())                                       # routed is False: llamacpp.models alone
