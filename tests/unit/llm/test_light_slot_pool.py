"""3a (2026-10-29) the light slot without a second full KV cache and without a reload, with fakes:
llama-server's unified KV pool (llamacpp.kv_unified, engine/llm/backends/llamacpp/kv_pool.py), the light turn capped to
its slot (parallel_slot.turn_cap / fit_light_tools, beside_lane.leave_slot, ModelQueue alone) and the doctor's
"Light lane" row (parallel_slot.lane_estimate)."""

from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace

import pytest

from engine.llm.backends.llamacpp import kv_pool, server_args, turn_context
from engine.llm.backends.llamacpp.kv_pool import KvPool, pool_for
from engine.llm.backends.llamacpp.profile import ModelProfile
from engine.llm.catalogue.model_queue import ModelQueue
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency import beside_lane, parallel_slot
from engine.llm.residency import memory_planner as mp
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner
from engine.maintenance import doctor_capabilities
from tests.unit.llm.test_beside_lane_slot import (CODER, GB, INFO, MB, PER_TOKEN, Planner, Residency, _setup, _turn,
                                                  _while_coding)

# The options of the installed build (llama-server b11537, commit 8e2d31e0e, `--help`, 2026-10-29), verbatim
HELP_B11537 = """\
-c,    --ctx-size N                     size of the prompt context (default: 0, 0 = loaded from model)
--kv-unified-per-slot N                 context limit per parallel slot (default: unset, behavior unchanged).
                                        when set without -c/--ctx-size, the shared KV pool is sized to
                                        n_parallel*N
-kvu,  --kv-unified, -no-kvu, --no-kv-unified
                                        use single unified KV buffer shared across all sequences (default:
                                        enabled if number of slots is auto)
-np,   --parallel N                     number of server slots (default: -1, -1 = auto)
"""
OLD_HELP = "-np,   --parallel N                     number of server slots (default: 1)\n"
PROFILE = ModelProfile(name=CODER, gguf_path="/blobs/x", block_count=48, expert_count=128)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(kv_pool, "_warned", set())
    monkeypatch.setattr(parallel_slot, "_told", set())
    monkeypatch.setattr(parallel_slot, "_cache_type", lambda services, model: "f16")
    monkeypatch.setattr(mp, "ollama_num_parallel", lambda: 2)


def _llama(parallel=2, unified=True):
    return SimpleNamespace(parallel=parallel, kv_unified=unified, models=[CODER])


def _args(pool, context=32768, help_text=HELP_B11537, parallel=2):
    return server_args.build_server_args("llama-server", PROFILE, host="h", port=1, context=context, cpu_moe_layers=0,
                                         features=server_args.parse_help(help_text), parallel=parallel, pool=pool)


# --------------------------------------------------------------------------- #
# 1. llama-server: one pool, sized by the total
# --------------------------------------------------------------------------- #

def test_the_flags_are_read_from_the_installed_builds_help():
    features = server_args.parse_help(HELP_B11537)
    assert features.has("--kv-unified") and features.has("--kv-unified-per-slot") and features.has("--parallel")


def test_unified_pool_is_context_plus_reserve_never_parallel_times_context():
    features = server_args.parse_help(HELP_B11537)
    pool = pool_for(_llama(), features, 8192)
    assert pool == KvPool(2, True, 8192) and pool.total(32768) == 40960 and pool.extra == 8192
    args = _args(pool)
    assert args[args.index("-c") + 1] == "40960"                     # not 2 x 32768
    assert "--kv-unified" in args and args[args.index("--kv-unified-per-slot") + 1] == "32768"
    assert args[args.index("--parallel") + 1] == "2"


