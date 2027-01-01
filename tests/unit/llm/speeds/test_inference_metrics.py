"""
The live inference metrics' store (engine/llm/speeds/inference_metrics.py), with a fake clock:

- a streamed call: time to the first piece, the gaps between pieces, end to end, the engine's own prompt and writing
  times; the prompt reading speed counts only the fresh tokens (never the cached ones); drafted / accepted;
- Ollama's inferred fresh tokens give the cached ones; an engine that reports nothing leaves None (unknown), never 0,
  and the writing time is then measured from the pieces;
- outcomes: a call the user stopped is not a failure; the totals' rates; vLLM's buckets and the interpolated
  quantiles; the live speed over the last seconds (None when idle);
- the drafters' rows and the speed one bought against the same model without a drafter;
- a forwarded /v1 request with llama-server's timings, or without them;
- the queue and load times of the call of this context; the bounded series and records; no text is ever kept.
"""

from __future__ import annotations

import pytest

from engine.llm.speeds import inference_metrics
from engine.llm.speeds.inference_metrics import (CURRENT, ITL_BUCKETS, RECORDS, TTFT_BUCKETS, Histogram,
                                                 InferenceMetrics, note_load, note_wait)

WALL = 1_800_000_000.0
RECORD_KEYS = {"id", "started", "client", "model", "engine", "stream", "status", "error", "prompt_tokens",
               "cached_tokens", "fresh_tokens", "generated_tokens", "queue_ms", "load_ms", "ttft_ms", "prompt_ms",
               "decode_ms", "decode_measured", "e2e_ms", "itl_ms", "tokens_per_s", "prompt_tokens_per_s",
               "draft_tokens", "accepted_tokens", "acceptance", "drafter", "context", "context_fill", "remote", "cost",
               "currency", "requested_model", "requested_engine", "fallback", "fallback_reason", "weights"}   # RT-3


