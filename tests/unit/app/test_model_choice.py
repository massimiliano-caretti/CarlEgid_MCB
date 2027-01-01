"""
The model chosen in the page is loaded at once (engine/app/model_choice.py, POST /api/ollama/power/prepare): with the
start-up's loader, in place of the one CarlEgid holds, the embedding model after it; it waits for what is busy, the
last choice wins, and whatever another engine answers with is left to the turn. Fakes only: no Ollama, no GPU.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.app import model_choice

BIG, SMALL = "chat:9b", "chat:4b"


class Residency:
    def __init__(self):
        self.turn_active, self.resident = False, {SMALL}

    def invalidate(self):
        pass

    async def is_resident(self, name):
        return name in self.resident

    async def loaded(self):
        return []


class Models:
    sources = {BIG: "ollama", SMALL: "ollama", "far@remote": "remote", "own.gguf": "llamacpp"}

    async def get(self, name):
        source = self.sources.get(name)
        return SimpleNamespace(name=name, source=source) if source else None


@pytest.fixture
def world(monkeypatch):
    from engine.app import warm_up
    from engine.llm.backends import embed_guard
    from engine.llm.residency import chat_priority, ollama_clients, quiet

    done: list = []
    gpu = SimpleNamespace(generation_busy=False, background_holders=[], requests_in_progress=0)
    services = SimpleNamespace(
        settings=SimpleNamespace(residency=SimpleNamespace(prepare_on_choice=True),
                                 engines=SimpleNamespace(selector=False),
                                 memory=SimpleNamespace(embedding_model="embed:1")),
        residency=Residency(), models=Models(), llamacpp=None,
        ollama=SimpleNamespace(gpu=gpu, warm=None, _keep_alive="30m", _base_url="http://ollama.test"))

    async def load_model(services, name, evict=False, still_idle=None):
        await asyncio.sleep(services.load_s)
        done.append(("load", name, evict))
        services.residency.resident = {name}
        if services.thrown_out:                                # a request queued behind the load takes its place
            services.thrown_out -= 1
            services.residency.resident = {SMALL}
        return True

    async def load_ahead(client, name):
        done.append(("embedding", name))
        return True

    async def make_room(services, name):
        done.append(("room", name))
        return []

    services.load_s = services.thrown_out = 0
    monkeypatch.setattr(warm_up, "load_model", load_model)
    monkeypatch.setattr(embed_guard, "load_ahead", load_ahead)
    monkeypatch.setattr(chat_priority, "make_room", make_room)
    monkeypatch.setattr(ollama_clients, "foreign_requests", lambda url: [])
    monkeypatch.setattr(quiet, "active", lambda: False)
    monkeypatch.setattr(model_choice, "POLL_S", 0.01)
    monkeypatch.setattr(model_choice, "SETTLE_S", 0.01)
    monkeypatch.setattr(model_choice, "_current", None)
    return SimpleNamespace(services=services, done=done, gpu=gpu)


@pytest.mark.asyncio
async def test_the_chosen_model_replaces_the_held_one_then_the_embedding_model_comes(world):
    answer = await model_choice.prepare(world.services, BIG)
    assert answer == {"state": "ready", "model": BIG, "reason": ""}
    await asyncio.sleep(0.01)                                  # the embedding model follows by itself
    assert world.done == [("room", BIG), ("load", BIG, True), ("embedding", "embed:1")]


@pytest.mark.asyncio
async def test_ready_does_not_wait_for_the_embedding_model_nor_fall_with_it(world, monkeypatch):
    from engine.llm.backends import embed_guard

    release = asyncio.Event()

    async def slow_then_broken(client, name):
        await release.wait()
        raise RuntimeError("no answer")

    monkeypatch.setattr(embed_guard, "load_ahead", slow_then_broken)
    assert (await asyncio.wait_for(model_choice.prepare(world.services, BIG), 5))["state"] == "ready"
    release.set()
    await asyncio.sleep(0.01)
    assert not model_choice._beside


@pytest.mark.asyncio
@pytest.mark.parametrize(("times", "state", "loads"), [(1, "ready", 2), (2, "skipped", 2)])
async def test_a_model_thrown_out_right_after_its_load_is_loaded_once_more_and_never_said_ready(world, times, state, loads):
    world.services.thrown_out = times
    answer = await model_choice.prepare(world.services, BIG)
    assert answer["state"] == state
    assert len([step for step in world.done if step[0] == "load"]) == loads
    assert ("another program" in answer["reason"]) is (state == "skipped")


@pytest.mark.asyncio
async def test_a_model_already_in_memory_is_not_loaded_again_nor_waited_for(world, monkeypatch):
    monkeypatch.setattr(model_choice, "SETTLE_S", 60)
    assert (await asyncio.wait_for(model_choice.prepare(world.services, SMALL), 5))["state"] == "ready"
    assert not [step for step in world.done if step[0] == "load"]


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["turn", "generation", "request", "job"])
async def test_it_waits_for_what_is_busy_then_loads(world, what):
    def busy(on):
        if what == "turn":
            world.services.residency.turn_active = on
        elif what == "generation":
            world.gpu.generation_busy = on
        elif what == "request":
            world.gpu.requests_in_progress = int(on)
        else:
            world.gpu.background_holders = ["training"] if on else []

    busy(True)
    task = asyncio.create_task(model_choice.prepare(world.services, BIG))
    await asyncio.sleep(0.05)
    assert world.done == []                                    # nothing is thrown out under a running answer
    busy(False)
    assert (await task)["state"] == "ready"


@pytest.mark.asyncio
async def test_busy_for_too_long_is_left_to_the_message(world, monkeypatch):
    monkeypatch.setattr(model_choice, "WAIT_S", 0.03)
    world.services.residency.turn_active = True
    answer = await model_choice.prepare(world.services, BIG)
    assert answer["state"] == "skipped" and "turn" in answer["reason"] and world.done == []


@pytest.mark.asyncio
async def test_the_last_choice_wins(world):
    world.services.load_s = 0.05
    first = asyncio.create_task(model_choice.prepare(world.services, BIG))
    await asyncio.sleep(0.01)
    world.services.residency.resident = set()
    second = await model_choice.prepare(world.services, SMALL)
    assert (await first)["state"] == "replaced" and second["state"] == "ready"
    assert [step[1] for step in world.done if step[0] == "load"] == [SMALL]


@pytest.mark.asyncio
async def test_the_same_choice_twice_is_one_load_and_a_closed_page_does_not_stop_it(world):
    world.services.load_s = 0.05
    closed = asyncio.create_task(model_choice.prepare(world.services, BIG))
    await asyncio.sleep(0.01)
    again = asyncio.create_task(model_choice.prepare(world.services, BIG))
    await asyncio.sleep(0)
    closed.cancel()
    assert (await again)["state"] == "ready"
    assert len([step for step in world.done if step[0] == "load"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["far@remote", "own.gguf", "unknown"])
async def test_what_ollama_does_not_hold_is_left_to_the_turn(world, name):
    assert (await model_choice.prepare(world.services, name))["state"] == "skipped" and world.done == []


@pytest.mark.asyncio
async def test_a_model_of_carlegids_llama_server_starts_there(world):
    async def load_for_switch(name):
        world.done.append(("llama-server", name))
        return True

    world.services.llamacpp = SimpleNamespace(handles=lambda name: name == "own.gguf", load_for_switch=load_for_switch)
    assert (await model_choice.prepare(world.services, "own.gguf"))["state"] == "ready"
    assert ("llama-server", "own.gguf") in world.done and not [s for s in world.done if s[0] == "load"]


@pytest.mark.asyncio
@pytest.mark.parametrize("still_its_own, state", [(False, "ready"), (True, "skipped")])
async def test_a_model_llama_server_does_not_take_now_is_loaded_on_ollama(world, still_its_own, state):
    """Another program holds the graphics card: Ollama can make room. A GGUF only llama-server has stays its own."""
    takes = {"now": True}

    async def load_for_switch(name):
        takes["now"] = still_its_own
        raise RuntimeError("another program's model holds the GPU")

    world.services.llamacpp = SimpleNamespace(handles=lambda name: takes["now"], load_for_switch=load_for_switch)
    answer = await model_choice.prepare(world.services, BIG)
    assert answer["state"] == state
    assert [step for step in world.done if step[0] == "load"] == ([] if still_its_own else [("load", BIG, True)])


@pytest.mark.asyncio
@pytest.mark.parametrize("engine, holding, state", [("vllm", [], "skipped"), ("", ["strata"], "skipped"),
                                                    ("ollama", [], "ready"), ("", [], "ready")])
async def test_the_engine_selector_is_followed(world, monkeypatch, engine, holding, state):
    from engine.llm.engines import registry, routing

    async def resolve(selector, model, *, user_id, restricted):
        assert user_id == "u1"
        return SimpleNamespace(engine=engine, target=model, fallback="") if engine else None

    world.services.settings.engines.selector = True
    monkeypatch.setattr(routing, "resolve", resolve)
    monkeypatch.setattr(registry, "selector_of", lambda services: SimpleNamespace(
        lifecycle=SimpleNamespace(busy=False, holding=lambda: holding)))
    assert (await model_choice.prepare(world.services, BIG, "u1"))["state"] == state


@pytest.mark.asyncio
async def test_off_quiet_and_errors_change_nothing(world, monkeypatch):
    from engine.app import warm_up
    from engine.llm.residency import quiet

    async def broken(*args, **kwargs):
        raise RuntimeError("no memory")

    monkeypatch.setattr(warm_up, "load_model", broken)
    assert await model_choice.prepare(world.services, BIG) == {"state": "skipped", "model": BIG, "reason": "no memory"}
    monkeypatch.setattr(quiet, "active", lambda: True)
    assert "quiet" in (await model_choice.prepare(world.services, BIG))["reason"]
    world.services.settings.residency.prepare_on_choice = False
    assert (await model_choice.prepare(world.services, BIG))["state"] == "off"


def test_the_route_is_the_owners(monkeypatch):
    from fastapi import FastAPI

    from engine.api.dependencies import get_access, get_services
    from engine.api.routes.system import ollama_power
    from engine.security.auth.access_policy import Access

    async def prepare(services, model, user_id=None):
        return {"state": "ready", "model": model, "reason": ""}

    monkeypatch.setattr(ollama_power.model_choice, "prepare", prepare)
    app = FastAPI()
    app.include_router(ollama_power.router)
    app.dependency_overrides[get_services] = lambda: SimpleNamespace()
    app.dependency_overrides[get_access] = lambda: Access(user=None, local=True)
    client = TestClient(app)
    assert client.post("/api/ollama/power/prepare", json={"model": f" {BIG} "}).json()["model"] == BIG
    assert client.post("/api/ollama/power/prepare", json={"model": ""}).status_code == 422
    app.dependency_overrides[get_access] = lambda: Access(user=None, local=False)
    assert client.post("/api/ollama/power/prepare", json={"model": BIG}).status_code in (401, 403)
