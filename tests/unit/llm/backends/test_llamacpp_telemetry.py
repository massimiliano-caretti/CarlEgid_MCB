"""
P1-7 (TODO item 83): llama-server's timings reach the same observers as Ollama's (before: the final chunk dropped
prompt_ms / predicted_ms / cache_n and the backend path skipped the prefill tracker, the prompt-size calibration and
the warm state, so slow mode could never fire on llama.cpp and the speed store got 0 samples).
"""

from __future__ import annotations

import asyncio

from engine.llm.backends.llamacpp.openai_bridge import StreamMapper
from engine.llm.backends.ollama_client import OllamaClient

TIMINGS = {"cache_n": 1800, "prompt_n": 200, "prompt_ms": 400.0, "predicted_n": 50, "predicted_ms": 1250.0}


def _final(timings=TIMINGS, usage=None):
    mapper = StreamMapper("m")
    mapper.feed({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}], "timings": timings,
                 **({"usage": usage} if usage else {})})
    return mapper.final()


def test_timings_become_ollama_fields_in_nanoseconds():
    final = _final()
    assert final["prompt_eval_count"] == 2000                      # the whole prompt, as Ollama counts it
    assert final["prompt_new_tokens"] == 200 and final["prompt_cached_tokens"] == 1800
    assert final["prompt_eval_duration"] == 400_000_000 and final["eval_duration"] == 1_250_000_000
    assert final["total_duration"] == 1_650_000_000 and final["eval_count"] == 50


def test_missing_timings_are_absent_never_zero():
    final = _final(timings={}, usage={"prompt_tokens": 30, "completion_tokens": 4})
    assert final["prompt_eval_count"] == 30 and final["eval_count"] == 4
    assert not {"prompt_eval_duration", "eval_duration", "total_duration", "prompt_new_tokens"} & set(final)


class _Backend:
    class Unavailable(Exception):
        pass

    def __init__(self, final):
        self.final = final

    def handles(self, model, messages):
        return True

    async def chat_stream(self, model, messages, tools, think, options):
        yield {"model": model, "message": {"role": "assistant", "content": "hi"}, "done": False}
        yield self.final


def test_a_llamacpp_call_feeds_the_prefill_tracker_and_the_warm_state():
    client = OllamaClient("http://127.0.0.1:9")
    final = _final()
    client.backends = [_Backend(final)]
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]

    async def drain():
        return [chunk async for chunk in client.chat_stream("m", messages, options={"num_ctx": 8192})]

    chunks = asyncio.run(drain())
    assert chunks[-1] is final
    assert client.prefill.new_tokens(final) == 200                 # exact, from llama-server: not inferred
    assert client.warm.owner("m") is not None and client.warm.owner("m").output_tokens == 50
