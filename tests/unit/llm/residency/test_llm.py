"""
Wave 2, F-C2 (engine/llm): YaRN fallback to Ollama re-plans num_ctx to the native context, a transient "busy"
fallback does not drop the YaRN extension, the multi-GPU memory sum and the timeout actually reported.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace

import httpx

from engine.core.settings import LlamaCppSettings
from engine.llm.residency import gpu_memory
from engine.llm.backends import llamacpp as lb
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.backends.ollama_client import OllamaClient


class _StubOllama:
    def __init__(self):
        self.gpu = GpuCoordinator()
        self.dispatch = None


def _backend(tmp_path):
    settings = replace(LlamaCppSettings(), binary="")
    return lb.LlamaCppBackend(settings, _StubOllama(), tmp_path / "data", default_context=4096,
                              which=lambda name: None)


def _mock_ollama(client: OllamaClient, payloads: list[dict]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}, "done": True})
    client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client._http_loop = asyncio.get_running_loop()


class _FailingYarnDispatch:
    """A llama.cpp backend whose YaRN-extended server cannot be started."""
    Unavailable = lb.BackendUnavailable

    def __init__(self, backend):
        self.backend = backend

    def handles(self, model, messages):
        return True

    async def chat(self, model, messages, tools, think, options, **kwargs):
        raise self.backend._fallback(model, "llama-server exited at startup")


def test_yarn_failure_falls_back_with_the_native_context(tmp_path):
    backend = _backend(tmp_path)
    backend.set_yarn("m", factor=4, native=8192, context=32768)

    async def run():
        client = OllamaClient("http://ollama.invalid")
        client.dispatch = _FailingYarnDispatch(backend)
        payloads: list[dict] = []
        _mock_ollama(client, payloads)
        await client.chat("m", [{"role": "user", "content": "hi"}], options={"num_ctx": 32768})
        return payloads

    payloads = asyncio.run(run())
    assert payloads[0]["options"]["num_ctx"] == 8192        # not the extended 32768 Ollama cannot serve
    assert backend.yarn_plan("m") is None                   # the real failure still drops YaRN


def test_busy_fallback_keeps_yarn_but_uses_the_native_context(tmp_path):
    backend = _backend(tmp_path)
    backend.set_yarn("m", factor=4, native=8192, context=32768)

    async def busy(model, requested_context):
        raise lb.BackendBusy("llama-server is busy with another request")
    backend._ensure_server = busy

    async def run():
        try:
            await backend._acquire("m", {"num_ctx": 32768})
        except lb.BackendUnavailable as exc:
            return exc
        return None

    exc = asyncio.run(run())
    assert isinstance(exc, lb.BackendUnavailable)
    assert exc.max_context == 8192
    assert backend.yarn_plan("m") is not None               # transient: not counted as a YaRN failure
    assert time.time() >= backend._yarn_failed.get("m", 0)


def test_non_yarn_fallback_leaves_num_ctx_alone(tmp_path):
    backend = _backend(tmp_path)
    exc = backend._fallback("m", "llama-server 500: boom")
    assert exc.max_context is None


def test_query_gpu_memory_sums_every_nvidia_gpu(monkeypatch):
    from engine.core.platform import probes as quick_command
    outputs = {"one": "8192, 1024, 7168\n", "two": "8192, 1024, 7168\n24576, 4096, 20480\n"}
    for name, total, used, free in (("one", 8192, 1024, 7168), ("two", 32768, 5120, 27648)):
        async def fake_run_quick(*args, _out=outputs[name], **kwargs):
            return 0, _out
        monkeypatch.setattr(quick_command, "run_quick", fake_run_quick)
        memory = asyncio.run(gpu_memory.query_gpu_memory())
        assert (memory.total_mb, memory.used_mb, memory.free_mb, memory.available) == (total, used, free, True), name


def test_timeout_error_reports_the_timeout_used():
    client = OllamaClient("http://ollama.invalid", timeout_s=900)

    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    async def run():
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client._http_loop = asyncio.get_running_loop()
        try:
            await client.generate("m", "x", timeout_s=30)
        except Exception as exc:
            return str(exc)

    message = asyncio.run(run())
    assert "30 s" in message and "900" not in message


def test_generate_waits_for_a_comfyui_exclusive_section():
    """Review 2026-10-29: generate() (FIM) skipped gpu.shared() and could load a model during a ComfyUI generation."""
    client = OllamaClient("http://ollama.invalid")
    seen = []

    def handler(request):
        seen.append(client.gpu._exclusive_active)
        return httpx.Response(200, json={"response": "ok", "done": True})

    async def run():
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client._http_loop = asyncio.get_running_loop()
        async with client.gpu.exclusive():
            task = asyncio.create_task(client.generate("m", "x", suffix="y"))
            await asyncio.sleep(0.05)
            assert not task.done() and seen == []       # held back while the generation owns the GPU
        assert (await task)["response"] == "ok"

    asyncio.run(run())
    assert seen == [False]