def test_off_by_default_and_without_support_nothing_changes(caplog):
    features = server_args.parse_help(HELP_B11537)
    off = pool_for(_llama(unified=False), features, 8192)
    assert off == KvPool(2) and off.total(32768) == 65536
    args = _args(off)
    assert args[args.index("-c") + 1] == "65536" and "--kv-unified" not in args
    assert _args(None) == args                                       # the call without a pool: exactly as before
    assert pool_for(_llama(parallel=1), features, 8192) == KvPool(1)   # one slot: nothing to share
    with caplog.at_level(logging.WARNING, logger="engine.llm.backends.llamacpp.kv_pool"):
        old = pool_for(_llama(), server_args.parse_help(OLD_HELP), 8192)
        pool_for(_llama(), server_args.parse_help(OLD_HELP), 8192)
    assert old == KvPool(2) and "--kv-unified" not in _args(old, help_text=OLD_HELP)
    assert sum("lists no --kv-unified" in r.getMessage() for r in caplog.records) == 1     # said once
    no_per_slot = HELP_B11537.replace("--kv-unified-per-slot", "--something-else")
    args = _args(pool_for(_llama(), server_args.parse_help(no_per_slot), 8192), help_text=no_per_slot)
    assert "--kv-unified" in args and "--kv-unified-per-slot" not in args


def test_the_vram_plan_counts_the_pool_not_one_cache_per_slot(monkeypatch):
    seen = []

    def plan(profile, free_mb, context, cache_type, reserve_mb):
        seen.append(context)
        return 10                                                    # the same expert layers at any context
    monkeypatch.setattr(turn_context, "plan_cpu_moe", plan)
    chosen, layers = turn_context.speed_context(PROFILE, 8000, 10000, 16384, "q8_0", 1000, pool_extra=4096)
    assert layers == 10 and chosen == 16384                          # the request's context, not the pool's
    assert seen and all(context > 4096 for context in seen)
    assert max(seen) == 16384 + 4096                                 # the pool: context + the light reserve
    seen.clear()
    turn_context.speed_context(PROFILE, 8000, 10000, 16384, "q8_0", 1000)
    assert max(seen) == 16384                                        # without a pool: as before


# --------------------------------------------------------------------------- #
# 2. Admission and the cap: never a reload for a light turn
# --------------------------------------------------------------------------- #

def _llama_services(pool, slot_ctx=0):
    services, queue = _setup(slot_ctx=slot_ctx)
    services.settings.llamacpp = _llama()
    services.llamacpp = SimpleNamespace(served_pool=lambda model: pool if model == CODER else None)
    return services, queue


def test_the_light_slot_of_a_unified_pool_is_its_reserve():
    services, queue = _llama_services(KvPool(2, True, 8192))
    found = _while_coding(queue, lambda: parallel_slot.admit(services, queue, CODER, 6000))
    assert found.ok and found.slot_ctx == 8192 and found.extra_bytes == 0
    assert found.slot_kv_bytes == PER_TOKEN * 8192                  # the reserve's KV, allocated at the start
    found = _while_coding(queue, lambda: parallel_slot.admit(services, queue, CODER, 12000))
    assert not found.ok and found.reason == "slot context below the light budget"


def test_the_cap_is_set_for_the_turn_and_lifted_after_it():
    services, queue = _setup()
    turn = _turn()
    turn.beside_slot_ctx, turn.slot_cap_token = 0, None

    async def body():
        moved = await beside_lane.reroute(services, turn, SimpleNamespace(plan_mode=False, autonomous=False,
                                                                          attachments=None, user_id="second"),
                                          coding=False, project=False)
        inside = parallel_slot.turn_cap()
        parallel_slot.uncap_turn(turn.slot_cap_token)
        return moved, inside, parallel_slot.turn_cap()
    moved, inside, after = _while_coding(queue, body)
    assert moved and inside == 32768 == turn.beside_slot_ctx and after == 0
    assert parallel_slot.turn_cap() == 0                             # another task never sees it


def _tools(*names):
    return [SimpleNamespace(name=name) for name in names]


