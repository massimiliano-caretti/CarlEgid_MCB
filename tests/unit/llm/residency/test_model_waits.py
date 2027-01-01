"""
A turn's waits for its model (engine/llm/residency/model_waits.py): the union of the waits, so parallel delegated runs
waiting for the same start-up count it once; the meters every backend already feeds report into it (the GPU
coordinator's wait, a llama-server the call started, Ollama's own load_duration); without a turn's meter nothing
happens. Fake clocks only: no model, no GPU.
"""

from __future__ import annotations

import asyncio

from engine.llm.residency import model_waits
from engine.llm.residency.model_waits import ModelWaits
from engine.llm.speeds import inference_metrics
from engine.llm.speeds.inference_metrics import CURRENT, InferenceMetrics


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_overlapping_waits_count_once_and_each_new_piece_is_passed_on():
    seen = []
    meter = ModelWaits(clock=Clock(), on_wait=lambda start, end: seen.append((start, end)))
    assert meter.add(10.0, 95.0) == 85.0                  # the main run starts the server
    assert meter.add(20.0, 95.0) == 0.0                   # a delegated run waited for the same start
    assert meter.add(5.0, 12.0) == 5.0                    # reported late, partly covered
    assert meter.add(100.0, 110.0) == 10.0
    assert meter.waited() == 100.0
    assert seen == [(10.0, 95.0), (5.0, 10.0), (100.0, 110.0)]


def test_a_gap_between_two_waits_is_filled_once():
    meter = ModelWaits(clock=Clock())
    meter.add(0.0, 10.0)
    meter.add(20.0, 30.0)
    assert meter.add(5.0, 25.0) == 10.0                   # only 10..20 is new
    assert meter.waited() == 30.0


def test_a_short_wait_is_a_model_already_loaded():
    meter = ModelWaits(clock=Clock())
    assert meter.add(0.0, 0.1) == 0.0
    assert meter.waited() == 0.0


def test_nothing_is_noted_without_a_turns_meter():
    token = model_waits.install(None)
    try:
        assert model_waits.note(85.0) == 0.0
    finally:
        model_waits._CURRENT.reset(token)


def test_note_ends_now_or_ago_on_the_meters_clock():
    clock = Clock(500.0)
    meter = ModelWaits(clock=clock)
    token = model_waits.install(meter)
    try:
        assert model_waits.note(30.0, ago=20.0) == 30.0
        assert meter._spans == [(450.0, 480.0)]
        assert model_waits.note("x") == 0.0               # never raises on a bad value
    finally:
        model_waits._CURRENT.reset(token)


def test_the_delegated_runs_tasks_share_the_turns_meter():
    meter = ModelWaits(clock=Clock())

    async def delegated(seconds: float) -> None:
        model_waits.note(seconds)                         # the same clock instant: the same start-up

    async def turn() -> None:
        model_waits.install(meter)
        await asyncio.gather(delegated(40.0), delegated(40.0), delegated(10.0))

    asyncio.run(turn())
    assert meter.waited() == 40.0


def test_the_backends_meters_report_into_the_turns_meter():
    clock = Clock()
    meter = ModelWaits(clock=clock)
    token = model_waits.install(meter)
    try:
        inference_metrics.note_load(85.0)                 # a llama-server this call started (llamacpp/backend.py)
        clock.now += 100.0
        inference_metrics.note_wait(12.0)                 # GpuCoordinator.shared waited for a generation
        inference_metrics.note_wait(0.001)                # a free GPU: nothing
    finally:
        model_waits._CURRENT.reset(token)
    assert meter.waited() == 97.0


def test_ollamas_own_load_is_placed_after_the_gpu_wait_at_the_calls_start():
    store_clock, clock = Clock(10.0), Clock(1000.0)
    store = InferenceMetrics(clock=store_clock, wall=lambda: 0.0)
    meter = ModelWaits(clock=clock)
    token = model_waits.install(meter)
    try:
        call = store.begin("qwen3.5:4b", "chat", True, None)
        call_token = CURRENT.set(call)
        call.waited(2.0)
        store_clock.now += 60.0                           # the call lasted 60 s, 30 of them loading the model
        clock.now += 60.0
        call.final = {"load_duration": 30 * 10**9, "prompt_eval_count": 10, "eval_count": 5}
        CURRENT.reset(call_token)
        call.end("ollama")
    finally:
        model_waits._CURRENT.reset(token)
    assert meter.waited() == 30.0
    assert meter._spans == [(1002.0, 1032.0)]


def test_a_warm_ollama_call_and_a_load_already_reported_add_nothing():
    store = InferenceMetrics(clock=Clock(10.0), wall=lambda: 0.0)
    meter = ModelWaits(clock=Clock())
    token = model_waits.install(meter)
    try:
        warm = store.begin("qwen3.5:4b", "chat", True, None)
        warm.final = {"load_duration": 20 * 10**6}        # 0.02 s: already loaded
        warm.end("ollama")
        started = store.begin("inkling", "chat", True, None)
        started.load_s = 85.0                              # reported by the backend itself (note_load)
        started.final = {"load_duration": 85 * 10**9}
        started.end("llama-server")
    finally:
        model_waits._CURRENT.reset(token)
    assert meter.waited() == 0.0
