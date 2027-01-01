"""3a the CPU lane (engine/llm/residency/cpu_lane.py, server.light_lane, off by default)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.llm.catalogue.model_queue import ModelQueue
from engine.llm.residency import cpu_lane

GB = 1024 ** 3
REQUEST = SimpleNamespace(plan_mode=False, autonomous=False, attachments=None, user_id=None)


def _services(lane="auto", blocking="qwen3-coder:30b", lane_model="", running=()):
    class Queue:
        async def would_wait(self, model, user_id, conversation_id=None):
            return blocking

        def running_on(self, model):
            return sum(1 for name in running if name == model)

    class Models:
        async def get(self, name):
            return SimpleNamespace(name=name, size_bytes=3 * GB) if name == "qwen3.5:4b" else None

    settings = SimpleNamespace(server=SimpleNamespace(light_lane=lane, light_lane_model=lane_model))
    return SimpleNamespace(settings=settings, model_queue=Queue(), models=Models())


def _turn(text="che ore sono a Tokyo?", size=3 * GB, name="qwen3.5:4b"):
    return SimpleNamespace(user_text=text, complex_task=False, agent_def=None, conversation_id="c1", recorder=None,
                           model=SimpleNamespace(name=name, size_bytes=size), cpu_lane=False)


def _reroute(services, turn, coding=False, project=False):
    return asyncio.run(cpu_lane.reroute(services, turn, REQUEST, coding=coding, project=project))


def test_only_a_short_conversation_question_is_light():
    assert cpu_lane.light("che ore sono?", REQUEST, coding=False, project=False, complex_task=False, agent=False)
    for kwargs in ({"coding": True}, {"project": True}, {"complex_task": True}, {"agent": True}):
        assert not cpu_lane.light("che ore sono?", REQUEST, **{"coding": False, "project": False,
                                                                "complex_task": False, "agent": False, **kwargs})
    assert not cpu_lane.light(" ".join(["parola"] * 41), REQUEST, coding=False, project=False, complex_task=False,
                              agent=False)


def test_a_light_turn_that_would_wait_for_another_model_goes_to_the_cpu_and_back():
    turn = _turn()
    assert _reroute(_services(), turn) and turn.cpu_lane and turn.model.name == "qwen3.5:4b"
    assert cpu_lane.applied("qwen3.5:4b", {"num_ctx": 8192}) == {"num_ctx": 8192, "num_gpu": 0}
    cpu_lane.release("qwen3.5:4b")
    assert cpu_lane.applied("qwen3.5:4b", {"num_ctx": 8192}) == {"num_ctx": 8192}


def test_no_lane_when_off_nothing_to_wait_for_the_same_model_busy_or_no_small_model():
    assert not _reroute(_services(lane="off"), _turn())
    assert not _reroute(_services(blocking=""), _turn())
    assert not _reroute(_services(blocking="qwen3.5:4b"), _turn())                    # the same model: no lane
    big = _turn(name="lfm2.5:24b", size=14 * GB)
    assert not _reroute(_services(), big)                                              # too big, no lane model
    assert _reroute(_services(lane_model="qwen3.5:4b"), big) and big.model.name == "qwen3.5:4b"
    cpu_lane.release("qwen3.5:4b")
    assert not _reroute(_services(), _turn(), coding=True)


def test_the_lane_never_takes_a_model_a_running_turn_uses_on_the_gpu(caplog):
    """num_gpu 0 goes with the model's name: holding a model another turn runs would move that turn to the CPU too.
    The whole-request bench of 2026-12-08 ran its busy coding turn on the measured model itself: every light turn
    queued behind its own model and the lane never answered, with nothing in the log saying why."""
    caplog.set_level("INFO", logger=cpu_lane.__name__)
    assert not _reroute(_services(blocking="qwen3.5:4b", running=("qwen3.5:4b",)), _turn())
    assert "not used: qwen3.5:4b is busy" in caplog.text
    big = _turn(name="lfm2.5:24b", size=14 * GB)                 # its lane model is the busy one
    assert not _reroute(_services(blocking="qwen3.5:4b", lane_model="qwen3.5:4b", running=("qwen3.5:4b",)), big)
    assert big.model.name == "lfm2.5:24b" and not big.cpu_lane and not cpu_lane.on_cpu("qwen3.5:4b")
    own = _turn()                                                # "earlier turns" queued, its own model running
    assert not _reroute(_services(blocking="earlier turns", running=("qwen3.5:4b",)), own) and not own.cpu_lane
    assert "not used: qwen3.5:4b is running another turn" in caplog.text
    assert not _reroute(_services(), _turn(name="lfm2.5:24b", size=14 * GB))
    assert "lfm2.5:24b is too big for the CPU" in caplog.text
    free = _turn()                                               # another model busy, its own free: the lane
    assert _reroute(_services(running=("qwen3-coder:30b",)), free) and free.cpu_lane
    cpu_lane.release("qwen3.5:4b")


def test_the_queue_says_whom_a_turn_would_wait_for_without_queueing_it():
    class Residency:
        async def can_coexist(self, models):
            return False

    queue = ModelQueue(Residency(), scope=lambda: "users")
    assert asyncio.run(queue.would_wait("qwen3.5:4b", None)) == ""                    # nobody else: at once

    async def scenario():
        ticket = await queue.acquire("qwen3-coder:30b", "someone")
        found = await queue.would_wait("qwen3.5:4b", None)
        await queue.release(ticket)
        return found, queue.snapshot()
    found, snapshot = asyncio.run(scenario())
    assert found == "qwen3-coder:30b" and not snapshot.get("waiting")