class Clock:
    def __init__(self, now: float = 100.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    return InferenceMetrics(clock=clock, wall=lambda: WALL)


def stream(store, clock, *, model="qwen3:8b", client="chat", context=8192, ttft=0.3, pieces=10, gap=0.04,
           final=None, engine="llama-server", outcome="ok", error=""):
    call = store.begin(model, client, True, context)
    clock.now += ttft
    for index in range(pieces):
        if index:
            clock.now += gap
        call.piece()
    call.final = final
    clock.now += 0.01
    return call.end(engine, outcome, error)


LLAMA_FINAL = {"prompt_eval_count": 2000, "eval_count": 10, "prompt_eval_duration": 400_000_000,
               "eval_duration": 250_000_000, "prompt_cached_tokens": 1800, "prompt_new_tokens": 200,
               "speculation": "mtp", "draft_tokens": 8, "draft_accepted_tokens": 6}


# --------------------------------------------------------------------------- #
# One call
# --------------------------------------------------------------------------- #

def test_a_streamed_call_gives_its_latencies_speeds_and_cache(store, clock):
    record = stream(store, clock, final=LLAMA_FINAL)
    assert record["ttft_ms"] == 300.0 and record["itl_ms"] == 40.0 and record["e2e_ms"] == 670.0
    assert (record["prompt_tokens"], record["cached_tokens"], record["fresh_tokens"]) == (2000, 1800, 200)
    assert record["prompt_ms"] == 400.0 and record["prompt_tokens_per_s"] == 500.0     # 200 fresh / 0.4 s
    assert record["decode_ms"] == 250.0 and record["tokens_per_s"] == 40.0 and not record["decode_measured"]
    assert (record["draft_tokens"], record["accepted_tokens"], record["acceptance"]) == (8, 6, 0.75)
    assert record["drafter"] == "mtp" and record["context_fill"] == round(2010 / 8192, 4)
    assert record["engine"] == "llama-server" and record["status"] == "ok" and record["started"] == WALL
    totals = store.totals()
    assert totals["requests"] == totals["ok"] == 1 and totals["success_rate"] == 1.0
    assert totals["queried_tokens"] == 2000 and totals["cache_hit_rate"] == 0.9
    assert totals["prompt_tokens_per_s"] == 500.0 and totals["tokens_per_s"] == 40.0 and totals["acceptance"] == 0.75
    assert store.running == {}


def test_ollama_s_inferred_fresh_tokens_give_the_cached_ones(store, clock):
    call = store.begin("qwen3:8b", "chat", True, None)
    clock.now += 0.2
    call.piece()
    call.final = {"prompt_eval_count": 600, "eval_count": 1, "prompt_eval_duration": 100_000_000}
    call.new_tokens = 50                                  # prefill_cache.py: 550 were already in Ollama's cache
    record = call.end("ollama")
    assert (record["cached_tokens"], record["fresh_tokens"], record["prompt_tokens_per_s"]) == (550, 50, 500.0)
    assert record["context"] is None and record["context_fill"] is None


def test_what_an_engine_does_not_report_stays_unknown(store, clock):
    record = stream(store, clock, pieces=5, gap=0.1, final=None, engine="vllm")
    assert record["prompt_tokens"] is None and record["cached_tokens"] is None and record["fresh_tokens"] is None
    assert record["prompt_ms"] is None and record["prompt_tokens_per_s"] is None and record["acceptance"] is None
    assert record["generated_tokens"] == 5                                  # the pieces streamed
    assert record["decode_measured"] and record["tokens_per_s"] == 10.0     # 4 gaps over 0.4 s
    totals = store.totals()
    assert totals["queried_tokens"] == 0 and totals["cache_hit_rate"] is None and totals["prompt_tokens_per_s"] is None


def test_a_stopped_call_is_not_a_failure(store, clock):
    stream(store, clock)
    stream(store, clock)
    stream(store, clock, pieces=0, outcome="error", error="ConnectError: " + "x" * 400)
    stream(store, clock, pieces=2, outcome="stopped")
    totals = store.totals()
    assert (totals["requests"], totals["ok"], totals["errors"], totals["stopped"]) == (4, 2, 1, 1)
    assert totals["success_rate"] == round(2 / 3, 4)
    failed = [record for record in store.records if record["status"] == "error"][0]
    assert len(failed["error"]) == 160 and failed["ttft_ms"] is None and failed["itl_ms"] is None


# --------------------------------------------------------------------------- #
# Histograms, live speed, drafters
# --------------------------------------------------------------------------- #

def test_histograms_use_vllm_s_buckets_and_interpolate_quantiles(store, clock):
    stream(store, clock, final=LLAMA_FINAL)
    view = store.histograms()
    assert view["ttft"]["bounds"] == list(TTFT_BUCKETS) and view["itl"]["bounds"] == list(ITL_BUCKETS)
    assert view["ttft"]["count"] == 1 and view["itl"]["count"] == 9 and view["itl"]["counts"][2] == 9   # le=0.05
    assert view["prefill"]["count"] == view["decode"]["count"] == view["e2e"]["count"] == 1
    assert view["queue"]["count"] == view["load"]["count"] == 0 and view["load"]["p50"] is None
    histogram = Histogram((1.0, 2.0, 4.0))
    for value in (1.5, 1.5, 3.0, 3.0):
        histogram.observe(value)
    assert histogram.quantile(0.5) == 2.0 and histogram.quantile(0.9) == pytest.approx(3.6)
    histogram.observe(10.0)                                   # past the last bound: up to twice it
    assert histogram.counts == [0, 2, 2, 1] and histogram.quantile(1.0) == 8.0
    assert Histogram((1.0,)).quantile(0.5) is None


def test_the_live_speed_counts_the_last_seconds_and_is_none_when_idle(store, clock):
    assert store.live_rate() is None
    call = store.begin("m", "chat")
    for _ in range(60):                                       # 60 pieces over 6 s: 30 in the last 3 s
        clock.now += 0.1
        call.piece()
    clock.now += 0.05                                         # off the edge of a piece's time
    assert store.live_rate() == 10.0
    call.end("ollama")
    clock.now += 3.5
    assert store.live_rate() is None


def test_the_drafters_rows_say_the_speed_a_drafter_bought(store, clock):
    stream(store, clock, final=LLAMA_FINAL)                                   # 40 tok/s with MTP
    stream(store, clock, final={"prompt_eval_count": 100, "eval_count": 8, "eval_duration": 250_000_000})   # 32
    rows = {row["drafter"]: row for row in store.drafter_rows()}
    assert rows["mtp"]["speedup"] == 1.25 and rows["mtp"]["acceptance"] == 0.75
    assert rows["none"]["speedup"] is None and rows["none"]["tokens_per_s"] == 32.0


def test_series_beyond_the_cap_share_one_row(store, clock, monkeypatch):
    monkeypatch.setattr(inference_metrics, "MAX_SERIES", 2)
    for model in ("a", "b", "c", "d"):
        stream(store, clock, model=model, engine="ollama")
    assert sorted(store.series) == [("ollama", "a"), ("ollama", "b"), ("ollama", "other")]
    assert store.series[("ollama", "other")].totals["requests"] == 2


# --------------------------------------------------------------------------- #
# Forwarded requests, queue and load, the snapshot
# --------------------------------------------------------------------------- #

def test_a_forwarded_request_uses_llama_server_s_timings(store):
    timings = {"prompt_n": 200, "cache_n": 1800, "prompt_ms": 400.0, "predicted_n": 50, "predicted_ms": 1250.0,
               "draft_n": 20, "draft_n_accepted": 15}
    record = store.add_forwarded(started=WALL, client="curl/8", model="m", engine="llama-server", stream=True,
                                 status="ok", error="", ttft_ms=420.0, total_ms=1700.0, prompt=None, completion=None,
                                 timings=timings)
    assert record["client"] == "API curl/8" and record["prompt_tokens"] == 2000 and record["cached_tokens"] == 1800
    assert record["tokens_per_s"] == 40.0 and record["prompt_tokens_per_s"] == 500.0 and record["acceptance"] == 0.75
    plain = store.add_forwarded(started=WALL, client="", model="m", engine="ollama", stream=True, status="ok",
                                error="", ttft_ms=100.0, total_ms=600.0, prompt=30, completion=11, timings={})
    assert plain["decode_measured"] and plain["decode_ms"] == 500.0 and plain["tokens_per_s"] == 20.0
    assert plain["cached_tokens"] is None and plain["client"] == "API"
    assert store.totals()["requests"] == 2


def test_the_queue_and_load_times_reach_the_call_of_this_context(store, clock):
    note_wait(5.0)                                            # no call here: nothing happens
    call = store.begin("m", "chat")
    token = CURRENT.set(call)
    try:
        note_wait(0.5)
        note_load(2.0)
    finally:
        CURRENT.reset(token)
    clock.now += 2.6
    call.piece()
    call.waited(9.0)                                          # after the first piece: not a queue time
    record = call.end("llama-server")
    assert record["queue_ms"] == 500.0 and record["load_ms"] == 2000.0
    view = store.histograms()
    assert view["queue"]["count"] == 1 and view["load"]["count"] == 1 and store.totals()["loads"] == 1
    quick = store.begin("m", "chat")
    quick.loaded(0.1)                                         # an already loaded model: not a load
    quick.end("llama-server")
    assert store.totals()["loads"] == 1


def test_the_snapshot_keeps_numbers_only_and_the_newest_records_first(store, clock):
    for index in range(RECORDS + 5):
        stream(store, clock, model=f"m{index % 3}", engine="ollama" if index % 2 else "llama-server",
               final=LLAMA_FINAL)
    running = store.begin("m0", "API vscode", True, 4096)
    running.piece()
    view = store.snapshot(10)
    assert len(store.records) == RECORDS and [r["id"] for r in view["records"]] == sorted(
        (r["id"] for r in view["records"]), reverse=True)
    assert len(view["records"]) == 10 and view["records"][0]["id"] == RECORDS + 5
    assert all(set(record) == RECORD_KEYS for record in view["records"])
    assert set(view["engines"]) == {"ollama", "llama-server"} and view["totals"]["requests"] == RECORDS + 5
    assert view["running"][0]["client"] == "API vscode" and view["running"][0]["phase"] == "writing"
    assert set(view) == {"since", "live_tokens_per_s", "running", "totals", "engines", "histograms", "drafters",
                         "records", "loads"}                     # RT-5: the newest model loads
    assert running.end("ollama") is not None and running.end("ollama") is None       # recorded once
    assert inference_metrics.reset() is inference_metrics.metrics()


# --------------------------------------------------------------------------- #
# The top bar's meter (GET /api/system/token-speed)
# --------------------------------------------------------------------------- #

def test_the_meter_is_idle_and_unmeasured_before_any_call(store):
    speed = store.speed_now()
    assert speed["phase"] == "idle" and speed["calls"] == 0 and speed["running"] == 0
    assert speed["writing_tokens_per_s"] is speed["reading_tokens_per_s"] is speed["last_writing_tokens_per_s"] is None


def test_the_meter_shows_reading_then_writing_then_the_measured_speeds(store, clock):
    call = store.begin("qwen3:8b", "chat", True, 8192)
    clock.now += 0.2
    reading = store.speed_now()
    assert reading["phase"] == "reading" and reading["running"] == 1 and reading["model"] == "qwen3:8b"
    for _ in range(30):
        clock.now += 0.04
        call.piece()
    writing = store.speed_now()
    assert writing["phase"] == "writing" and writing["writing_tokens_per_s"] == 10.0       # 30 pieces in the 3 s window
    call.final = LLAMA_FINAL
    call.end("llama-server")
    clock.now += 10
    after = store.speed_now()
    assert after["phase"] == "idle" and after["writing_tokens_per_s"] is None
    assert after["reading_tokens_per_s"] == 500.0 and after["reading_tokens"] == 200       # 200 fresh / 0.4 s
    assert after["last_writing_tokens_per_s"] == 40.0 and after["calls"] == 1              # 10 tokens / 0.25 s
    assert after["idle_s"] is not None and after["model"] == "qwen3:8b"


def test_a_call_without_a_prompt_time_keeps_the_previous_reading_speed(store, clock):
    stream(store, clock, final=LLAMA_FINAL)
    stream(store, clock, final=None)                       # an engine that reports nothing: no reading speed
    assert store.speed_now()["reading_tokens_per_s"] == 500.0
