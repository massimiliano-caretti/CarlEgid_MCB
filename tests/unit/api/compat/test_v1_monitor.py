"""
UNS-21: the API monitor (engine/api/compat/monitor.py, monitor_middleware.py, the owner's /api/api-monitor routes) and
the GPU admission of the new /v1 endpoints (gpu_admission.py). The monitor keeps no prompt and no answer text; its
probe's cost per request is measured here against the bare application.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from engine.api.compat import gpu_admission, monitor
from engine.api.compat.monitor_middleware import V1MonitorMiddleware
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.unit.llm.catalogue.test_api_compat import app_client, fake_agent  # noqa: F401 - fixture

SECRET = "a secret prompt that must never be kept"


def records(client) -> list[dict]:
    return client.get("/api/api-monitor").json()["records"]


# --------------------------------------------------------------------------- #
# Through the application
# --------------------------------------------------------------------------- #

def test_the_monitor_records_requests_without_their_text(app_client, monkeypatch):
    async def embed(model, texts):
        return [[0.1, 0.2] for _ in texts]

    monkeypatch.setattr(app_client.app_ref.state.services.ollama, "embed", embed)
    fake_agent(app_client.app_ref, monkeypatch, pieces=("The answer ", "is secret too"))
    app_client.post("/v1/embeddings", json={"model": "carlegid", "input": [SECRET]},
                    headers={"User-Agent": "OpenAI/Python 1.99.0"})
    app_client.post("/v1/completions", json={"model": "carlegid", "prompt": SECRET, "stream": True})
    app_client.post("/v1/completions", json={"model": "carlegid"})
    app_client.get("/api/version")
    snapshot = app_client.get("/api/api-monitor").json()
    error, stream, embedding = snapshot["records"][:3]
    assert embedding["endpoint"] == "POST /v1/embeddings" and embedding["status"] == 200
    assert embedding["model"] == "carlegid" and embedding["client"] == "OpenAI/Python 1.99.0"
    assert embedding["caller"] == "local" and embedding["prompt_tokens"] > 0 and embedding["ttft_ms"] is None
    assert stream["stream"] is True and stream["ttft_ms"] is not None and stream["ttft_ms"] <= stream["total_ms"]
    assert error["status"] == 400 and "prompt" in error["error"]
    assert all(r["endpoint"].split()[1].startswith("/v1/") for r in snapshot["records"])
    dumped = json.dumps(snapshot)
    assert SECRET not in dumped and "is secret too" not in dumped
    rows = {(row["endpoint"], row["model"]): row for row in snapshot["window"]}
    assert rows[("POST /v1/completions", "carlegid")]["count"] == 2
    assert rows[("POST /v1/completions", "carlegid")]["errors"] == 1
    assert {row["endpoint"] for row in snapshot["lifetime"]} >= {"POST /v1/embeddings", "POST /v1/completions"}


def test_the_chat_completions_route_is_measured_with_its_usage(app_client, monkeypatch):
    fake_agent(app_client.app_ref, monkeypatch)
    answer = app_client.post("/v1/chat/completions", json={"model": "carlegid",
                                                           "messages": [{"role": "user", "content": "hi"}]})
    assert answer.status_code == 200
    record = records(app_client)[0]
    assert record["endpoint"] == "POST /v1/chat/completions" and record["model"] == "carlegid"
    assert record["prompt_tokens"] == 0 and record["completion_tokens"] == 0


def test_the_stream_route_sends_a_snapshot_then_the_changes(app_client):
    from engine.api.routes.system.api_monitor import updates

    log = monitor.RequestLog(5)

    async def run():
        events = updates(log, throttle_s=0.01, keepalive_s=0.05)
        first = await events.__anext__()
        log.add(monitor.V1Record(started=time.time(), endpoint="POST /v1/embeddings", model="m", status=200))
        second = await asyncio.wait_for(events.__anext__(), 1)
        quiet = await asyncio.wait_for(events.__anext__(), 1)
        await events.aclose()
        return first, second, quiet

    first, second, quiet = asyncio.run(run())
    assert json.loads(first[6:])["kept"] == 0 and json.loads(second[6:])["kept"] == 1
    assert quiet == ": keepalive\n\n"


# --------------------------------------------------------------------------- #
# The log
# --------------------------------------------------------------------------- #

def record(endpoint="POST /v1/completions", model="m", status=200, total=10.0, ttft=None, tokens=(1, 2)):
    return monitor.V1Record(started=time.time(), endpoint=endpoint, model=model, status=status, total_ms=total,
                            ttft_ms=ttft, prompt_tokens=tokens[0], completion_tokens=tokens[1])


def test_the_log_is_capped_and_aggregates_per_endpoint_and_model():
    log = monitor.RequestLog(3)
    for total in (10.0, 20.0, 30.0, 40.0):
        log.add(record(total=total, ttft=total / 2))
    log.add(record(model="other-model", status=500))
    snapshot = log.snapshot()
    assert snapshot["kept"] == 3 and snapshot["total"] == 5
    assert [r["total_ms"] for r in snapshot["records"]] == [10.0, 40.0, 30.0]          # newest first
    window = {row["model"]: row for row in snapshot["window"]}
    assert window["m"]["count"] == 2 and window["m"]["total_p50_ms"] == 40.0 and window["m"]["ttft_p95_ms"] == 20.0
    assert window["other-model"]["errors"] == 1
    lifetime = {row["model"]: row for row in snapshot["lifetime"]}
    assert lifetime["m"]["count"] == 4 and lifetime["m"]["total_mean_ms"] == 25.0
    assert lifetime["m"]["prompt_tokens"] == 4 and lifetime["m"]["completion_tokens"] == 8


def test_new_model_names_beyond_the_cap_share_one_row():
    log = monitor.RequestLog(10)
    for index in range(monitor.MAX_KEYS + 5):
        log.add(record(model=f"model-{index}"))
    assert len(log.totals) == monitor.MAX_KEYS + 1
    assert log.totals[("POST /v1/completions", "other")].count == 5


def test_size_zero_keeps_nothing_and_the_probe_steps_aside():
    log = monitor.RequestLog(0)
    log.add(record())
    assert log.snapshot()["kept"] == 0 and log.total == 0 and not log.enabled
    middleware = V1MonitorMiddleware(_json_app(b'{"usage":{"prompt_tokens":3}}'), log)
    asyncio.run(_call(middleware, "/v1/completions"))
    assert log.total == 0


# --------------------------------------------------------------------------- #
# The probe, on a bare ASGI application
# --------------------------------------------------------------------------- #

def _json_app(body: bytes, status: int = 200, content_type: bytes = b"application/json", chunks: list | None = None,
              fail: bool = False):
    async def app(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", content_type)]})
        if fail:
            raise RuntimeError("boom")
        for chunk in chunks or [body]:
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b"", "more_body": False})
    return app


async def _call(app, path: str, body: bytes = b'{"model": "m"}', state: dict | None = None):
    sent = []
    scope = {"type": "http", "method": "POST", "path": path, "headers": [(b"user-agent", b"curl/8.5.0")],
             "client": ("127.0.0.1", 5000), "state": state if state is not None else {}}

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)
    await app(scope, receive, send)
    return sent


def test_the_probe_reads_tokens_errors_and_the_first_text_of_a_stream():
    log = monitor.RequestLog(10)
    usage = b'{"id":"x","choices":[{"text":"hi"}],"usage":{"prompt_tokens":12,"completion_tokens":4}}'
    asyncio.run(_call(V1MonitorMiddleware(_json_app(usage), log), "/v1/completions",
                      body=b'{"messages":[{"content":"say \\"model\\": \\"fake\\""}],"model":"qwen3:8b"}'))
    stream = [b'data: {"choices":[{"delta":{"role":"assistant","content":""}}]}\n\n',
              b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n',
              b'data: {"error": {"message": "the model stopped"}}\n\n']
    asyncio.run(_call(V1MonitorMiddleware(_json_app(b"", content_type=b"text/event-stream", chunks=stream), log),
                      "/v1/chat/completions"))
    refused = b'{"error":{"message":"input must be a string","type":"invalid_request_error"}}'
    asyncio.run(_call(V1MonitorMiddleware(_json_app(refused, status=400), log), "/v1/embeddings"))
    with pytest.raises(RuntimeError):
        asyncio.run(_call(V1MonitorMiddleware(_json_app(b"", fail=True), log), "/v1/audio/speech"))
    crashed, error, streamed, counted = log.snapshot()["records"]
    assert counted["model"] == "qwen3:8b" and (counted["prompt_tokens"], counted["completion_tokens"]) == (12, 4)
    assert counted["client"] == "curl/8.5.0" and counted["ttft_ms"] is None
    assert streamed["stream"] and streamed["ttft_ms"] is not None and streamed["error"] == "the model stopped"
    assert error["status"] == 400 and error["error"] == "input must be a string"
    assert crashed["status"] == 200 and crashed["error"] == "RuntimeError"


def test_a_route_can_name_its_model_and_tokens():
    log = monitor.RequestLog(10)
    state = {"v1_model": "whisper-1", "v1_tokens": (0, 9)}
    asyncio.run(_call(V1MonitorMiddleware(_json_app(b'{"text":"x"}'), log), "/v1/audio/transcriptions",
                      body=b"--b\r\n", state=state))
    only = log.snapshot()["records"][0]
    assert only["model"] == "whisper-1" and only["completion_tokens"] == 9 and only["prompt_tokens"] == 0


def test_a_forwarded_generation_reaches_the_live_metrics_once():
    """A request no model call measured (forwarded as it is to llama-server) is recorded by the probe, with
    llama-server's timings; a request whose call was measured, or that is not a generation, is not."""
    from engine.llm.backends.call_metering import API_CLIENT
    from engine.llm.speeds import inference_metrics

    store = inference_metrics.reset()
    asked = b'{"model":"qwen3:8b","messages":[{"role":"user","content":"' + SECRET.encode() + b'"}]}'
    answer = (b'{"choices":[{"message":{"content":"hi"}}],"usage":{"prompt_tokens":2000,"completion_tokens":50},'
              b'"timings":{"cache_n":1800,"prompt_n":200,"prompt_ms":400.0,"predicted_n":50,"predicted_ms":1250.0}}')

    async def measured(scope, receive, send):
        API_CLIENT.get().metered = True                      # a model call of this request was measured
        await _json_app(answer)(scope, receive, send)

    try:
        log = monitor.RequestLog(10)
        asyncio.run(_call(V1MonitorMiddleware(_json_app(answer), log), "/v1/chat/completions", body=asked))
        asyncio.run(_call(V1MonitorMiddleware(measured, log), "/v1/chat/completions", body=asked))
        asyncio.run(_call(V1MonitorMiddleware(_json_app(b'{"data":[]}'), log), "/v1/embeddings", body=asked))
        assert store.totals()["requests"] == 1 and log.total == 3
        record = store.records[-1]
        assert record["engine"] == "llama-server" and record["client"] == "API curl/8.5.0"
        assert (record["prompt_tokens"], record["cached_tokens"], record["fresh_tokens"]) == (2000, 1800, 200)
        assert record["prompt_tokens_per_s"] == 500.0 and record["tokens_per_s"] == 40.0
        assert SECRET not in json.dumps(list(store.records))
    finally:
        inference_metrics.reset()


