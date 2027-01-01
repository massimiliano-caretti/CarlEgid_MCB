"""
The start of the reranker's llama-server (engine/knowledge/reranker_server.py), with fakes only:

  - with GPU layers (knowledge.reranker_gpu_layers != 0) the server is never started while a ComfyUI generation
    holds the GPU (it would load its model into the VRAM under the generation), and a rerank that waited for the
    generation asks a running server, not the one the generation stopped;
  - a rerank stopped while the program is being started leaves no llama-server behind (it runs in its own session:
    nothing else would ever stop it);
  - the first search waits for a slow start at most the request's limit (3x knowledge.reranker_budget_s, 15 s at
    least): it keeps the fused order, as without a reranker, and the server goes on starting for the next search; a
    start that fails meanwhile is reported by the next search, the engine's stop ends a start in progress.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from engine.knowledge.reranker import LLAMACPP, Reranker
from engine.knowledge.reranker_server import RerankNotReady
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.unit.knowledge.test_reranker_llamacpp import Ollama, fake_server, llama_config


def test_with_gpu_layers_the_server_never_starts_under_a_generation(tmp_path):
    async def scenario():
        gpu = GpuCoordinator()
        server, processes, posts, _ = fake_server(tmp_path, gpu_layers=-1, gpu=gpu)
        async with gpu.exclusive():                        # a ComfyUI generation holds the whole GPU
            search = asyncio.create_task(server.rerank("q", ["a", "b"]))
            await asyncio.sleep(0.3)
            assert processes == [] and posts == []         # nothing loaded into the VRAM under it
        assert await search == [0.0, 1.0]
        assert len(processes) == 1 and processes[0].alive and len(posts) == 1
        async with gpu.exclusive():                        # the next generation stops the server (release hook) ...
            assert processes[0].stopped
            waiting = asyncio.create_task(server.rerank("q", ["a", "b", "c"]))
            await asyncio.sleep(0.3)
            assert len(processes) == 1 and len(posts) == 1     # ... and the rerank waits for it, starting nothing
        assert await waiting == [0.0, 1.0, 2.0]
        assert len(processes) == 2 and processes[1].alive  # asked on a server started after the generation
        await server.shutdown()

    asyncio.run(scenario())


def test_on_the_cpu_a_generation_does_not_hold_the_rerank_back(tmp_path):
    async def scenario():
        gpu = GpuCoordinator()
        server, processes, _, _ = fake_server(tmp_path, gpu=gpu)       # reranker_gpu_layers 0: no GPU use at all
        async with gpu.exclusive():
            assert await asyncio.wait_for(server.rerank("q", ["a", "b"]), 5) == [0.0, 1.0]
            assert processes[0].alive
        assert processes[0].alive                          # and the generation never stops it
        await server.shutdown()

    asyncio.run(scenario())


def test_a_rerank_stopped_while_the_server_starts_leaves_no_program(tmp_path):
    async def scenario():
        server, processes, _, _ = fake_server(tmp_path)
        starting, go_on = threading.Event(), threading.Event()

        def slow_start(process):
            def start():
                starting.set()
                go_on.wait(10)                             # the program is being started (a thread: Popen)
                process.started = True
            return start

        factory = server._process_factory

        def slow_factory(*args):
            process = factory(*args)
            process.start = slow_start(process)
            return process

        server._process_factory = slow_factory
        search = asyncio.create_task(server.rerank("q", ["a", "b"]))
        assert await asyncio.to_thread(starting.wait, 10)  # inside the start
        search.cancel()
        await asyncio.sleep(0.05)                          # the rerank has been told to stop
        go_on.set()                                        # ... and the thread starts the program all the same
        await asyncio.wait({search}, timeout=10)
        assert search.cancelled()
        await asyncio.sleep(0.05)
        assert len(processes) == 1 and processes[0].started
        assert processes[0].stopped and not server.running     # stopped: nothing is left running

    asyncio.run(scenario())


def slow_start(server, ready: asyncio.Event, fail: bool = False) -> None:
    """The model loads until `ready` is set (a cold disk, a busy CPU); then it fails when `fail`."""
    factory = server._process_factory

    def slow_factory(*args):
        process = factory(*args)

        async def wait_ready(timeout_s):
            await ready.wait()
            if fail:
                raise RuntimeError("exited at startup")
        process.wait_ready = wait_ready
        return process

    server._process_factory = slow_factory


def test_the_first_search_waits_for_a_slow_start_at_most_the_request_limit(tmp_path):
    async def scenario():
        server, processes, posts, _ = fake_server(tmp_path)
        server.config.timeout_s = 0.3                      # the request's limit (3x the budget, 15 s at least)
        ready = asyncio.Event()
        slow_start(server, ready)
        started = time.monotonic()
        with pytest.raises(RerankNotReady):
            await server.rerank("q", ["a", "b"])
        assert time.monotonic() - started < 5 and posts == []       # bounded, and no request
        with pytest.raises(RerankNotReady):                # the next search joins the same start
            await server.rerank("q", ["a"])
        assert len(processes) == 1 and not processes[0].stopped    # still starting, in the background
        ready.set()                                        # the model is loaded
        await asyncio.sleep(0.05)
        assert server.running
        assert await server.rerank("q", ["a", "b"]) == [0.0, 1.0] and len(processes) == 1
        await server.shutdown()

    asyncio.run(scenario())


def test_the_search_keeps_the_fused_order_while_the_server_starts(tmp_path):
    async def scenario():
        server, processes, _, _ = fake_server(tmp_path)
        server.config.timeout_s = 0.3
        ready = asyncio.Event()
        slow_start(server, ready)

        def factory(gguf, config, gpu):
            server.gguf = gguf
            return server

        reranker = Reranker("llamacpp", client=Ollama(), llama=llama_config(tmp_path), server_factory=factory)
        candidates = [("a", "first"), ("b", "second")]
        assert await reranker.rerank("q", candidates) is None      # the fused order, as without a reranker
        assert not reranker._failed and (await reranker.status()).backend == LLAMACPP   # not a failure
        assert not processes[0].stopped
        ready.set()
        await asyncio.sleep(0.05)
        assert await reranker.rerank("q", candidates) == ["b", "a"]   # the next search reranks
        await reranker.shutdown()

    asyncio.run(scenario())


def test_a_start_that_fails_after_its_search_gave_up_is_reported_by_the_next_search(tmp_path):
    async def scenario():
        server, processes, _, _ = fake_server(tmp_path)
        server.config.timeout_s = 0.2
        ready = asyncio.Event()
        slow_start(server, ready, fail=True)
        with pytest.raises(RerankNotReady):
            await server.rerank("q", ["a", "b"])
        ready.set()
        await asyncio.sleep(0.05)
        assert processes[0].stopped and not server.running             # nothing left running
        with pytest.raises(RuntimeError, match="exited at startup"):    # the next search says it (the cooldown)
            await server.rerank("q", ["a", "b"])
        assert len(processes) == 1                                     # and starts nothing

    asyncio.run(scenario())


def test_a_stopped_search_ends_the_start_only_when_no_other_search_waits(tmp_path):
    async def scenario():
        server, processes, _, _ = fake_server(tmp_path)        # 15 s to wait: the searches are still waiting
        ready = asyncio.Event()
        slow_start(server, ready)
        first = asyncio.create_task(server.rerank("q", ["a"]))
        second = asyncio.create_task(server.rerank("q", ["a", "b"]))
        await asyncio.sleep(0.1)
        first.cancel()                                     # Stop in one chat: the other search still waits
        await asyncio.wait({first})
        assert first.cancelled() and not processes[0].stopped
        ready.set()
        assert await asyncio.wait_for(second, 5) == [0.0, 1.0] and len(processes) == 1
        await server.shutdown()

    asyncio.run(scenario())


def test_the_engine_stop_ends_a_start_in_the_background(tmp_path):
    async def scenario():
        server, processes, _, _ = fake_server(tmp_path)
        server.config.timeout_s = 0.2
        slow_start(server, asyncio.Event())                # never ready
        with pytest.raises(RerankNotReady):
            await server.rerank("q", ["a"])
        await asyncio.wait_for(server.shutdown(), 5)
        assert processes[0].stopped and not server.running and server._starting.done()

    asyncio.run(scenario())
