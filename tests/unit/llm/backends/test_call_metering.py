"""
The meter around every model call (engine/llm/backends/call_metering.py) and the engine hooks that feed it:

- a streamed call counts only the pieces with text, thinking or a tool call; the final chunk's counts reach it
  (note_final, as call_observers.observe_final hands them); the engine is named from served_by or "<model>@<engine>";
- a reader that stops early records "stopped" and closes the inner stream at once; an error is recorded, then raised;
- who asked: a /v1 client (and its request is marked as measured), the chat's own step, or background work;
- a call answered in one body; OllamaClient's two entry points carry the meters;
- llama-server's speculative drafts reach the final chunk (openai_bridge), the GPU coordinator's wait reaches the
  call as its queue time, and llama-server is started with --metrics when its build lists it.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.llm.backends import call_metering
from engine.llm.backends.call_metering import API_CLIENT, ApiTag, engine_label, metered_call, metered_stream, note_final
from engine.llm.residency import warm_state
from engine.llm.speeds import inference_metrics


@pytest.fixture(autouse=True)
def store():
    fresh = inference_metrics.reset()
    yield fresh
    inference_metrics.reset()


class FakeClient:
    served_by = {"qwen3:8b": "llamacpp", "llama3": ""}

    def __init__(self, chunks=(), fail: Exception | None = None):
        self.chunks, self.fail, self.closed = list(chunks), fail, False

    @metered_stream
    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        try:
            for chunk in self.chunks:
                yield chunk
            if self.fail is not None:
                raise self.fail
            note_final({"prompt_eval_count": 100, "eval_count": 2, "eval_duration": 50_000_000}, 40)
            yield {"done": True}
        finally:
            self.closed = True

    @metered_call
    async def chat(self, model, messages, tools=None, think=None, options=None):
        if self.fail is not None:
            raise self.fail
        note_final({"prompt_eval_count": 100, "eval_count": 7, "eval_duration": 100_000_000,
                    "prompt_cached_tokens": 90}, None)
        return {"message": {"content": "ok"}}


PIECES = [{"message": {"content": ""}}, {"message": {"thinking": "hm"}}, {"message": {"content": "Hi"}},
          {"message": {"tool_calls": [{"function": {"name": "f"}}]}}]


async def drain(generator):
    return [chunk async for chunk in generator]


def test_a_streamed_call_counts_its_pieces_and_takes_the_final_counts(store):
    client = FakeClient(PIECES)

    async def a_chat_step():                                  # the task's own context: nothing leaks out
        warm_state.bind_conversation("c1")
        with warm_state.main_call():
            return await drain(client.chat_stream("qwen3:8b", [], None, None, {"num_ctx": 4096}))

    chunks = asyncio.run(a_chat_step())
    assert len(chunks) == 5 and client.closed
    record = store.records[-1]
    assert record["engine"] == "llama-server" and record["client"] == "chat" and record["stream"] is True
    assert record["status"] == "ok" and record["generated_tokens"] == 2 and record["context"] == 4096
    assert (record["prompt_tokens"], record["fresh_tokens"], record["cached_tokens"]) == (100, 40, 60)
    assert store.running == {} and inference_metrics.CURRENT.get() is None


def test_a_reader_that_stops_early_records_stopped_and_closes_the_stream(store):
    client = FakeClient(PIECES * 3)

    async def first_then_stop():
        generator = client.chat_stream("llama3", [])
        await generator.__anext__()
        await generator.aclose()

    asyncio.run(first_then_stop())
    record = store.records[-1]
    assert record["status"] == "stopped" and record["engine"] == "ollama" and client.closed
    assert record["client"] == "background" and store.totals()["errors"] == 0


def test_an_error_is_recorded_then_raised(store):
    client = FakeClient(PIECES[:1], fail=ConnectionError("down"))
    with pytest.raises(ConnectionError):
        asyncio.run(drain(client.chat_stream("other@vllm", [])))
    record = store.records[-1]
    assert record["status"] == "error" and record["error"] == "ConnectionError" and record["engine"] == "vllm"
    with pytest.raises(ConnectionError):
        asyncio.run(client.chat("qwen3:8b", []))
    assert store.records[-1]["stream"] is False and store.totals()["errors"] == 2


def test_a_v1_request_tags_its_calls_with_its_client(store):
    tag = ApiTag("vscode")

    async def asked():
        token = API_CLIENT.set(tag)
        try:
            return await FakeClient().chat("qwen3:8b", [], options={"num_ctx": 2048})
        finally:
            API_CLIENT.reset(token)

    assert asyncio.run(asked()) == {"message": {"content": "ok"}}
    record = store.records[-1]
    assert tag.metered and record["client"] == "API vscode" and record["stream"] is False
    assert record["cached_tokens"] == 90 and record["fresh_tokens"] == 10 and record["context"] == 2048
    assert record["tokens_per_s"] == 70.0


def test_the_engine_is_named_from_the_model_or_who_served_it():
    client = FakeClient()
    assert engine_label(client, "qwen3:8b") == "llama-server" and engine_label(client, "llama3") == "ollama"
    assert engine_label(client, "inkling@colibri") == "colibri" and engine_label(client, "x@") == "endpoint"
    assert engine_label(client, "never-served") == "unknown" and engine_label(object(), "m") == "unknown"
    note_final({"eval_count": 1}, None)                       # no call in this context: nothing happens


def test_ollama_client_s_two_entry_points_carry_the_meters():
    from engine.llm.backends.ollama_client import OllamaClient

    for name in ("chat_stream", "chat"):
        method = getattr(OllamaClient, name)
        assert method.__wrapped__ is not method and method.__module__ == "engine.llm.backends.ollama_client"
        assert method.__code__.co_filename == call_metering.__file__


# --------------------------------------------------------------------------- #
# The engine hooks
# --------------------------------------------------------------------------- #

def test_llama_server_s_drafts_reach_the_final_chunk():
    from engine.llm.backends.llamacpp.openai_bridge import StreamMapper

    mapper = StreamMapper("m")
    mapper.feed({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}],
                 "timings": {"prompt_n": 10, "predicted_n": 5, "draft_n": 12, "draft_n_accepted": 9}})
    final = mapper.final()
    assert final["draft_tokens"] == 12 and final["draft_accepted_tokens"] == 9
    plain = StreamMapper("m")
    plain.feed({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}], "timings": {"prompt_n": 3}})
    assert not {"draft_tokens", "draft_accepted_tokens"} & set(plain.final())


def test_the_gpu_coordinator_s_wait_is_the_call_s_queue_time(store):
    from engine.llm.residency.gpu_coordinator import GpuCoordinator

    async def wait_behind_a_generation():
        coordinator = GpuCoordinator()
        call = store.begin("m", "chat")
        token = inference_metrics.CURRENT.set(call)
        try:
            async with coordinator.exclusive():
                waiter = asyncio.create_task(_shared(coordinator))
                await asyncio.sleep(0.05)
            await waiter
        finally:
            inference_metrics.CURRENT.reset(token)
        return call.end("ollama")

    record = asyncio.run(wait_behind_a_generation())
    assert record["queue_ms"] is not None and record["queue_ms"] >= 40.0


async def _shared(coordinator):
    async with coordinator.shared():
        pass


def test_llama_server_is_started_with_metrics_when_its_build_lists_it():
    from engine.llm.backends.llamacpp.profile import ModelProfile
    from engine.llm.backends.llamacpp.server_args import ServerFeatures, build_server_args

    profile = ModelProfile(name="m", gguf_path="/x", block_count=8, expert_count=0)
    listed = build_server_args("bin", profile, host="h", port=1, context=2048, cpu_moe_layers=0,
                               features=ServerFeatures(flags={"--metrics"}))
    older = build_server_args("bin", profile, host="h", port=1, context=2048, cpu_moe_layers=0,
                              features=ServerFeatures())
    assert "--metrics" in listed and "--metrics" not in older


def test_a_call_that_is_not_streamed_names_the_engine_that_served_it(store):
    """2026-12-10: background calls (OllamaClient.chat) read engine "unknown": only chat_stream set served_by."""
    from engine.llm.backends.ollama_client import OllamaClient

    class Backend:
        __module__ = "engine.llm.backends.llamacpp.backend"
        Unavailable = RuntimeError

        def handles(self, model, messages=None):
            return model == "local:4b"

        async def chat(self, model, messages, tools=None, think=None, options=None):
            return {"content": "ok"}

    client = OllamaClient("http://127.0.0.1:9")
    client.dispatch = Backend()
    assert asyncio.run(client.chat("local:4b", [{"role": "user", "content": "hi"}])) == {"content": "ok"}
    assert client.served_by["local:4b"] == "llamacpp"
    assert [row["engine"] for row in store.snapshot(5)["records"]] == ["llama-server"]
