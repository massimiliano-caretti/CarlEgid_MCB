"""3a / AR-17 the beside lane's parallel slot (server.light_lane_beside: slot; engine/llm/residency/parallel_slot.py):
a light turn runs on the busy resident model in a spare slot, never on a second model, with fakes."""

from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace

import pytest

from engine.llm.catalogue.model_queue import ModelQueue
from engine.llm.residency import beside_lane, parallel_slot
from engine.llm.residency import memory_planner as planner_package
from engine.llm.residency.memory_planner import GpuMemory
from engine.llm.residency.residency import LoadedModel

GB, MB = 1024 ** 3, 1024 ** 2
REQUEST = SimpleNamespace(plan_mode=False, autonomous=False, attachments=None, user_id="second")
CODER, CHAT, SMALL = "qwen3-coder:30b", "lfm2.5:24b", "qwen3.5:4b"
# qwen3-coder:30b's attention: 48 layers, 4 KV heads of 128 -> 48 * 4 * 256 * 2 bytes (f16) = 96 KiB per token
INFO = {"general.architecture": "qwen3moe", "qwen3moe.block_count": 48, "qwen3moe.attention.head_count": 32,
        "qwen3moe.attention.head_count_kv": 4, "qwen3moe.attention.key_length": 128,
        "qwen3moe.attention.value_length": 128, "qwen3moe.embedding_length": 2048}
PER_TOKEN = 48 * 4 * 256 * 2


class Residency:
    """What is loaded (/api/ps): the coder, whole in VRAM, at `context` tokens per slot; SMALL would fit beside it."""

    def __init__(self, loaded=(CODER,), context=32768, gate=None):
        self.models, self.context, self.gate, self.reads = list(loaded), context, gate, 0

    async def loaded(self):
        self.reads += 1
        if self.gate is not None:
            await self.gate.wait()
        return [LoadedModel(name, 18 * GB, 18 * GB, self.context) for name in self.models]

    async def can_coexist(self, models):
        return set(models) <= {CODER, SMALL}


class Planner:
    def __init__(self, need=0, free_mb=500):
        self.need, self.free_mb, self.asked = need, free_mb, []

    async def _model_details(self, name):
        self.asked.append(name)
        return {"model_info": INFO}

    def context_decisions(self):
        return {}

    def typical_need(self, name):
        return self.need

    async def gpu(self):
        return GpuMemory(8192, 8192 - self.free_mb, self.free_mb, True)


class Models:
    def __init__(self):
        self.asked = []

    async def get(self, name):
        self.asked.append(name)
        return SimpleNamespace(name=name, size_bytes=3 * GB, source="ollama") if name in (CHAT, SMALL, CODER) else None


@pytest.fixture(autouse=True)
def _slots(monkeypatch):
    """Ollama's slots (OLLAMA_NUM_PARALLEL) set per test; the KV cache type f16; the refusal log fresh."""
    state = {"slots": 2}
    monkeypatch.setattr(planner_package, "ollama_num_parallel", lambda: state["slots"])
    monkeypatch.setattr(parallel_slot, "_cache_type", lambda services, model: "f16")
    monkeypatch.setattr(parallel_slot, "_told", set())
    return state


def _setup(residency=None, mode="slot", slot_ctx=0, planner=None):
    server = SimpleNamespace(light_lane_beside=mode, light_lane_slot_ctx=slot_ctx, light_lane_model="",
                             light_lane_beside_models=[])
    settings = SimpleNamespace(server=server, router=SimpleNamespace(fast_model=SMALL),
                               llamacpp=SimpleNamespace(models=[], parallel=1))
    services = SimpleNamespace(settings=settings, models=Models(), residency=residency or Residency(),
                               memory_planner=planner or Planner())
    services.model_queue = ModelQueue(services.residency, scope=lambda: "chats", recheck_s=0.01,
                                      max_wait_s=lambda: 30.0,
                                      slots_of=lambda model: parallel_slot.server_slots(services, model))
    return services, services.model_queue


def _turn(model=CHAT):
    return SimpleNamespace(user_text="che ore sono a Tokyo?", complex_task=False, agent_def=None, conversation_id="c2",
                           recorder=None, model=SimpleNamespace(name=model, size_bytes=14 * GB), beside_lane="")


def _while_coding(queue, body, chats=("c1",)):
    """body() run while other chats' coding turns hold the coder."""
    async def scenario():
        tickets = [await queue.acquire(CODER, "first", conversation_id=chat) for chat in chats]
        try:
            return await body()
        finally:
            for ticket in tickets:
                await queue.release(ticket)
    return asyncio.run(scenario())


def _reroute(services, turn):
    return beside_lane.reroute(services, turn, REQUEST, coding=False, project=False)


def test_a_light_question_runs_in_a_spare_slot_of_the_busy_model_and_starts_at_once():
    services, queue = _setup()
    turn = _turn()

    async def body():
        moved = await _reroute(services, turn)
        ticket = await asyncio.wait_for(queue.acquire(turn.model.name, "second", conversation_id="c2"), timeout=1.0)
        running = [entry["model"] for entry in queue.snapshot()["running"]]
        await queue.release(ticket)
        return moved, running
    moved, running = _while_coding(queue, body)
    assert moved and turn.model.name == CODER and turn.beside_lane == CODER
    assert running == [CODER, CODER]                             # one model, two slots: never a second model
    assert services.models.asked == [CODER]                      # no candidate of the old path was even looked up


