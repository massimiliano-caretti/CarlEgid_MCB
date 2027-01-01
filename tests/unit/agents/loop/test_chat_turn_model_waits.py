"""
17 December: inkling-2-mini-base was cold, its llama-server took 85 s to start inside the first model call, and the
chat turn's 300 s closed the turn "after 2 of 15 steps" before the model reached the tool asked for. The time a turn
waits for its model to load or start (or for the GPU) is not its work: its clock moves on by it, like the user's time
on a permission dialog. Fake backends and clocks only: no model is loaded.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from engine.agents.loop import chat_budget
from engine.llm.backends.call_metering import metered_stream
from engine.llm.residency import model_waits
from engine.llm.residency.model_waits import ModelWaits
from engine.llm.speeds import inference_metrics


def _loop(seconds=300, meter=None, coding=False):
    turn = SimpleNamespace(chat_turn=not coding, started=time.monotonic(), effort="normal", must_answer=False,
                           model_waits=meter)
    settings = SimpleNamespace(agent=SimpleNamespace(chat_turn_seconds=seconds))
    events = []
    trace = SimpleNamespace(event=lambda kind, text, **_: events.append((kind, text)))
    loop = SimpleNamespace(_ctx=SimpleNamespace(delegation=turn), _services=SimpleNamespace(settings=settings),
                           _config=SimpleNamespace(coding=coding, stream_to_user=True, max_steps=15), _trace=trace,
                           steps=2)
    return loop, turn, events


class FakeColdBackend:
    """A backend whose first call starts its server (`start_s` seconds, reported as llamacpp/backend.py does)."""

    served_by = {"inkling": "llamacpp"}

    def __init__(self, start_s: float):
        self.start_s = start_s

    @metered_stream
    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        if self.start_s:
            inference_metrics.note_load(self.start_s)     # _acquire: "this call started the server"
            self.start_s = 0.0
        yield {"message": {"content": "ok"}}
        yield {"done": True, "message": {}, "eval_count": 1, "prompt_eval_count": 10}


def _call(backend: FakeColdBackend) -> None:
    async def read():
        async for _ in backend.chat_stream("inkling", [{"role": "user", "content": "hi"}]):
            pass
    asyncio.run(read())


def _installed(meter):
    return model_waits.install(meter)


def test_a_cold_start_does_not_shorten_the_turns_budget():
    meter = ModelWaits()
    loop, turn, events = _loop(meter=meter)
    token = _installed(meter)
    try:
        _call(FakeColdBackend(start_s=85.0))
    finally:
        model_waits._CURRENT.reset(token)
    assert meter.waited() == 85.0
    turn.started -= 290.0                                  # 290 s since the start, 85 of them the start-up
    left, budget = chat_budget.time_left(loop)
    assert budget == 300.0 and 90.0 < left < 96.0
    assert not chat_budget.must_close(loop)
    turn.started -= 100.0                                  # its own 300 s are over now
    assert chat_budget.must_close(loop)
    assert "85 s of waiting for the model not counted" in chat_budget.stop_text(loop)


def test_a_warm_model_changes_nothing():
    meter = ModelWaits()
    loop, turn, _ = _loop(meter=meter)
    token = _installed(meter)
    try:
        _call(FakeColdBackend(start_s=0.0))
    finally:
        model_waits._CURRENT.reset(token)
    assert meter.waited() == 0.0
    turn.started -= 301.0
    assert chat_budget.time_left(loop)[0] == 0.0
    assert chat_budget.must_close(loop)
    assert chat_budget.stop_text(loop) == "stopped by the time budget of the chat turn after 2 of 15 steps"


def test_a_turn_without_a_meter_is_as_before():
    loop, turn, _ = _loop(meter=None)
    turn.started -= 100.0
    assert 199.0 < chat_budget.time_left(loop)[0] <= 200.0


def test_a_permission_pause_still_moves_the_clock_beside_the_model_waits():
    meter = ModelWaits()
    loop, turn, _ = _loop(meter=meter)
    meter.add(0.0, 85.0)
    turn.started -= 85.0 + 548.0 + 100.0                   # start-up, a 9-minute dialog, 100 s of work
    chat_budget.paused(loop, 548.0)
    assert 199.0 < chat_budget.time_left(loop)[0] <= 200.0


def test_parallel_delegated_runs_waiting_for_the_same_start_count_it_once():
    meter = ModelWaits()
    loop, turn, _ = _loop(meter=meter)

    async def delegated():
        model_waits.note(85.0)

    async def turn_task():
        model_waits.install(meter)
        await asyncio.gather(delegated(), delegated())

    asyncio.run(turn_task())
    assert 84.9 < meter.waited() < 85.2
    turn.started -= 300.0
    assert 80.0 < chat_budget.time_left(loop)[0] < 86.0


def test_the_best_of_n_time_share_leaves_the_model_waits_out_too():
    meter = ModelWaits()
    loop, _, _ = _loop(meter=meter, coding=True)            # a coding turn: no chat budget, its attempt share only
    loop.attempt_deadline = time.monotonic() - 10.0        # over by 10 s ...
    assert chat_budget.must_close(loop)
    meter.add(0.0, 60.0)                                   # ... but 60 s of it was a model start-up
    loop._closed_by_attempt_time = False
    assert not chat_budget.must_close(loop)


def test_a_real_chat_turn_installs_its_meter_for_the_model_calls(services, tmp_path, monkeypatch):
    """Through the real ChatRunner (a scripted model): the model call sees the turn's meter, a start-up it reports is
    credited once, and the meter is gone outside the turn."""
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.domains.framework.test_framework_on_demand import _turn

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    meters = []
    stream = services.ollama.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        meters.append(model_waits.current())
        if len(meters) == 1:
            inference_metrics.note_load(85.0)          # the first call started the model's server
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "ciao, come stai?", scripts=[{"message": {"content": "Bene, grazie!"}, "done": True}])
    assert meters and meters[0] is not None and all(meter is meters[0] for meter in meters)
    assert meters[0].waited() == 85.0
    assert model_waits.current() is None