def test_the_probe_costs_microseconds_per_request():
    """Measured: the same request through the bare app and through the probe; the median difference per request."""
    body = (b'{"id":"cmpl-1","object":"text_completion","choices":[{"text":"' + b"x" * 2000
            + b'"}],"usage":{"prompt_tokens":12,"completion_tokens":4,"total_tokens":16}}')
    bare = _json_app(body)
    probed = V1MonitorMiddleware(bare, monitor.RequestLog(500))
    request = b'{"model":"qwen3:8b","prompt":"' + b"y" * 4000 + b'"}'

    async def timed(app, count=400):
        started = time.perf_counter()
        for _ in range(count):
            await _call(app, "/v1/completions", body=request)
        return (time.perf_counter() - started) / count

    async def rounds():
        await timed(bare, 50)
        await timed(probed, 50)
        return [(await timed(probed)) - (await timed(bare)) for _ in range(5)]

    overhead_us = statistics.median(asyncio.run(rounds())) * 1e6
    print(f"API monitor probe overhead: {overhead_us:.1f} us per request")
    assert overhead_us < 150


# --------------------------------------------------------------------------- #
# GPU admission
# --------------------------------------------------------------------------- #

class FakeResidency:
    def __init__(self, fits: bool):
        self.turn_active = True
        self.fits = fits

    async def fits_alongside(self, model):
        return self.fits


