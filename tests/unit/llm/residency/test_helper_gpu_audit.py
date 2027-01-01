"""
The GPU helpers' audit of 2026-12-22 (docs/research/2026-12-22-gpu-helpers-audit.md): the last helpers brought into
the rule of engine/llm/residency/helper_gpu.py (the chat model first, never pushed off the GPU).

  - a shared GPU use is re-entrant within one flow (gpu_coordinator.holds_shared): the /v1 audio endpoint's slot
    around a recognizer that takes its own use never deadlocks behind a queued generation; a task that outlives the
    outer use is still counted;
  - the reranker's llama-server with GPU layers asked keeps its own generation hook and is also stopped by the chat
    model's releases (helper_gpu.give_way), never during a request;
  - Granite-Docling on the GPU: the helper gets its CUDA budget (CARLEGID_GPU_BUDGET_MB), a start out of it starts
    again on the CPU, room is asked for budget + CUDA context, on the GPU it stops after its own idle time;
  - the Granite-Docling helper caps the CUDA allocator before the model loads and gives the cache back after every
    page, a page out of memory answers out_of_memory.

Fake helpers, fake torch and transformers, fake processes: no model, no GPU.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import textwrap
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.knowledge.granite_docling import CUDA_CONTEXT_MB, GPU_BUDGET_MB, GraniteDoclingWorker
from engine.llm.residency import gpu_coordinator, helper_gpu
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.helper_gpu import HelperLease
from engine.sandbox.helpers import granite_docling as granite_helper
from tests.unit.knowledge.test_reranker_llamacpp import fake_server

GB = 1024 ** 3


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(gpu_coordinator, "_ENGINE", None)
    yield
    helper_gpu._HOLDING.clear()


async def _engine() -> GpuCoordinator:
    gpu = GpuCoordinator()
    gpu.bind(asyncio.get_running_loop())
    return gpu


# --------------------------------------------------------------------------- re-entrant shared use

def test_a_shared_use_inside_another_of_the_same_flow_never_waits_behind_a_queued_generation():
    lease = HelperLease("test recognizer", lambda: 0)

    def recognizer() -> str:                                  # a worker's thread, as asyncio.to_thread runs it
        with lease.use("cuda"):
            return "read"

    async def scenario():
        gpu = await _engine()
        entered = asyncio.Event()

        async def generation():
            async with gpu.exclusive():
                entered.set()

        async with gpu.shared():                               # the /v1 audio endpoint's slot
            queued = asyncio.ensure_future(generation())
            await asyncio.sleep(0.05)
            assert gpu._exclusive_waiting == 1
            assert await asyncio.wait_for(asyncio.to_thread(recognizer), 2) == "read"     # no deadlock
            async with gpu.shared():                           # nested on the loop itself: no wait either
                assert gpu.requests_in_progress == 2
            assert not entered.is_set()
        await asyncio.wait_for(queued, 2)                      # the generation runs once the outer use ends
        assert gpu.requests_in_progress == 0
        assert not gpu_coordinator.holds_shared(gpu)

    asyncio.run(scenario())


def test_a_task_made_inside_a_shared_use_is_counted_and_waits_as_usual_once_it_ended():
    async def scenario():
        gpu = await _engine()
        go_on, inner_done = asyncio.Event(), asyncio.Event()

        async def outliving():
            async with gpu.shared():                           # made inside: counted, no wait
                await go_on.wait()
            inner_done.set()

        async with gpu.shared():
            task = asyncio.create_task(outliving())
            await asyncio.sleep(0.02)
            assert gpu.requests_in_progress == 2
        assert gpu.requests_in_progress == 1                   # the outer use ended, the task still runs
        entered = asyncio.Event()

        async def generation():
            async with gpu.exclusive():
                entered.set()

        queued = asyncio.ensure_future(generation())
        await asyncio.sleep(0.05)
        assert not entered.is_set()                            # the generation waits for the task's use
        go_on.set()
        await asyncio.wait_for(queued, 2)
        await task

        release_late = asyncio.Event()

        async def late_use():                                  # made inside, its use only after the outer ended
            await release_late.wait()
            async with gpu.shared():
                return "after"

        async with gpu.shared():
            late = asyncio.create_task(late_use())
        blocked, finish = asyncio.Event(), asyncio.Event()

        async def long_generation():
            async with gpu.exclusive():
                blocked.set()
                await finish.wait()

        generation_task = asyncio.ensure_future(long_generation())
        await blocked.wait()
        release_late.set()
        await asyncio.sleep(0.05)
        assert not late.done()                                 # no live outer use: it waits for the generation
        finish.set()
        await generation_task
        assert await asyncio.wait_for(late, 2) == "after"

    asyncio.run(scenario())


# --------------------------------------------------------------------------- the lease without its generation hook

def test_a_lease_without_its_generation_hook_is_still_released_for_the_chat_model():
    released = []
    lease = HelperLease("own hook", lambda: released.append(1) or 1)

    async def scenario():
        gpu = await _engine()
        lease.holding(True, generation_hook=False)
        await asyncio.sleep(0.02)
        assert gpu._release_hooks == [] and helper_gpu.holding() == ["own hook"]
        assert await helper_gpu.give_way("qwen3.5:4b", "test") == ["own hook"] and released == [1]
        lease.holding(False)
        await asyncio.sleep(0.02)
        assert helper_gpu.holding() == [] and gpu._release_hooks == []

    asyncio.run(scenario())


# --------------------------------------------------------------------------- the reranker's llama-server

def test_the_reranker_server_with_gpu_layers_gives_way_to_the_chat_model_never_during_a_request(tmp_path):
    async def scenario():
        gpu = await _engine()
        server, processes, _, _ = fake_server(tmp_path, gpu_layers=-1, gpu=gpu)
        await server.rerank("q", ["a", "b"])
        await asyncio.sleep(0.02)
        assert gpu._release_hooks == [server.stop]             # its own generation hook, as before
        assert helper_gpu.holding() == ["reranker llama-server"]
        server._active = 1                                     # a request in progress: kept
        assert await helper_gpu.give_way("qwen3.5:4b", "test") == [] and not processes[0].stopped
        server._active = 0
        assert await helper_gpu.give_way("qwen3.5:4b", "test") == ["reranker llama-server"]
        assert processes[0].stopped and helper_gpu.holding() == [] and gpu._release_hooks == []
        await server.rerank("q", ["a"])                        # the next search starts it again
        assert len(processes) == 2 and helper_gpu.holding() == ["reranker llama-server"]
        await server.shutdown()
        cpu_server, _, _, _ = fake_server(tmp_path, gpu=gpu)
        await cpu_server.rerank("q", ["a"])
        assert helper_gpu.holding() == [] and cpu_server._lease is None     # on the CPU: nothing

    asyncio.run(scenario())


# --------------------------------------------------------------------------- Granite-Docling, engine side

GRANITE_BUDGET_HELPER = textwrap.dedent('''
    import json, os, sys
    device = sys.argv[2]
    budget = os.environ.get("CARLEGID_GPU_BUDGET_MB", "")
    if device == "cuda" and float(budget or 0) < 1000:
        print('@@RESULT {"ready": false, "error": "OutOfMemoryError: CUDA out of memory", "out_of_memory": true}',
              flush=True)
        sys.exit(0)
    print("@@RESULT " + json.dumps({"ready": True, "device": device}), flush=True)
    for line in sys.stdin:
        print("@@RESULT " + json.dumps({"ok": True, "markdown": device + ":" + budget}), flush=True)
''')


def _granite(tmp_path: Path, device: str, **options) -> GraniteDoclingWorker:
    helper = tmp_path / "fake_granite.py"
    helper.write_text(GRANITE_BUDGET_HELPER, encoding="utf-8")
    model = tmp_path / "granite-docling-v2-500m"
    model.mkdir(exist_ok=True)
    (model / "config.json").write_text("{}")
    worker = GraniteDoclingWorker(Path(sys.executable), model, helper, device=device, **options)
    worker._missing = ""                                       # skip the import check
    return worker


def test_granite_on_the_gpu_gets_its_budget_and_out_of_it_starts_on_the_cpu(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_GPU_BUDGET_MB", raising=False)
    worker = _granite(tmp_path, "cuda", idle_s=0)
    try:
        assert worker.page_markdown(tmp_path / "page.png") == f"cuda:{int(GPU_BUDGET_MB)}"
    finally:
        worker.stop()
    small = _granite(tmp_path, "cuda", idle_s=0, gpu_budget_mb=500)
    try:
        assert small.page_markdown(tmp_path / "page.png") == "cpu:" and small.device == "cpu"
    finally:
        small.stop()


def test_granite_asks_room_for_its_budget_and_the_cuda_context_and_stops_sooner_on_the_gpu(tmp_path):
    asked = []
    worker = _granite(tmp_path, "auto", idle_s=300, gpu_budget_mb=1800, gpu_idle_s=45)
    assert worker._start_device(lambda setting: "", lambda need: asked.append(need) or "") == "cuda"
    assert asked == [1800 + CUDA_CONTEXT_MB] and worker.gpu_need_mb == 2300
    assert worker._start_device(lambda setting: "", lambda need: "the chat model's plan") == "cpu"
    worker.device = "cuda"
    assert worker._idle_limit() == 45
    worker.device = "cpu"
    assert worker._idle_limit() == 300
    assert _granite(tmp_path, "auto").gpu_need_mb == 3000          # the defaults: GPU_MIN_FREE_MB as before


def test_the_granite_settings_reach_the_shared_worker(tmp_path, monkeypatch):
    from engine.core.settings import KnowledgeSettings
    from engine.knowledge import granite_docling

    monkeypatch.setattr(granite_docling, "_WORKERS", {})
    knowledge = KnowledgeSettings(granite_docling_gpu_budget_mb=1700, granite_docling_gpu_idle_s=30,
                                  granite_docling_python=sys.executable, granite_docling_model=str(tmp_path))
    monkeypatch.setattr(GraniteDoclingWorker, "missing", lambda self: "")
    worker = granite_docling.worker_for(SimpleNamespace(knowledge=knowledge))
    assert worker.gpu_budget_mb == 1700 and worker._gpu_idle_s == 30
    defaults = KnowledgeSettings()
    assert (defaults.granite_docling_gpu_budget_mb, defaults.granite_docling_gpu_idle_s) == \
        (GPU_BUDGET_MB, granite_docling.GPU_IDLE_S)


# --------------------------------------------------------------------------- Granite-Docling, the helper

class FakeCuda:
    def __init__(self, events: list):
        self.events = events

    def is_available(self):
        return True

    def get_device_properties(self, index):
        return SimpleNamespace(total_memory=8 * GB)

    def set_per_process_memory_fraction(self, fraction, device):
        self.events.append(("cap", round(fraction, 4)))

    def empty_cache(self):
        self.events.append("emptied")


def _fake_libraries(monkeypatch, events: list, load_error: Exception | None = None):
    torch = SimpleNamespace(cuda=FakeCuda(events), bfloat16="bf16", float32="f32", set_num_threads=lambda n: None,
                            inference_mode=lambda: threading.Lock())

    class Model:
        @staticmethod
        def from_pretrained(folder, dtype):
            events.append(("load", dtype))
            if load_error is not None:
                raise load_error
            return SimpleNamespace(to=lambda device: SimpleNamespace(eval=lambda: SimpleNamespace(device=device)))

    processor = SimpleNamespace(tokenizer=SimpleNamespace(eos_token="</s>"))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "PIL", SimpleNamespace(Image=SimpleNamespace(open=_out_of_memory)))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoModelForImageTextToText=Model,
        AutoProcessor=SimpleNamespace(from_pretrained=lambda folder: processor)))


def _out_of_memory(path):
    raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")


def _serve(monkeypatch, pages: int) -> list[dict]:
    answers = io.StringIO()
    monkeypatch.setattr(granite_helper, "RESULTS", answers)
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps({"image": "p.png"}) + "\n" for _ in range(pages))))
    granite_helper.serve("cuda", "/models/granite", 256)
    return [json.loads(line[len("@@RESULT "):]) for line in answers.getvalue().splitlines() if line.startswith("@@")]


def test_the_granite_helper_caps_cuda_before_the_model_and_gives_the_cache_back_after_every_page(monkeypatch):
    events: list = []
    _fake_libraries(monkeypatch, events)
    monkeypatch.setenv("CARLEGID_GPU_BUDGET_MB", "2048")
    monkeypatch.delenv("PYTORCH_CUDA_ALLOC_CONF", raising=False)
    answers = _serve(monkeypatch, pages=2)
    assert answers[0] == {"ready": True, "device": "cuda"}
    assert events[:2] == [("cap", 0.25), ("load", "bf16")]           # 2 GB of 8, before the weights
    assert [a.get("out_of_memory") for a in answers[1:]] == [True, True]     # the engine reads them its usual way
    assert events.count("emptied") == 2
    import os
    assert os.environ.get("PYTORCH_CUDA_ALLOC_CONF") == "expandable_segments:True"


def test_the_granite_helper_out_of_its_budget_at_the_start_says_so(monkeypatch):
    events: list = []
    _fake_libraries(monkeypatch, events, load_error=RuntimeError("CUDA out of memory while loading"))
    monkeypatch.delenv("CARLEGID_GPU_BUDGET_MB", raising=False)          # no budget: no cap, as before
    answers = _serve(monkeypatch, pages=0)
    assert answers == [{"ready": False, "error": "RuntimeError: CUDA out of memory while loading",
                        "out_of_memory": True}]
    assert events == [("load", "bf16")]
