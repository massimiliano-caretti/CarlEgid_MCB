"""
llama-server context chosen for generation speed (llamacpp.context_for_speed, engine/llm/backends/llamacpp.py).

Measured live: qwen3-coder:30b through llama-server got 57344 tokens of context (KV 2.9 GB on the GPU), only 2 of 48
expert layers stayed on the GPU, generation 7-9 tokens/s against 16 on Ollama at 8k.

  1. speed_context: from the request's need (+ margin), grown only while no expert layer leaves the GPU, never above
     the planner's context; more expert layers on the GPU than at the planner's 57344 for a 30B-like model on 8 GB;
  2. the server: started at the need-based context, kept while later requests fit (no restart for a larger planner
     num_ctx), restarted larger only when a request needs more; off = the planner's context (as before).
"""

from __future__ import annotations

import asyncio

from engine.llm.backends import llamacpp as lb
from engine.llm.context.context_plan import CONTEXT_STEP
from engine.llm.backends.ollama_client import OllamaClient
from tests.unit.llm.backends.test_llamacpp_backend import (  # noqa: F401  (fixtures)
    StubOllama, collect, fake_binary, fake_ollama_url, gguf, make_backend, moe_show, no_conventional_binaries,
)

MB = lb.MB


def coder_30b_like() -> lb.ModelProfile:
    """48 layers, ~350 MB of experts each, ~1.5 GB dense, 4 KV heads x 128: like qwen3-coder:30b at Q4."""
    return lb.ModelProfile(name="coder30b", gguf_path="/x", block_count=48, expert_count=128, kv_heads=4,
                           key_length=128, value_length=128, context_length=262144, dense_bytes=1500 * MB,
                           expert_bytes=[350 * MB] * 48)


def test_speed_context_trades_unused_context_for_expert_layers():
    profile = coder_30b_like()
    planner_ctx = 57344
    big_layers = lb.plan_cpu_moe(profile, 7500, planner_ctx, "q8_0", 1024)
    context, layers = lb.speed_context(profile, 7500, need=9000, upper=planner_ctx, cache_type="q8_0", reserve_mb=1024)
    assert context >= 9000 * 1.25 and context % CONTEXT_STEP == 0 and context < planner_ctx
    assert layers < big_layers                                   # more expert layers on the GPU
    # Grown while it is free: one more step would push another expert layer to the CPU
    assert lb.plan_cpu_moe(profile, 7500, context + CONTEXT_STEP, "q8_0", 1024) != layers or context == planner_ctx
    # Never above the planner's context, and a need above it is capped there
    assert lb.speed_context(profile, 7500, need=200000, upper=planner_ctx, cache_type="q8_0", reserve_mb=1024)[0] \
        == planner_ctx
    # A big GPU: the need is covered and the rest grows up to the planner's context at no cost
    assert lb.speed_context(profile, 48000, need=9000, upper=planner_ctx, cache_type="q8_0", reserve_mb=1024) \
        == (planner_ctx, 0)
    # Attention does not fit at all: reported as before
    assert lb.speed_context(profile, 1000, need=9000, upper=planner_ctx, cache_type="q8_0", reserve_mb=1024)[1] is None


def run_backend(tmp_path, gguf, fake_binary, ollama_url, scenario, **overrides):
    async def main():
        client = OllamaClient(ollama_url)
        # 16 layers of 200 MB experts on a 4 GB GPU: every 4096 tokens of context costs about one expert layer
        client.show_model = StubOllama({"moe": moe_show(str(gguf), layers=16, expert_mb=200)}).show_model
        backend = make_backend(tmp_path, client, fake_binary[0], total_mb=4096, free_mb=3900, **overrides)
        await backend.set_enabled("moe", True)
        try:
            return await scenario(client, backend)
        finally:
            await backend.shutdown()
    return asyncio.run(main())


def test_server_follows_the_request_not_the_planner_context(tmp_path, gguf, fake_binary, fake_ollama_url):
    short = [{"role": "user", "content": "hi"}]
    long = [{"role": "user", "content": "word " * 30000}]

    async def scenario(client, backend):
        await collect(client.chat_stream("moe", short, options={"num_ctx": 32768, "num_predict": 512}))
        first = (backend._server.context, backend._server.cpu_moe_layers, backend._server.base_url)
        await collect(client.chat_stream("moe", short, options={"num_ctx": 65536, "num_predict": 512}))
        kept = backend._server.base_url
        await collect(client.chat_stream("moe", long, options={"num_ctx": 65536, "num_predict": 512}))
        return first, kept, backend._server.context

    (context, layers, port), kept_port, grown = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert context < 32768 and port == kept_port                 # small request: small context, no restart
    assert grown > context                                       # a request that needs more: restarted larger


def test_off_uses_the_planner_context(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 16384}))
        return backend._server.context

    assert run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, scenario, context_for_speed=False) == 16384