def services(fits=True, wait_s=5.0, stt_device="cpu"):
    settings = SimpleNamespace(integrations={"openai_api": {"gpu_wait_s": wait_s}},
                               speech=SimpleNamespace(stt_device=stt_device), server=SimpleNamespace())
    return SimpleNamespace(residency=FakeResidency(fits), settings=settings, ollama=SimpleNamespace(gpu=GpuCoordinator()))


async def _end_turn_after(engine, seconds):
    await asyncio.sleep(seconds)
    engine.residency.turn_active = False


def test_a_request_that_would_evict_the_chat_waits_for_its_turn(monkeypatch):
    monkeypatch.setattr(gpu_admission, "POLL_S", 0.01)

    async def run(fits):
        engine = services(fits=fits)
        started = time.monotonic()
        ender = asyncio.ensure_future(_end_turn_after(engine, 0.15))
        await gpu_admission.admit_llm(engine, "big-model")
        waited = time.monotonic() - started
        await ender
        return waited

    assert asyncio.run(run(fits=False)) >= 0.14
    assert asyncio.run(run(fits=True)) < 0.1                     # it fits beside the chat's model: no wait


def test_a_generation_waits_for_the_turns_then_a_503_past_the_limit(monkeypatch):
    monkeypatch.setattr(gpu_admission, "POLL_S", 0.01)

    async def waited():
        engine = services()
        ender = asyncio.ensure_future(_end_turn_after(engine, 0.1))
        started = time.monotonic()
        await gpu_admission.before_generation(engine)
        await ender
        return time.monotonic() - started

    assert asyncio.run(waited()) >= 0.09
    with pytest.raises(HTTPException) as refused:
        asyncio.run(gpu_admission.before_generation(services(wait_s=0.05)))
    assert refused.value.status_code == 503 and refused.value.headers["Retry-After"]


def test_recognition_on_cuda_takes_shared_gpu_use():
    async def inside(engine, recognition):
        access = SimpleNamespace(owner=True, user_id=None)
        async with gpu_admission.speech_slot(engine, access, recognition):
            return engine.ollama.gpu.requests_in_progress

    assert asyncio.run(inside(services(stt_device="cuda"), True)) == 1
    assert asyncio.run(inside(services(stt_device="cpu"), True)) == 0
    assert asyncio.run(inside(services(stt_device="cuda"), False)) == 0
