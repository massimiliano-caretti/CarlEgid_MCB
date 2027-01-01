"""
The GPU lease of the helper workers (engine/llm/residency/helper_gpu.py: Granite-Docling and Parakeet, driven from
threads), as the reranker's llama-server with GPU layers takes part in the GPU coordination:

  - a request on the GPU (its start included) is a shared GPU use taken from the worker's thread: it waits for a
    ComfyUI generation, a generation waits for it; a stopped turn ends the wait; the CPU takes nothing;
  - a worker never starts on the GPU while a fine-tuning run holds a lease, nor ("auto") under a generation: the CPU;
  - on the GPU it is a release hook: a generation stops the idle worker first, the next request starts it again;
  - a chat turn whose model is not whole in VRAM stops the workers on the GPU (chat_priority.make_room), however
    recently used, never one with a request in progress; without an engine nothing is coordinated.

Fake helpers only (the JSON-lines protocol of both workers): no model, no torch, no GPU.
"""

from __future__ import annotations

import asyncio
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant.speech.parakeet_worker import ParakeetWorker
from engine.core.platform import processes
from engine.knowledge.granite_docling import GraniteDoclingWorker
from engine.llm.residency import chat_priority, gpu_coordinator, helper_gpu
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.helper_gpu import HelperLease
from tests.unit.assistant.speech.test_parakeet_stt import FAKE_HELPER, model_folder

GB = 1024 ** 3

GRANITE_HELPER = textwrap.dedent('''
    import json, sys
    device = sys.argv[2]
    print('@@RESULT {"ready": true, "device": "%s"}' % device, flush=True)
    for line in sys.stdin:
        print('@@RESULT {"ok": true, "markdown": "| a | b |"}', flush=True)
''')


@pytest.fixture(autouse=True)
def _no_engine(monkeypatch):
    """Each test binds its own coordinator (or none); no worker is left holding the GPU after it."""
    monkeypatch.setattr(gpu_coordinator, "_ENGINE", None)
    yield
    helper_gpu._HOLDING.clear()


def _parakeet(tmp_path: Path, device: str, free_mb: int | None = 99999) -> ParakeetWorker:
    helper = tmp_path / "fake_parakeet.py"
    helper.write_text(FAKE_HELPER, encoding="utf-8")
    return ParakeetWorker(Path(sys.executable), model_folder(tmp_path), helper=helper, idle_s=0, device=device,
                          free_vram=lambda: free_mb)


def _granite(tmp_path: Path, device: str) -> GraniteDoclingWorker:
    helper = tmp_path / "fake_granite.py"
    helper.write_text(GRANITE_HELPER, encoding="utf-8")
    model = tmp_path / "granite-docling-v2-500m"
    model.mkdir()
    (model / "config.json").write_text("{}")
    worker = GraniteDoclingWorker(Path(sys.executable), model, helper, device=device, idle_s=0)
    worker._missing = ""                                       # skip the import check
    return worker


# --------------------------------------------------------------------------- the lease itself

def test_without_an_engine_nothing_is_coordinated():
    lease = HelperLease("test worker", lambda: 0)
    assert helper_gpu.refused("auto") == helper_gpu.refused("cuda") == ""
    with lease.use("cuda"):                                    # no coordinator to wait for
        pass
    lease.holding(True)
    assert helper_gpu.holding() == []


def test_a_gpu_request_waits_for_a_generation_and_holds_the_next_one_back():
    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        lease, order = HelperLease("test worker", lambda: 0), []

        def request(name: str, seconds: float = 0.0) -> None:
            with lease.use("cuda"):
                order.append(f"{name} in")
                time.sleep(seconds)
                order.append(f"{name} out")

        async with gpu.exclusive():                            # a ComfyUI generation holds the GPU
            waiting = asyncio.create_task(asyncio.to_thread(request, "page"))
            await asyncio.to_thread(lease_on_cpu, lease)       # the CPU takes nothing: never held back
            await asyncio.sleep(0.4)
            assert order == []                                 # nothing loaded or read under it
            order.append("generation out")
        await waiting
        assert order == ["generation out", "page in", "page out"]
        assert gpu.requests_in_progress == 0                   # the shared use was given back
        order.clear()
        long = asyncio.create_task(asyncio.to_thread(request, "page", 0.5))
        await asyncio.to_thread(lambda: wait_for(lambda: order == ["page in"]))
        async with gpu.exclusive():                            # the next generation waits for the page
            order.append("generation in")
        await long
        assert order == ["page in", "page out", "generation in"]

    asyncio.run(scenario())


