"""
I9 GPU queueing for two users on two models (engine/llm/catalogue/model_queue.py, engine/llm/residency/residency.py can_coexist):

  - can_coexist: models already loaded together, enough free VRAM (+ what evictable models hold), split models,
    unknown sizes (None = cannot tell), CPU-only RAM, disabled policy;
  - the queue: only OTHER users' turns on a model that cannot stay loaded with this one make a turn wait; same user
    or same model or compatible models never wait; first come first served; the maximum wait; off = no queue;
  - GET /api/models/queue: owner only;
  - THROUGH THE CHATRUNNER (server.model_queue_scope users): user B's turn on model Y waits ("Queued" status) while
    user A's turn on X runs and starts when it ends; one person with two chats on two models is never queued;
    server.model_queue off = as before. With the default scope (chats) user B's turn waits as well.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.catalogue.model_queue import ModelQueue, queue_enabled
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency.residency import ResidencyPolicy

GB = 1024 ** 3
X, Y = "model-x:14b", "model-y:8b"


class FakeOllama:
    def __init__(self, running):
        self.running = running

    async def loaded_models(self, max_age: float = 2.0):
        return [dict(m) for m in self.running]


class FakeRegistry:
    def __init__(self, sizes):
        self.sizes = sizes

    async def get(self, name):
        return ModelInfo(name=name, size_bytes=self.sizes.get(name))


def policy(running, free_mb, sizes, total_mb=8192):
    async def gpu():
        return GpuMemory(total_mb, total_mb - free_mb, free_mb, True)

    return ResidencyPolicy(FakeOllama(running), FakeRegistry(sizes), gpu_probe=gpu)


# --------------------------------------------------------------------------- #
# can_coexist
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_can_coexist_from_the_measured_memory():
    loaded_x = [{"name": X, "size": 6 * GB, "size_vram": 6 * GB}]
    # 8 GB GPU, X takes 6 GB: Y (5 GB + overhead) does not fit next to it
    assert await policy(loaded_x, 2048, {Y: 5 * GB}).can_coexist([X, Y]) is False
    # 48 GB GPU: it fits
    assert await policy(loaded_x, 40 * 1024, {Y: 5 * GB}, total_mb=48 * 1024).can_coexist([X, Y]) is True
    # both already loaded together: nothing to swap
    both = loaded_x + [{"name": Y, "size": 5 * GB, "size_vram": 5 * GB}]
    assert await policy(both, 100, {}).can_coexist([X, Y]) is True
    # a model of the set already split between GPU and RAM: the GPU is full
    split = [{"name": X, "size": 10 * GB, "size_vram": 7 * GB}]
    assert await policy(split, 100, {Y: 1 * GB}).can_coexist([X, Y]) is False
    # an idle third model may be evicted without harm: its memory counts
    with_idle = loaded_x + [{"name": "idle:1b", "size": 3 * GB, "size_vram": 3 * GB}]
    assert await policy(with_idle, 200, {Y: 2 * GB}).can_coexist([X, Y]) is True
    # unknown size: cannot tell
    assert await policy(loaded_x, 2048, {}).can_coexist([X, Y]) is None
    # one model only, or the policy disabled: always
    assert await policy(loaded_x, 0, {}).can_coexist([X]) is True
    disabled = policy(loaded_x, 0, {Y: 50 * GB})
    disabled.enabled = False
    assert await disabled.can_coexist([X, Y]) is True


@pytest.mark.asyncio
async def test_can_coexist_cpu_only_uses_the_ram():
    async def no_gpu():
        return GpuMemory()

    loaded = [{"name": X, "size": 6 * GB, "size_vram": 0}]
    tight = ResidencyPolicy(FakeOllama(loaded), FakeRegistry({Y: 5 * GB}), gpu_probe=no_gpu,
                            ram_probe=lambda: {"available_mb": 2048})
    roomy = ResidencyPolicy(FakeOllama(loaded), FakeRegistry({Y: 5 * GB}), gpu_probe=no_gpu,
                            ram_probe=lambda: {"available_mb": 64 * 1024})
    assert await tight.can_coexist([X, Y]) is False
    assert await roomy.can_coexist([X, Y]) is True


# --------------------------------------------------------------------------- #
# The queue
# --------------------------------------------------------------------------- #

class Fits:
    def __init__(self, value):
        self.value = value
        self.asked: list[list[str]] = []

    async def can_coexist(self, names):
        self.asked.append(list(names))
        return self.value


@pytest.mark.asyncio
async def test_other_users_turn_on_an_incompatible_model_waits_until_release():
    queue = ModelQueue(Fits(False), recheck_s=0.05)
    first = await queue.acquire(X, None)
    noticed = []

    async def on_queued(blocking, position):
        noticed.append((blocking, position))

    waiting = asyncio.create_task(queue.acquire(Y, "user-b", on_queued))
    await asyncio.sleep(0.15)
    assert not waiting.done() and noticed == [(X, 1)]
    assert queue.snapshot()["queued"][0]["model"] == Y and "user" not in str(queue.snapshot())
    await queue.release(first)
    second = await asyncio.wait_for(waiting, 1)
    assert second is not None and queue.snapshot() == {"running": [{"model": Y}], "queued": []}
    await queue.release(second)


@pytest.mark.asyncio
async def test_same_user_same_model_or_compatible_models_never_wait():
    fits = Fits(False)
    queue = ModelQueue(fits, recheck_s=0.05)
    owner_x = await queue.acquire(X, None)
    owner_y = await asyncio.wait_for(queue.acquire(Y, None), 0.5)                # one person, two chats: never queued
    other_x = await asyncio.wait_for(queue.acquire(X, "user-b"), 0.5)            # same model as the other user's turn
    assert all(ticket is not None for ticket in (owner_x, owner_y, other_x))
    for ticket in (owner_x, owner_y, other_x):
        await queue.release(ticket)
    roomy = ModelQueue(Fits(True), recheck_s=0.05)
    running = await roomy.acquire(X, None)
    assert await asyncio.wait_for(roomy.acquire(Y, "user-b"), 0.5) is not None   # they fit together: no wait
    await roomy.release(running)
    unknown = ModelQueue(Fits(None), recheck_s=0.05)
    await unknown.acquire(X, None)
    assert await asyncio.wait_for(unknown.acquire(Y, "user-b"), 0.5) is not None  # cannot tell: as before
    without = ModelQueue(None)
    await without.acquire(X, None)
    assert await asyncio.wait_for(without.acquire(Y, "user-b"), 0.5) is not None


@pytest.mark.asyncio
async def test_bounded_overtaking_then_first_come_first_served_and_maximum_wait():
    """I219-7: a turn whose model can run now (C on X, X running) no longer waits behind an incompatible one (B on
    Y); each waiting turn lets at most MAX_OVERTAKES later turns go first, then it is served first."""
    from engine.llm.catalogue.model_queue import MAX_OVERTAKES

    queue = ModelQueue(Fits(False), recheck_s=0.05)
    running_x = await queue.acquire(X, "a")
    waiting_y = asyncio.create_task(queue.acquire(Y, "b"))
    await asyncio.sleep(0.05)
    overtakers = [await asyncio.wait_for(queue.acquire(X, f"c{i}"), 0.5) for i in range(MAX_OVERTAKES)]
    late_x = asyncio.create_task(queue.acquire(X, "late"))     # B was overtaken MAX_OVERTAKES times: no more
    await asyncio.sleep(0.15)
    assert not waiting_y.done() and not late_x.done()
    for ticket in (running_x, *overtakers):
        await queue.release(ticket)
    ticket_y = await asyncio.wait_for(waiting_y, 1)            # the oldest turn first
    await asyncio.sleep(0.1)
    assert not late_x.done()                                   # now Y runs: the late X waits for it
    await queue.release(ticket_y)
    await queue.release(await asyncio.wait_for(late_x, 1))

    impatient = ModelQueue(Fits(False), max_wait_s=lambda: 0.2, recheck_s=0.05)
    await impatient.acquire(X, "a")
    assert await asyncio.wait_for(impatient.acquire(Y, "b"), 1) is not None     # started anyway after the wait


@pytest.mark.asyncio
async def test_cancelled_waiter_leaves_the_queue_and_off_means_no_queue():
    queue = ModelQueue(Fits(False), recheck_s=0.05)
    await queue.acquire(X, "a")
    waiting = asyncio.create_task(queue.acquire(Y, "b"))
    await asyncio.sleep(0.1)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert queue.snapshot()["queued"] == []
    off = ModelQueue(Fits(False), enabled=lambda: False)
    assert await off.acquire(X, "a") is None and await off.acquire(Y, "b") is None


def test_setting_values(services):
    assert queue_enabled(services.settings) is True                 # default auto
    for value in ("off", False, "no"):
        services.settings.server.model_queue = value
        assert queue_enabled(services.settings) is False
    services.settings.server.model_queue = "auto"


def network_token(app) -> dict:
    """A user connected from the local network (signed in, not the owner)."""
    lan = TestClient(app, client=("192.168.1.50", 50001))
    token = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123-test-passphrase"}).json()["token"]
    return lan, {"Authorization": f"Bearer {token}"}


def test_queue_route_is_owner_only(isolated_settings):
    from engine.main import create_app
    from tests.unit.llm.catalogue.test_model_card import LOCAL

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        assert local.get("/api/models/queue").json() == {"enabled": True, "running": [], "queued": []}
        lan, headers = network_token(app)
        assert lan.get("/api/models/queue", headers=headers).status_code == 403


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

class GatedModel:
    """Model X answers only when the gate opens; every call is recorded in order."""

    def __init__(self):
        self.gate = asyncio.Event()
        self.order: list[tuple[str, str]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        async def stream():
            self.order.append(("start", model))
            if model == X:
                await self.gate.wait()
            self.order.append(("end", model))
            yield {"message": {"content": f"Answer from {model}."}, "done": True}
        return stream()

    async def chat(self, *args, **kwargs):
        return {"content": ""}


def two_model_runner(services, tmp_path, coexist):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    runner, _, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    models = {name: ModelInfo(name=name, capabilities=["tools"], context_length=8192) for name in (X, Y)}

    async def get(name):
        return models.get(name)

    async def can_coexist(names):
        return coexist

    services.models.get = get
    services.residency.can_coexist = can_coexist
    fake = GatedModel()
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    return runner, fake


def race(services, runner, fake, user_b):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    async def scenario():
        chat_a = services.conversations.create_conversation(model=X)
        chat_b = services.conversations.create_conversation(model=Y, user_id=user_b)
        turn_a = asyncio.create_task(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat_a["id"], message="hello there", model=X, language="en"))))
        for _ in range(200):
            if ("start", X) in fake.order:
                break
            await asyncio.sleep(0.01)
        turn_b = asyncio.create_task(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat_b["id"], message="hi there", model=Y, language="en", user_id=user_b))))
        await asyncio.sleep(0.4)
        started_early = ("start", Y) in fake.order
        snapshot = services.model_queue.snapshot() if services.model_queue else None
        fake.gate.set()
        events_a, events_b = await asyncio.gather(turn_a, turn_b)
        await asyncio.gather(*runner._background, return_exceptions=True)
        runs_b = runner.task_store.runs(chat_b["id"])
        decisions = [e for e in runner.task_store.events(runs_b[-1]["id"]) if e.get("type") == "model_queue"]
        return started_early, snapshot, events_a, events_b, decisions

    return asyncio.run(scenario())


def statuses(events):
    return [str((e.get("data") or e).get("text") or e) for e in events if e.get("type") == "status"]


def test_second_users_turn_on_another_model_is_queued_and_runs_after(services, tmp_path):
    services.settings.server.model_queue_scope = "users"
    runner, fake = two_model_runner(services, tmp_path, coexist=False)
    started_early, snapshot, events_a, events_b, decisions = race(services, runner, fake, "user-b")
    assert not started_early
    assert snapshot["queued"] == [{"model": Y, "waiting_s": snapshot["queued"][0]["waiting_s"]}]
    assert fake.order.index(("end", X)) < fake.order.index(("start", Y))
    assert any("Queued" in text for text in statuses(events_b)), statuses(events_b)
    assert not any("Queued" in text for text in statuses(events_a))
    assert decisions and decisions[0]["model"] == Y
    assert services.model_queue.snapshot() == {"running": [], "queued": []}


def test_default_scope_chats_queues_the_second_users_turn_too(services, tmp_path):
    assert services.settings.server.model_queue_scope == "chats"
    runner, fake = two_model_runner(services, tmp_path, coexist=False)
    started_early, _, _, events_b, decisions = race(services, runner, fake, "user-b")
    assert not started_early and decisions
    assert fake.order.index(("end", X)) < fake.order.index(("start", Y))
    assert any("Waiting for the model" in text for text in statuses(events_b)), statuses(events_b)


def test_one_person_with_two_chats_and_the_off_setting_are_not_queued(services, tmp_path):
    services.settings.server.model_queue_scope = "users"
    runner, fake = two_model_runner(services, tmp_path, coexist=False)
    started_early, _, _, events_b, decisions = race(services, runner, fake, None)
    assert started_early and not decisions                      # single user: unchanged
    assert not any("Queued" in text for text in statuses(events_b))


def test_queue_off_runs_both_at_once(services, tmp_path):
    services.settings.server.model_queue = "off"
    runner, fake = two_model_runner(services, tmp_path, coexist=False)
    started_early, _, _, events_b, decisions = race(services, runner, fake, "user-b")
    assert started_early and not decisions
    assert not any("Queued" in text for text in statuses(events_b))
