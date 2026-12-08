"""
The start of the reranker's llama-server (engine/knowledge/reranker_server.py), with fakes only:

  - with GPU layers (knowledge.reranker_gpu_layers != 0) the server is never started while a ComfyUI generation
    holds the GPU (it would load its model into the VRAM under the generation), and a rerank that waited for the
    generation asks a running server, not the one the generation stopped;
  - a rerank stopped while the program is being started leaves no llama-server behind (it runs in its own session:
    nothing else would ever stop it).
"""

from __future__ import annotations

import asyncio
import threading

from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.unit.knowledge.test_reranker_llamacpp import fake_server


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