def test_a_prompt_too_big_for_the_slot_trims_the_tools_then_queues(caplog):
    tools = _tools("web_search", "run_shell", "edit_file", "recall")

    def need(chosen):                                                # 3000 tokens of prompt + 2000 per tool
        return 3000 + 2000 * len(chosen)
    kept, fits, used = parallel_slot.fit_light_tools(CODER, 16384, tools, need)
    assert fits and kept is tools and used == 11000
    kept, fits, used = parallel_slot.fit_light_tools(CODER, 8192, tools, need)
    assert fits and [tool.name for tool in kept] == ["web_search", "recall"] and used == 7000
    with caplog.at_level(logging.INFO, logger="engine.llm.residency.parallel_slot"):
        for _ in range(2):
            kept, fits, used = parallel_slot.fit_light_tools(CODER, 4096, tools, need)
    assert not fits and kept is tools and used == 7000
    assert sum("waits in the queue" in r.getMessage() for r in caplog.records) == 1        # logged once


def test_leaving_the_slot_waits_alone_in_the_queue():
    calls = []

    class Runner:
        async def _release_model(self, ticket):
            calls.append(("release", ticket))

        async def _wait_for_model(self, model, request, emit, recorder, conversation_id, alone=False):
            calls.append(("wait", model, alone))
            return "ticket-2"

    turn = SimpleNamespace(model=SimpleNamespace(name=CODER), model_ticket="ticket-1", recorder=None,
                           conversation_id="c2", beside_slot_ctx=8192, slot_cap_token=None)

    async def scenario():
        turn.slot_cap_token = parallel_slot.cap_turn(8192)
        await beside_lane.leave_slot(Runner(), turn, SimpleNamespace(), None)
        return parallel_slot.turn_cap()
    assert asyncio.run(scenario()) == 0
    assert calls == [("release", "ticket-1"), ("wait", CODER, True)]
    assert turn.model_ticket == "ticket-2" and turn.beside_slot_ctx == 0 and turn.slot_cap_token is None


def test_an_alone_ticket_waits_until_no_other_turn_runs_on_the_model():
    queue = ModelQueue(None, scope=lambda: "chats", recheck_s=0.01, slots_of=lambda model: 2)

    async def scenario():
        main = await queue.acquire(CODER, "first", conversation_id="c1")
        beside = await asyncio.wait_for(queue.acquire(CODER, "second", conversation_id="c2"), timeout=0.5)
        await queue.release(beside)
        alone = asyncio.ensure_future(queue.acquire(CODER, "second", conversation_id="c2", alone=True))
        await asyncio.sleep(0.05)
        waited = not alone.done()
        await queue.release(main)
        ticket = await asyncio.wait_for(alone, timeout=0.5)
        await queue.release(ticket)
        return waited
    assert asyncio.run(scenario())


class FakeClient:
    def __init__(self, context):
        self.running = [{"name": CODER, "context_length": context, "size": 21000 * MB, "size_vram": 7000 * MB}]

    async def list_running(self):
        return list(self.running)

    async def show_model(self, name):
        return {"model_info": INFO, "tensors": []}

    async def list_models(self):
        return []


