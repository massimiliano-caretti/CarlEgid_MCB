"""
17 December: inkling-2-mini-base ran partly in RAM on an 8 GB GPU (prefill ~51 tok/s, decode ~14 tok/s) and the chat
turn's 300 s closed it "after 5 of 15 steps" (prefill 204 s, decode 131 s) before it could call its tool. Owner's rule:
a model call counts against the budget only at the speed of a normal model (agent.chat_turn_reference_prefill_tps /
_decode_tps), the rest is left out like a model load, up to an absolute cap (agent.chat_turn_max_seconds) that the
user's time on a permission dialog still does not count against. Fake clocks and numbers only: no model is loaded.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from engine.agents.loop import chat_budget
from engine.agents.runs.phase_split import PhaseTotals
from engine.llm.residency import model_waits
from engine.llm.residency.model_waits import ModelWaits
from engine.llm.speeds.inference_metrics import InferenceMetrics


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _meter(clock=None, prefill=1000, decode=30, on_wait=None) -> ModelWaits:
    return ModelWaits(clock=clock or Clock(), on_wait=on_wait, prefill_tps=prefill, decode_tps=decode)


def _loop(meter, seconds=300, cap=1200):
    turn = SimpleNamespace(chat_turn=True, started=time.monotonic(), effort="normal", must_answer=False,
                           model_waits=meter)
    agent = SimpleNamespace(chat_turn_seconds=seconds, chat_turn_max_seconds=cap)
    events = []
    trace = SimpleNamespace(event=lambda kind, text, **_: events.append((kind, text)))
    loop = SimpleNamespace(_ctx=SimpleNamespace(delegation=turn), _services=SimpleNamespace(
        settings=SimpleNamespace(agent=agent)), _config=SimpleNamespace(coding=False, stream_to_user=True,
                                                                        max_steps=15), _trace=trace, steps=5)
    return loop, turn, events


# ------------------------------------------------------------------ the counting, call by call
def test_a_normal_model_is_counted_as_it_is():
    meter = _meter()
    # 9568 new prompt tokens and 237 written in 12 s: faster than 1000 / 30 tok/s (17.5 s), nothing left out
    assert meter.model_time(12.0, 9568, 237) == 0.0
    assert meter.slow() == 0.0 and meter.excluded() == 0.0


def test_a_slow_models_extra_time_is_left_out():
    told = []
    meter = _meter(on_wait=lambda low, high: told.append((low, high)))
    # the live first call: 199.9 s of model time for 9568 new prompt tokens and 237 written
    left_out = meter.model_time(199.9, 9568, 237)
    assert abs(left_out - (199.9 - 9.568 - 7.9)) < 1e-6
    assert meter.slow() == left_out and meter.waited() == 0.0 and meter.excluded() == left_out
    assert told == []                                      # not a wait: the activity ledger keeps it as model time


def test_off_or_unknown_tokens_count_everything():
    assert _meter(prefill=0).model_time(200.0, 9568, 237) == 0.0
    assert _meter(decode=0).model_time(200.0, 9568, 237) == 0.0
    assert _meter().model_time(200.0, None, None) == 0.0          # no count reported: the speed is unknown
    assert ModelWaits().model_time(200.0, 10, 10) == 0.0         # a meter without reference speeds


def test_slow_time_and_waits_overlap_once():
    clock = Clock()
    meter = _meter(clock)
    meter.add(clock.now - 30.0, clock.now)                 # a parallel run's 30 s load ended now
    left_out = meter.model_time(50.0, 0, 0)                # zero tokens counted: 50 s left out, 30 of them already
    assert left_out == 20.0 and meter.waited() == 30.0 and meter.slow() == 20.0 and meter.excluded() == 50.0


def test_a_metered_call_reports_its_model_time_without_its_waits():
    clock = Clock()
    store = InferenceMetrics(clock=clock)
    meter = _meter(clock)
    token = model_waits.install(meter)
    try:
        call = store.begin("inkling")
        call.waited(5.0)                                   # 5 s for the GPU before the engine was asked
        clock.now += 230.0
        call.final = {"prompt_eval_count": 9568, "prompt_new_tokens": 9568, "eval_count": 237,
                      "load_duration": 25_000_000_000}     # Ollama loaded it for 25 s
        call.end("ollama")
    finally:
        model_waits._CURRENT.reset(token)
    # model time 230 - 5 - 25 = 200 s; counted 9.568 + 7.9 s; the 25 s load is a wait, not slow time
    assert abs(meter.slow() - (200.0 - 9.568 - 7.9)) < 0.01
    assert meter.waited() == 25.0


def test_no_turn_meter_no_effect():
    assert model_waits.note_model_time(500.0, 10, 10) == 0.0


# ------------------------------------------------------------------ the chat turn's budget
def test_the_slow_models_time_does_not_close_the_turn():
    meter = _meter()
    meter.model_time(320.0, 10524, 1876)                   # the live turn's calls together: 10.5 + 62.5 s counted
    loop, turn, _ = _loop(meter)
    turn.started -= 400.0                                  # 400 s of wall time, 247 of them a slow model's
    left, budget = chat_budget.time_left(loop)
    assert budget == 300.0 and 145.0 < left < 148.0
    assert not chat_budget.must_close(loop)
    turn.started -= 150.0
    assert chat_budget.must_close(loop)
    text = chat_budget.stop_text(loop)
    assert text.startswith("stopped by the time budget of the chat turn after 5 of 15 steps")
    assert "247 s of slow-model time not counted" in text


def test_the_absolute_cap_closes_the_turn_whatever_was_left_out():
    meter = _meter()
    meter.add(-600.0, 0.0)                                 # a 600 s model load, before the slow call
    meter.model_time(700.0, 0, 0)                          # and 700 s of a very slow model
    loop, turn, events = _loop(meter)
    turn.started -= 1150.0                                 # nothing of its own budget used, 50 s to the cap
    left, _ = chat_budget.time_left(loop)
    assert 49.0 < left <= 50.0
    assert not chat_budget.must_close(loop)
    turn.started -= 60.0
    assert chat_budget.time_left(loop)[0] == 0.0
    assert chat_budget.must_close(loop)
    assert events[-1] == ("chat_turn_closed", "absolute time cap of the chat turn reached")
    assert chat_budget.stop_text(loop) == ("stopped by the absolute 1200 s cap of the chat turn after 5 of 15 steps "
                                           "(600 s of waiting for the model and 700 s of slow-model time not counted)")
    assert chat_budget.retry_steps(loop) == 0


def test_the_cap_is_never_below_the_budget_and_0_is_no_cap():
    loop, turn, _ = _loop(_meter(), seconds=1500, cap=1200)
    turn.started -= 1300.0
    assert not chat_budget.must_close(loop)                # a 1500 s budget: the cap is 1500 s too
    meter = _meter()
    meter.add(0.0, 5000.0)
    loop, turn, _ = _loop(meter, cap=0)
    turn.started -= 5100.0
    assert not chat_budget.must_close(loop)                # cap off: as before, every wait left out


def test_the_users_time_on_a_permission_dialog_is_not_on_the_cap():
    meter = _meter()
    meter.add(0.0, 1000.0)
    loop, turn, _ = _loop(meter)
    turn.started -= 1100.0
    chat_budget.paused(loop, 600.0)                        # the user answered a permission after 10 minutes
    assert not chat_budget.must_close(loop)                # 500 s on the cap's clock, 0 s on the budget's
    turn.started -= 750.0
    assert chat_budget.must_close(loop)


def test_a_fast_models_turn_is_as_before():
    meter = _meter()
    meter.model_time(10.0, 9568, 237)
    loop, turn, _ = _loop(meter)
    turn.started -= 301.0
    assert chat_budget.must_close(loop)
    assert chat_budget.stop_text(loop) == "stopped by the time budget of the chat turn after 5 of 15 steps"


# ------------------------------------------------------------------ the phases
def test_the_phases_show_the_slow_model_time():
    totals = PhaseTotals()
    assert totals.summary()["slow_model_s"] is None
    assert totals.summary(slow_model_s=247.123)["slow_model_s"] == 247.12
