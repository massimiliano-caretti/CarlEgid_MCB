"""3a the beside lane's switched-off "model" path (engine/llm/residency/beside_lane.py, server.light_lane_beside: model;
the owner's "slot" path: test_beside_lane_slot.py), with fakes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.llm.catalogue.model_queue import ModelQueue
from engine.llm.residency import beside_lane

GB = 1024 ** 3
REQUEST = SimpleNamespace(plan_mode=False, autonomous=False, attachments=None, user_id="second")
CODER, CHAT, SMALL = "qwen3-coder:30b", "lfm2.5:24b", "qwen3.5:4b"


class Residency:
    """can_coexist: True only for the pairs listed (the 8 GB GPU of the measure: lfm2.5 never fits beside the coder)."""

    def __init__(self, fits=((CODER, SMALL),), unknown=()):
        self.fits, self.unknown, self.asked = {frozenset(pair) for pair in fits}, set(unknown), []

    async def can_coexist(self, models):
        self.asked.append(tuple(models))
        if set(models) & self.unknown:
            return None
        return frozenset(models) in self.fits or len(set(models)) <= 1


class Models:
    def __init__(self, installed=(CHAT, SMALL, CODER)):
        self.installed = set(installed)

    async def get(self, name):
        return SimpleNamespace(name=name, size_bytes=3 * GB, source="ollama") if name in self.installed else None


def _services(queue, beside="model", fast=SMALL, lane_model="", models=None, beside_models=None):
    server = SimpleNamespace(light_lane_beside=beside, light_lane_model=lane_model,
                             light_lane_beside_models=beside_models or [])
    settings = SimpleNamespace(server=server, router=SimpleNamespace(fast_model=fast))
    return SimpleNamespace(settings=settings, model_queue=queue, models=models or Models())


def _turn(text="che ore sono a Tokyo?", model=CHAT):
    return SimpleNamespace(user_text=text, complex_task=False, agent_def=None, conversation_id="c2", recorder=None,
                           model=SimpleNamespace(name=model, size_bytes=14 * GB), beside_lane="")


def _with_coding_turn(queue, body):
    """body() run while another client's coding turn holds the coder."""
    async def scenario():
        ticket = await queue.acquire(CODER, "first", conversation_id="c1")
        try:
            return await body()
        finally:
            await queue.release(ticket)
    return asyncio.run(scenario())


def _reroute(services, turn, coding=False, project=False):
    return beside_lane.reroute(services, turn, REQUEST, coding=coding, project=project)


def test_a_light_question_behind_a_coding_turn_goes_to_a_small_model_beside_it_and_starts_at_once():
    queue = ModelQueue(Residency(), scope=lambda: "chats", recheck_s=0.01, max_wait_s=lambda: 30.0)
    services, turn = _services(queue), _turn()

    async def body():
        moved = await _reroute(services, turn)
        queued = []
        ticket = await asyncio.wait_for(queue.acquire(turn.model.name, REQUEST.user_id, conversation_id="c2",
                                                      on_queued=lambda *args: _note(queued, args)), timeout=1.0)
        running = queue.snapshot()["running"]
        await queue.release(ticket)
        return moved, queued, running
    moved, queued, running = _with_coding_turn(queue, body)
    assert moved and turn.model.name == SMALL and turn.beside_lane == CODER
    assert queued == [] and {entry["model"] for entry in running} == {CODER, SMALL}   # seen by later turns too


async def _note(found, args):
    found.append(args)


def test_without_the_lane_the_same_question_waits_for_the_coding_turn():
    queue = ModelQueue(Residency(), scope=lambda: "chats", recheck_s=0.01, max_wait_s=lambda: 30.0)
    turn = _turn()

    async def body():
        moved = await _reroute(_services(queue, beside="off"), turn)
        try:
            await asyncio.wait_for(queue.acquire(turn.model.name, REQUEST.user_id, conversation_id="c2"), timeout=0.2)
            return moved, False
        except asyncio.TimeoutError:
            return moved, True
    moved, waited = _with_coding_turn(queue, body)
    assert not moved and turn.model.name == CHAT and waited


def test_no_lane_when_the_fit_cannot_be_told_or_is_refused():
    for residency in (Residency(fits=()), Residency(unknown={SMALL})):
        queue = ModelQueue(residency, scope=lambda: "chats")
        turn = _turn()
        assert not _with_coding_turn(queue, lambda: _reroute(_services(queue), turn))
        assert turn.model.name == CHAT and turn.beside_lane == ""


def test_no_lane_for_a_heavy_turn_nothing_to_wait_for_or_no_candidate():
    queue = ModelQueue(Residency(), scope=lambda: "chats")
    for kwargs in ({"coding": True}, {"project": True}):
        turn = _turn()
        assert not _with_coding_turn(queue, lambda: _reroute(_services(queue), turn, **kwargs))
    long_turn = _turn(" ".join(["parola"] * 41))
    assert not _with_coding_turn(queue, lambda: _reroute(_services(queue), long_turn))
    assert not asyncio.run(_reroute(_services(queue), _turn()))                     # nobody else running
    for services in (_services(queue, fast=""), _services(queue, models=Models(installed=(CHAT, CODER)))):
        turn = _turn()
        assert not _with_coding_turn(queue, lambda: _reroute(services, turn))     # no candidate installed


def test_the_candidates_listed_first_and_the_first_that_fits_wins():
    settings = SimpleNamespace(server=SimpleNamespace(light_lane_beside_models=[], light_lane_model="gemma3:4b"),
                               router=SimpleNamespace(fast_model=SMALL))
    assert beside_lane.candidates(settings, CHAT) == [SMALL, "gemma3:4b"]
    assert beside_lane.candidates(settings, SMALL) == ["gemma3:4b"]                  # never the turn's own model
    settings.server.light_lane_beside_models = ["phi4-mini", SMALL]
    assert beside_lane.candidates(settings, CHAT) == ["phi4-mini", SMALL]

    queue = ModelQueue(Residency(fits=((CODER, "gemma3:4b"),)), scope=lambda: "chats")
    services = _services(queue, lane_model="gemma3:4b", models=Models(installed=(CHAT, SMALL, CODER, "gemma3:4b")))
    turn = _turn()
    assert _with_coding_turn(queue, lambda: _reroute(services, turn)) and turn.model.name == "gemma3:4b"


def test_fits_beside_is_stricter_than_the_queue():
    queue = ModelQueue(Residency(unknown={SMALL}), scope=lambda: "chats")

    async def body():
        return (await queue.fits_beside(SMALL, "second", "c2"), await queue.would_wait(SMALL, "second", "c2"),
                await queue.fits_beside(CODER, "second", "c2"))
    beside, waits_for, same = _with_coding_turn(queue, body)
    assert beside == "" and waits_for == ""        # the queue lets an unknown fit run; the lane does not take it
    assert same == ""                              # the busy model itself: nothing to run beside
    assert asyncio.run(ModelQueue(None).fits_beside(SMALL, "second")) == ""
    assert asyncio.run(ModelQueue(Residency(), enabled=lambda: False).fits_beside(SMALL, "second")) == ""