def test_the_planner_never_grows_the_busy_model_for_a_capped_turn(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    model = ModelInfo(name=CODER, capabilities=["tools"], context_length=262144, size_bytes=17697 * MB,
                      parameter_size="30.5B", family="qwen3moe")

    def planner():
        built = MemoryPlanner(FakeClient(32768), 16384, policy=ContextPolicy())
        built._gpu_cache = (1e18, GpuMemory(8192, 7000, 1192, True))
        built.ram = lambda: {"total_mb": 64000, "available_mb": 50000}
        return built

    async def ask(cap):
        token = parallel_slot.cap_turn(cap) if cap else None
        try:
            return (await planner().options_for(model, 16384, min_ctx=50000))["num_ctx"]
        finally:
            parallel_slot.uncap_turn(token)
    assert asyncio.run(ask(0)) > 32768                               # an uncapped turn grows it (a reload): as before
    assert asyncio.run(ask(32768)) == 32768                          # the light turn keeps the loaded context


# --------------------------------------------------------------------------- #
# 3. The doctor's row: the doubled KV on Ollama, the reserve on llama-server
# --------------------------------------------------------------------------- #

def _doctor_services(**kwargs):
    services, _queue = _setup(**kwargs)
    services.settings.ollama = SimpleNamespace(default_model=CODER, num_ctx=16384)
    return services


def test_on_ollama_the_row_states_the_doubled_kv_cache():
    services = _doctor_services(planner=Planner(free_mb=500))
    found = asyncio.run(parallel_slot.lane_estimate(services))
    assert found.server == "ollama" and found.slots == 2 and not found.unified
    assert found.extra_kv_bytes == PER_TOKEN * 32768 == 3 * GB         # one more full num_ctx: the KV doubled
    assert found.fits is True                                         # 3 GB weights here + 2 x 3 GB <= 0.5 + 18 GB held
    row = asyncio.run(doctor_capabilities.light_lane_check(services))
    assert row["id"] == "light_lane" and row["title"] == "Light lane" and row["status"] == "ok"
    assert "extra KV 3072 MB" in row["detail"] and "doubles the KV cache" in row["detail"] and "fits: yes" in row["detail"]


def test_the_row_says_no_when_it_does_not_fit_and_off_when_off():
    services = _doctor_services(residency=Residency(loaded=()), planner=Planner(free_mb=500))
    services.models.get = _bigger_model
    found = asyncio.run(parallel_slot.lane_estimate(services))
    assert found.fits is False and found.extra_kv_bytes == PER_TOKEN * 16384     # not loaded: ollama.num_ctx
    assert asyncio.run(doctor_capabilities.light_lane_check(services))["status"] == "warn"
    off = asyncio.run(doctor_capabilities.light_lane_check(_doctor_services(mode="off")))
    assert off["status"] == "info" and off["detail"].startswith("off")


async def _bigger_model(name):
    return SimpleNamespace(name=name, size_bytes=17 * GB, source="ollama")


def test_on_a_unified_llama_server_pool_the_row_counts_only_the_reserve():
    services = _doctor_services(slot_ctx=8192)
    services.settings.llamacpp = _llama()
    services.llamacpp = SimpleNamespace(served_pool=lambda model: None)   # not started yet: from the settings
    found = asyncio.run(parallel_slot.lane_estimate(services))
    assert found.server == "llama-server" and found.unified and found.light_ctx == 8192
    assert found.extra_kv_bytes == PER_TOKEN * 8192                   # a quarter of the doubled cache at 32k
    assert "one unified KV pool" in found.describe()


# --------------------------------------------------------------------------- #
# 4. Cost
# --------------------------------------------------------------------------- #

def test_the_added_admission_cpu_is_small():
    services, queue = _llama_services(KvPool(2, True, 8192))

    async def body():
        await parallel_slot.admit(services, queue, CODER, 4096)
        rounds = 2000
        started = time.process_time()
        for _ in range(rounds):
            await parallel_slot.admit(services, queue, CODER, 4096)
        admit_s = (time.process_time() - started) / rounds
        tools = _tools(*[f"tool_{index}" for index in range(30)], "web_search")
        started = time.process_time()
        for _ in range(rounds):
            parallel_slot.fit_light_tools(CODER, 4096, tools, lambda chosen: 1000 + 200 * len(chosen))
        return admit_s, (time.process_time() - started) / rounds
    admit_s, fit_s = _while_coding(queue, body)
    print(f"admission with a unified pool: {admit_s * 1e6:.1f} us CPU; fit_light_tools (31 tools, trimmed): "
          f"{fit_s * 1e6:.1f} us CPU")
    assert admit_s < 0.002 and fit_s < 0.002
