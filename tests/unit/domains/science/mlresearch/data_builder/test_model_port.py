"""
engine/domains/science/mlresearch/data_builder/model_port.py: which model a recipe calls, how many calls at once, the
chat first, and a call stopped by a chat turn made again (every service faked: no model, no GPU).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.data_builder import model_port
from engine.llm.residency import quiet
from engine.llm.residency.side_calls import SideCallYielded


def _settings(batch="", default="qwen3.5:4b", fast="qwen3.5:2b"):
    return SimpleNamespace(batch_jobs=SimpleNamespace(model=batch), ollama=SimpleNamespace(default_model=default),
                           router=SimpleNamespace(fast_model=fast))


class _Remote:
    def is_remote(self, name):
        return name.startswith("cloud/")


def test_the_model_is_the_recipe_s_else_the_batch_one_else_the_default():
    port = model_port.LocalModels(SimpleNamespace(settings=_settings(batch="batch:1b"), remote_models=_Remote()))
    assert port.resolve("recipe:7b", False) == "recipe:7b"
    assert port.resolve("", False) == "batch:1b"
    assert model_port.LocalModels(SimpleNamespace(settings=_settings())).resolve("", False) == "qwen3.5:4b"
    assert model_port.LocalModels(SimpleNamespace(settings=_settings(default="auto"))).resolve("", False) == \
        "qwen3.5:2b"
    with pytest.raises(model_port.ModelRefused):
        model_port.LocalModels(SimpleNamespace(settings=_settings(default=""))).resolve("", False)
    with pytest.raises(model_port.ModelRefused):
        port.resolve("cloud/big", False)
    assert port.resolve("cloud/big", True) == "cloud/big"


def test_one_slot_is_always_left_to_the_chat(monkeypatch):
    from engine.llm.residency import parallel_slot

    port = model_port.LocalModels(SimpleNamespace())
    monkeypatch.setattr(parallel_slot, "server_slots", lambda services, model: 4)
    assert port.concurrency("m") == 3
    monkeypatch.setattr(parallel_slot, "server_slots", lambda services, model: 1)
    assert port.concurrency("m") == 1

    def broken(services, model):
        raise RuntimeError("no server")

    monkeypatch.setattr(parallel_slot, "server_slots", broken)
    assert port.concurrency("m") == 1


class _Residency:
    def __init__(self, turn=False, cache=False, idle=True, fits=True, enabled=True):
        self.turn_active, self.cache, self.idle, self.fits, self.enabled = turn, cache, idle, fits, enabled
        self.side_calls = None

    async def cache_at_stake(self, model):
        return self.cache

    def is_idle(self):
        return self.idle

    async def fits_alongside(self, model):
        return self.fits


@pytest.mark.parametrize("residency, gpu, busy", [
    (None, None, False),
    (_Residency(enabled=False), None, False),
    (_Residency(), None, False),
    (_Residency(turn=True), None, True),
    (_Residency(cache=True), None, True),
    (_Residency(idle=False, fits=False), None, True),
    (_Residency(idle=False, fits=True), None, False),
    (_Residency(), SimpleNamespace(generation_busy=True), True),
    (_Residency(), SimpleNamespace(background_holders=["finetune"]), True),
])
def test_a_recipe_waits_for_the_chat_the_gpu_and_the_cache(residency, gpu, busy, monkeypatch):
    monkeypatch.setattr(quiet, "active", lambda now=None: False)
    services = SimpleNamespace(residency=residency, gpu=gpu, ollama=SimpleNamespace())
    assert asyncio.run(model_port.LocalModels(services)._busy("m")) is busy


def test_a_benchmark_s_quiet_time_holds_the_recipe(monkeypatch):
    monkeypatch.setattr(quiet, "active", lambda now=None: True)
    services = SimpleNamespace(residency=None, ollama=SimpleNamespace())
    assert asyncio.run(model_port.LocalModels(services)._busy("m")) is True


def test_chat_first_waits_while_busy(monkeypatch):
    port = model_port.LocalModels(SimpleNamespace())
    states, seen = [True, True, False], []

    async def busy(model):
        seen.append(port.waiting)
        return states.pop(0)

    monkeypatch.setattr(port, "_busy", busy)
    monkeypatch.setattr(model_port, "POLL_S", 0)
    asyncio.run(port.chat_first("m"))
    assert seen == [False, True, True] and port.waiting is False


class _SideCalls:
    def __init__(self, stops):
        self.stops = stops

    async def run(self, model, job):
        if self.stops:
            self.stops -= 1
            raise SideCallYielded()
        return await job()


def test_a_call_stopped_by_a_chat_turn_is_made_again(monkeypatch):
    asked = []

    async def chat(model, messages, think, options, format):
        asked.append((model, think, options, format))
        return {"content": "four words of reply"}

    residency = _Residency()
    residency.side_calls = _SideCalls(stops=2)
    monkeypatch.setattr(quiet, "active", lambda now=None: False)
    port = model_port.LocalModels(SimpleNamespace(residency=residency, gpu=None, ollama=SimpleNamespace(chat=chat)))
    reply = asyncio.run(port.chat("m", [{"role": "user", "content": "hello there"}], {"temperature": 0}, {"type": "x"}))
    assert reply.text == "four words of reply" and reply.prompt_tokens > 0 and reply.reply_tokens > 0
    assert port.yielded == 2 and asked == [("m", False, {"temperature": 0}, {"type": "x"})]


def test_a_call_without_residency_runs_directly(monkeypatch):
    async def chat(model, messages, think, options, format):
        return None

    monkeypatch.setattr(quiet, "active", lambda now=None: False)
    port = model_port.LocalModels(SimpleNamespace(gpu=None, ollama=SimpleNamespace(chat=chat)))
    reply = asyncio.run(port.chat("m", [{"role": "user"}], {}))
    assert reply.text == "" and reply.reply_tokens == 0 and reply.seconds >= 0