def test_one_slot_only_the_turn_queues_and_never_takes_the_small_model_that_would_fit(_slots, caplog):
    _slots["slots"] = 1
    services, queue = _setup()
    turn = _turn()

    async def body():
        with caplog.at_level(logging.INFO, logger="engine.llm.residency.parallel_slot"):
            first = await _reroute(services, turn)
            second = await _reroute(services, turn)
        try:
            await asyncio.wait_for(queue.acquire(turn.model.name, "second", conversation_id="c2"), timeout=0.1)
            return first, second, False
        except asyncio.TimeoutError:
            return first, second, True
    first, second, waited = _while_coding(queue, body)
    assert not first and not second and waited and turn.model.name == CHAT and turn.beside_lane == ""
    refusals = [record.getMessage() for record in caplog.records if "no parallel slot" in record.getMessage()]
    assert len(refusals) == 1 and "one slot" in refusals[0]     # logged once, with the KV a second slot would cost
    assert SMALL not in services.models.asked


def test_no_slot_when_every_slot_is_busy_turns_wait_or_the_model_is_not_loaded():
    services, queue = _setup()
    turn = _turn()
    assert not _while_coding(queue, lambda: _reroute(services, turn), chats=("c1", "c3"))   # 2 of 2 slots busy
    services, queue = _setup(residency=Residency(loaded=()))
    assert not _while_coding(queue, lambda: _reroute(services, turn))                     # loading it would evict
    services, queue = _setup()

    async def queued_first():
        waiting = asyncio.ensure_future(queue.acquire("other:70b", "third", conversation_id="c4"))
        await asyncio.sleep(0.02)
        moved = await _reroute(services, turn)
        waiting.cancel()
        return moved
    assert not _while_coding(queue, queued_first)                                          # no overtaking
    assert turn.model.name == CHAT


def test_the_light_budget_must_fit_the_slot_context():
    turn = _turn()
    services, queue = _setup(residency=Residency(context=8192), slot_ctx=12000)
    assert not _while_coding(queue, lambda: _reroute(services, turn))
    services, queue = _setup(residency=Residency(context=8192), planner=Planner(need=6000))   # auto: measured need
    assert _while_coding(queue, lambda: _reroute(services, turn)) and turn.model.name == CODER
    assert parallel_slot.light_budget(_setup(planner=Planner(need=0))[0], CHAT) == parallel_slot.DEFAULT_LIGHT_CTX


def test_the_kv_cost_is_computed_from_the_metadata_and_reported(_slots):
    services, queue = _setup(slot_ctx=4096)
    found = _while_coding(queue, lambda: parallel_slot.admit(services, queue, CODER, 4096))
    assert found.ok and found.slot_kv_bytes == PER_TOKEN * 32768 and found.light_kv_bytes == PER_TOKEN * 4096
    assert found.extra_bytes == 0 and found.free_bytes is None   # reserved at the load: no memory probe needed
    _slots["slots"] = 1
    found = _while_coding(queue, lambda: parallel_slot.admit(services, queue, CODER, 4096))
    assert not found.ok and found.extra_bytes == PER_TOKEN * 32768 == 3 * GB
    assert found.free_bytes == 500 * MB and "would not fit" in found.reason
    services.memory_planner.free_mb = 4096
    found = _while_coding(queue, lambda: parallel_slot.admit(services, queue, CODER, 4096))
    assert not found.ok and "it would fit" in found.reason       # fits, but a new slot is a reload: still refused


def test_the_main_lane_is_never_delayed_by_the_admission():
    services, queue = _setup()

    async def scenario():
        services.residency.gate = asyncio.Event()
        main = await queue.acquire(CODER, "first", conversation_id="c1")
        deciding = asyncio.ensure_future(_reroute(services, _turn()))
        await asyncio.sleep(0.01)                                # the admission is stuck reading /api/ps
        started = time.perf_counter()
        other = await asyncio.wait_for(queue.acquire(CODER, "first", conversation_id="c5"), timeout=0.5)
        await queue.release(main)
        elapsed = time.perf_counter() - started
        services.residency.gate.set()
        moved = await deciding
        await queue.release(other)
        return elapsed, moved
    elapsed, moved = asyncio.run(scenario())
    assert elapsed < 0.05                                        # it took no lock of the queue


def test_the_setting_values():
    def mode(value):
        return beside_lane.mode(SimpleNamespace(server=SimpleNamespace(light_lane_beside=value)))
    assert [mode(v) for v in (False, True, "off", "slot", "SLOT", "model", "", "maybe")] == \
        ["off", "slot", "off", "slot", "slot", "model", "off", "off"]
    assert beside_lane.mode(SimpleNamespace()) == "off"


def test_the_queue_counts_the_slots_of_each_model():
    queue = ModelQueue(None, slots_of=lambda model: {"a": 3}.get(model, 1), model_slots=lambda: 2)
    assert queue.slots("a") == 3 and queue.slots("b") == 1
    assert ModelQueue(None, model_slots=lambda: 2).slots("b") == 2
    assert ModelQueue(None, slots_of=lambda model: 1 / 0).slots("a") == 1


def test_the_admission_costs_little_cpu():
    services, queue = _setup()

    async def body():
        await parallel_slot.admit(services, queue, CODER, 4096)
        rounds = 2000
        started = time.process_time()
        for _ in range(rounds):
            await parallel_slot.admit(services, queue, CODER, 4096)
        return (time.process_time() - started) / rounds
    per_call = _while_coding(queue, body)
    print(f"admission: {per_call * 1e6:.1f} us CPU per decision")
    assert per_call < 0.002