def lease_on_cpu(lease: HelperLease) -> None:
    with lease.use("cpu"):
        pass


def wait_for(predicate, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_a_stopped_turn_ends_the_wait_for_the_gpu():
    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        lease, scope, seen = HelperLease("test worker", lambda: 0), processes.ProcessScope(), {}

        def request() -> None:
            with scope:
                try:
                    with lease.use("cuda"):
                        seen["read"] = True
                except processes.ProcessCancelled:
                    seen["stopped"] = time.monotonic()

        async with gpu.exclusive():
            thread = asyncio.create_task(asyncio.to_thread(request))
            await asyncio.sleep(0.3)
            stopped_at = time.monotonic()
            scope.kill_all()                                   # Stop pressed while the page waits for the GPU
            await asyncio.wait_for(thread, 5)
        assert "read" not in seen and seen["stopped"] - stopped_at < 2
        await asyncio.sleep(0.05)
        assert gpu.requests_in_progress == 0                   # no shared use left behind

    asyncio.run(scenario())


def test_what_refuses_the_gpu_to_a_worker_about_to_start():
    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        assert helper_gpu.refused("auto") == ""
        async with gpu.preemptible("fine-tuning run", 1.0):
            assert "fine-tuning run" in helper_gpu.refused("auto")
            assert "fine-tuning run" in helper_gpu.refused("cuda")      # hours: never waited for
            assert helper_gpu.refused("cpu") == ""
        waiting = asyncio.Event()

        async def generation():
            async with gpu.exclusive():
                waiting.set()
                await asyncio.sleep(0.2)

        task = asyncio.create_task(generation())
        await waiting.wait()
        assert "generation" in helper_gpu.refused("auto")
        assert helper_gpu.refused("cuda") == ""               # "cuda" waits for it (a shared use) instead
        await task

    asyncio.run(scenario())


def test_on_the_gpu_a_worker_is_a_release_hook_and_a_chat_turn_frees_it_when_idle():
    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        released: list[str] = []

        def release() -> int:
            released.append(threading.current_thread().name)
            lease.holding(False)
            return 1

        lease = HelperLease("test worker", release)
        await asyncio.to_thread(lease.holding, True)           # started on the GPU (from its thread)
        await asyncio.sleep(0.05)
        assert helper_gpu.holding() == ["test worker"] and len(gpu._release_hooks) == 1
        async with gpu.exclusive():                            # a generation stops it first, in a thread
            assert len(released) == 1 and released[0] != threading.current_thread().name
        await asyncio.sleep(0.05)
        assert helper_gpu.holding() == [] and gpu._release_hooks == []
        await asyncio.to_thread(lease.holding, True)
        lease.last_used = time.monotonic()
        assert await helper_gpu.release_idle(60) == []         # just used: it stays
        lease.last_used -= 120
        assert await helper_gpu.release_idle(60) == ["test worker"] and len(released) == 2

    asyncio.run(scenario())


# --------------------------------------------------------------------------- the workers

@pytest.mark.parametrize("make", [_parakeet, _granite])
def test_auto_starts_a_worker_on_the_cpu_while_the_gpu_is_taken(tmp_path, monkeypatch, make):
    from engine.knowledge import granite_docling

    monkeypatch.setattr(granite_docling, "gpu_free_mb", lambda: 99999)    # never this computer's GPU

    def start(worker) -> str:
        if isinstance(worker, ParakeetWorker):
            assert worker.warm()
        else:
            worker.page_markdown(tmp_path / "page.png")
        device = worker.device                                 # the fake helpers echo the device they were given
        worker.stop()
        return device

    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        async with gpu.preemptible("fine-tuning run", 1.0):
            assert await asyncio.to_thread(start, make(tmp_path / "a", "auto")) == "cpu"
            assert await asyncio.to_thread(start, make(tmp_path / "b", "cuda")) == "cpu"
        busy, done = asyncio.Event(), asyncio.Event()

        async def generation():
            async with gpu.exclusive():
                busy.set()
                await done.wait()

        task = asyncio.create_task(generation())
        await busy.wait()
        assert await asyncio.to_thread(start, make(tmp_path / "c", "auto")) == "cpu"     # at once, not after it
        assert not task.done()
        done.set()
        await task
        assert await asyncio.to_thread(start, make(tmp_path / "d", "auto")) == "cuda"    # the GPU is free again

    for folder in "abcd":
        (tmp_path / folder).mkdir()
    asyncio.run(scenario())


@pytest.mark.parametrize("make", [_parakeet, _granite])
def test_a_generation_stops_the_worker_idle_on_the_gpu_first(tmp_path, make):
    worker = make(tmp_path, "cuda")

    def request() -> None:
        if isinstance(worker, ParakeetWorker):
            worker.transcribe(np.zeros(1600, dtype=np.float32))
        else:
            worker.page_markdown(tmp_path / "page.png")

    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        await asyncio.to_thread(request)
        await asyncio.sleep(0.05)
        assert worker.running and worker.device == "cuda" and len(gpu._release_hooks) == 1
        async with gpu.exclusive():
            assert not worker.running                          # its VRAM given back before the generation runs
        await asyncio.sleep(0.05)
        assert gpu._release_hooks == []
        await asyncio.to_thread(request)                       # the next request starts it again
        assert worker.running and worker.device == "cuda"

    try:
        asyncio.run(scenario())
    finally:
        worker.stop()


def test_a_request_in_progress_is_never_stopped_for_the_gpu(tmp_path):
    worker = _parakeet(tmp_path, "cpu")
    try:
        assert worker.warm() and worker.running
        worker._in_use = True                                  # a transcription is being read
        assert worker.yield_gpu() == 0 and worker.running
        worker._in_use = False
        assert worker.yield_gpu() == 1 and not worker.running
    finally:
        worker.stop()


class FakeOllama:
    def __init__(self, size: int, in_vram: int):
        self.models = [{"name": "chat:4b", "size": size, "size_vram": in_vram}]

    async def loaded_models(self, max_age=0):
        return self.models


async def room(services) -> list[str]:
    from engine.llm.residency.gpu_memory import GpuMemory

    async def no_gpu_information():                                       # never this computer's nvidia-smi
        return GpuMemory(total_mb=0, used_mb=0, free_mb=0, available=False)
    return await chat_priority.make_room(services, "chat:4b", gpu_probe=no_gpu_information)


def test_a_chat_turn_whose_model_is_not_whole_stops_the_idle_gpu_workers(tmp_path):
    worker = _parakeet(tmp_path, "cuda")

    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        assert await asyncio.to_thread(worker.warm)
        services = SimpleNamespace(settings=SimpleNamespace(performance=SimpleNamespace(chat_gpu_priority=True)),
                                   llamacpp=None, ollama=FakeOllama(4 * GB, 4 * GB))
        worker._lease.last_used -= chat_priority.IDLE_S + 1
        assert await room(services) == [] and worker.running                   # the chat model whole: it stays
        services.ollama = FakeOllama(4 * GB, 1 * GB)                           # split
        worker._in_use = True                                                  # a transcription is being read
        assert await room(services) == [] and worker.running                   # never cut
        worker._in_use = False
        worker._lease.last_used = time.monotonic()                             # used a moment ago (found live
        assert await room(services) == ["stopped Parakeet speech worker"]      # 2026-12-22): it goes all the same
        assert not worker.running and helper_gpu.holding() == []

    try:
        asyncio.run(scenario())
    finally:
        worker.stop()
