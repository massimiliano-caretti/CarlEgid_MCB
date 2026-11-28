"""
The engine's preemptible GPU lease of a fine-tuning run (GpuCoordinator.preemptible, lease_keeper.LeaseKeeper,
chat_priority.yield_background): chat requests run beside it, a turn whose model is not in VRAM makes the FAKE run
checkpoint and pause and it resumes when the turn is over, the owner-away gate, generations preempt too, the self's
GPU activities wait while a lease is held. Fake processes and a fake residency; nothing on the GPU.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training.lease_keeper import LeaseKeeper, chat_room_mb
from engine.domains.science.mlresearch.training.supervisor import Probes, Supervisor
from engine.llm.residency.gpu_coordinator import GpuCoordinator

from tests.unit.domains.science.mlresearch.training.test_supervisor import (final, launcher, make_run, reference,
                                                                            status, step)


class Residency:
    def __init__(self, idle: bool = True):
        self.idle = idle

    def is_idle(self) -> bool:
        return self.idle


def services(gpu: GpuCoordinator, residency: Residency, loaded: list[dict] | None = None):
    async def loaded_models(max_age=None):
        return loaded or []

    return SimpleNamespace(ollama=SimpleNamespace(gpu=gpu, loaded_models=loaded_models), residency=residency,
                           settings=SimpleNamespace(mlresearch=SimpleNamespace(training_yield_to_chat=True)))


async def until(condition, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.01)


# --------------------------------------------------------------------------- #
# The coordinator's lease
# --------------------------------------------------------------------------- #

def test_a_lease_blocks_no_chat_request_and_a_preemption_waits_for_the_holder():
    async def scenario():
        gpu = GpuCoordinator()
        async with gpu.preemptible("job", wait_s=5) as lease:
            assert gpu.background_holders == ["job"] and not gpu.generation_busy
            async with gpu.shared():                         # the chat requests are not held back
                assert gpu.requests_in_progress == 1
            assert await gpu.preempt_background("nothing held") is True     # not holding yet: at once
            lease.resume()
            lease.holding(True)
            waiting = asyncio.create_task(gpu.preempt_background("a turn"))
            await asyncio.sleep(0.05)
            assert not waiting.done() and lease.requested and lease.reason == "a turn"
            lease.holding(False)                             # the job checkpointed and paused
            assert await waiting is True
        assert gpu.background_holders == []

    asyncio.run(scenario())


def test_a_holder_that_never_gives_way_costs_the_turn_only_its_wait():
    async def scenario():
        gpu = GpuCoordinator()
        async with gpu.preemptible("stuck", wait_s=0.1) as lease:
            lease.holding(True)
            started = time.monotonic()
            assert await gpu.preempt_background("a turn") is False
            assert time.monotonic() - started < 1.0

    asyncio.run(scenario())


def test_a_generation_preempts_the_lease_first():
    async def scenario():
        gpu = GpuCoordinator()
        async with gpu.preemptible("job", wait_s=5) as lease:
            lease.holding(True)
            order = []

            async def generation():
                async with gpu.exclusive():
                    order.append("generation")

            task = asyncio.create_task(generation())
            await asyncio.sleep(0.05)
            assert lease.requested and order == []
            lease.holding(False)
            await task
            assert order == ["generation"]

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# A turn at its start (chat_priority.yield_background)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("loaded, asked", [
    ([], True),                                                                 # not loaded: needs the VRAM
    ([{"name": "qwen3:8b", "size": 100, "size_vram": 50}], True),               # split
    ([{"name": "qwen3:8b", "size": 100, "size_vram": 100}], False),             # whole in VRAM: runs beside it
])
def test_a_turn_asks_for_the_vram_only_when_its_model_is_not_whole_in_it(loaded, asked):
    from engine.llm.residency.chat_priority import yield_background

    async def scenario():
        gpu = GpuCoordinator()
        async with gpu.preemptible("job", wait_s=1) as lease:
            assert await yield_background(services(gpu, Residency(), loaded), "qwen3:8b") is asked
            assert lease.requested is asked

    asyncio.run(scenario())


def test_without_a_lease_or_with_the_setting_off_a_turn_asks_nothing():
    from engine.llm.residency.chat_priority import yield_background

    async def scenario():
        gpu = GpuCoordinator()
        assert await yield_background(services(gpu, Residency()), "m") is False
        async with gpu.preemptible("job", wait_s=1) as lease:
            off = services(gpu, Residency())
            off.settings.mlresearch.training_yield_to_chat = False
            assert await yield_background(off, "m") is False and not lease.requested

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# The keeper with a fake run
# --------------------------------------------------------------------------- #

def test_a_turn_pauses_the_fake_run_through_the_lease_and_it_resumes_after_the_turn(tmp_path):
    run_dir = make_run(tmp_path, steps=30, delay=0.05)
    launched: list = []
    run = Supervisor(run_dir, files.read_json(run_dir / files.PLAN), launcher(run_dir, launched),
                     Probes(heat=lambda: None, vram_free_mb=lambda: None))

    async def scenario():
        gpu, residency = GpuCoordinator(), Residency(idle=True)
        engine = services(gpu, residency)
        supervised = asyncio.create_task(asyncio.to_thread(run.run))
        keeper = LeaseKeeper(engine, run_dir, lambda: not supervised.done(), only_when_away=False, wait_s=20,
                             poll_s=0.02)
        keeping = asyncio.create_task(keeper.run())
        await until(lambda: step(run_dir) >= 4)
        residency.idle = False                               # the owner's turn starts
        asked_at = step(run_dir)
        assert await gpu.preempt_background("a chat turn needs the VRAM for qwen3:8b") is True
        assert not status(run_dir)["holds_gpu"] and status(run_dir)["status"] == files.PAUSED
        paused_at = step(run_dir)
        assert paused_at <= asked_at + 3                     # keeper poll + supervisor poll + the step in progress
        async with gpu.shared():                             # the turn's requests run
            await asyncio.sleep(0.2)
        assert step(run_dir) == paused_at
        residency.idle = True                                # the turn is over
        code = await supervised
        await keeping
        return code, paused_at

    code, paused_at = asyncio.run(scenario())
    assert code == files.EXIT_DONE and launched[1].name == f"checkpoint-{paused_at}"
    assert final(run_dir)["weight"] == pytest.approx(reference(30))


def test_the_keeper_waits_for_the_owner_to_be_away_before_a_start(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    now = [0.0]
    residency = Residency(idle=True)
    keeper = LeaseKeeper(services(GpuCoordinator(), residency), run_dir, lambda: True, only_when_away=True,
                         away_after_s=600, clock=lambda: now[0])
    lease = SimpleNamespace(requested=False, holding=lambda value: None)
    keeper.tick(lease, None)
    assert files.read_json(run_dir / files.LEASE)["state"] == files.PAUSE
    now[0] = 599
    keeper.tick(lease, None)
    assert "waiting for the owner to be away" in files.read_json(run_dir / files.LEASE)["reason"]
    residency.idle = False                                   # a turn: the quiet time starts again
    now[0] = 650
    keeper.tick(lease, None)
    residency.idle = True
    now[0] = 700
    keeper.tick(lease, None)
    assert files.read_json(run_dir / files.LEASE)["state"] == files.PAUSE
    now[0] = 1301
    keeper.tick(lease, None)
    assert files.read_json(run_dir / files.LEASE)["state"] == files.GO
    residency.idle = False                                   # once running, a turn alone pauses nothing
    keeper.tick(lease, None)
    assert files.read_json(run_dir / files.LEASE)["state"] == files.GO
    files.write_json(run_dir / files.RUN, {"status": files.FINISHED})
    assert keeper.tick(lease, None) is False                 # the run is over: the lease is released


def test_the_chat_model_keeps_its_room_at_the_start():
    async def scenario():
        model = SimpleNamespace(size_bytes=4 * 1024 ** 3)

        async def get(name):
            return model

        async def nothing():
            return None

        engine = SimpleNamespace(settings=SimpleNamespace(ollama=SimpleNamespace(default_model="qwen3:8b")),
                                 residency=SimpleNamespace(resident_model=nothing), models=SimpleNamespace(get=get))
        name, room = await chat_room_mb(engine)
        assert name == "qwen3:8b" and room > 4096

        async def resident():
            return SimpleNamespace(name="qwen3:8b")

        engine.residency = SimpleNamespace(resident_model=resident)
        assert await chat_room_mb(engine) == ("qwen3:8b", 0.0)

    asyncio.run(scenario())
