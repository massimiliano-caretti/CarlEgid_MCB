"""
Time to first token estimated before a turn's request is sent (engine/agents/loop/prefill_budget.py, agent.first_token_
budget_s). Measured 2026-12-19: a model reading ~35-48 prompt tokens/s (experts in RAM) got a 55k-token prompt, ~19 min
before the first token; the stall guard aborted it at 600 s.

  1. a fast model, or an unknown speed: nothing changes (the same request, no compaction, no route);
  2. a slow model over the budget: the history is compacted to what it reads in time (once), the request built again;
  3. even the fixed part too big (or still over after the compaction): the turn goes to the fast model, CarlEgid's
     own copy of the slow one freed first; no faster model, or one not fast enough either: sent as it is;
  4. a warm chat reads only what follows its cached part; the speed comes from the planner or the speed store.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.loop import model_stall, prefill_budget
from engine.agents.loop.prefill_budget import COMPACTED, DONE, MIN_SAMPLES, review
from engine.llm.catalogue.model_registry import ModelInfo

SLOW = ModelInfo(name="slow:moe", capabilities=["tools"], context_length=131072)
FAST = ModelInfo(name="fast:4b", capabilities=["tools"], context_length=262144)
SYSTEM = {"role": "system", "content": "You are CarlEgid. " * 200}         # ~1k tokens


def run(coroutine):
    return asyncio.run(coroutine)


def chat(tokens: int) -> list[dict]:
    """The system prompt and a history of about `tokens` tokens."""
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": "parola " * 500}   # ~1000 tokens each
               for i in range(tokens // 1000)]
    return [SYSTEM, *history, {"role": "user", "content": "e adesso?"}]


class Loop:
    def __init__(self, speeds: dict[str, float], budget: float = 600, tools: int = 3000, stream: bool = True):
        self.events, self.statuses, self.freed, self.decisions = [], [], [], []
        planner = SimpleNamespace(prefill_speed=lambda name: speeds.get(name), memory_freed=lambda: None)
        self._services = SimpleNamespace(memory_planner=planner, ollama=SimpleNamespace(warm=None))
        self._config = SimpleNamespace(model=SLOW, stream_to_user=stream)
        self._transcript = SimpleNamespace(context_cap=0)
        self._trace = SimpleNamespace(event=lambda kind, text, problem=False: self.events.append((kind, text)))
        self._ctx = SimpleNamespace(status=self._status)
        self.task_recorder = SimpleNamespace(decision=lambda kind, text: self.decisions.append(kind))
        self._window_started, self._budget, self._tools = True, budget, tools

    async def _status(self, text):
        self.statuses.append(text)

    def _agent_setting(self, name, default):
        return self._budget if name == "first_token_budget_s" else default

    def _tools_tokens(self):
        return self._tools

    def _reply_tokens(self):
        return 2000

    def _adopt_model(self, model):
        self._config.model = model


@pytest.fixture
def lighter(monkeypatch):
    """The fast model the stall retry would choose; free_own_memory recorded."""
    target = {"model": FAST}
    freed = []

    async def lighter_model(loop):
        return target["model"]

    async def free_own_memory(services, model):
        freed.append(model)

    monkeypatch.setattr(model_stall, "lighter_model", lighter_model)
    monkeypatch.setattr(model_stall, "free_own_memory", free_own_memory)
    return target, freed


def test_a_fast_model_or_an_unknown_speed_changes_nothing(lighter):
    loop = Loop({SLOW.name: 2000.0})
    assert run(review(loop, chat(55000))) is False
    assert loop._transcript.context_cap == 0 and loop._config.model is SLOW and not loop.events
    assert 0 < loop.prefill_estimate_s < 600 and loop._prefill_stage == DONE
    unknown = Loop({})
    assert run(review(unknown, chat(55000))) is False and unknown.prefill_estimate_s == 0
    off = Loop({SLOW.name: 40.0}, budget=0)
    assert run(review(off, chat(55000))) is False and off._transcript.context_cap == 0
    background = Loop({SLOW.name: 40.0}, stream=False)                    # not a chat turn: as before
    assert run(review(background, chat(55000))) is False


def test_a_slow_model_over_the_budget_gets_its_history_compacted_once(lighter):
    loop = Loop({SLOW.name: 40.0})                                        # 40 tok/s x 600 s x 0.8 = 19200 tokens
    assert run(review(loop, chat(55000))) is True
    cap = loop._transcript.context_cap
    assert 19200 < cap < 30000 and loop._prefill_stage == COMPACTED and not loop._window_started
    assert loop.events[0][0] == "prefill_budget" and "~" in loop.events[0][1] and loop.statuses
    assert loop._config.model is SLOW and not lighter[1]
    assert loop.prefill_estimate_s > 600                                  # the estimate of what was reviewed
    assert run(review(loop, chat(15000))) is False                        # built again: now it fits
    assert loop._prefill_stage == DONE and 0 < loop.prefill_estimate_s <= 600


def test_a_fixed_part_too_big_goes_to_the_fast_model_after_freeing_the_slow_one(lighter):
    target, freed = lighter
    loop = Loop({SLOW.name: 40.0, FAST.name: 2000.0}, tools=18000)        # the tools alone are not read in time
    assert run(review(loop, chat(30000))) is True
    assert loop._config.model is FAST and freed == [SLOW.name] and loop._transcript.context_cap == 0
    assert loop.decisions == ["prefill_route"] and "routed to fast:4b" in loop.events[-1][1]
    still = Loop({SLOW.name: 40.0})
    run(review(still, chat(55000)))                                       # compacted, then still over: routed
    assert run(review(still, chat(55000))) is True and still._config.model is FAST


def test_no_faster_model_or_one_as_slow_sends_it_as_it_is(lighter):
    target, freed = lighter
    target["model"] = None
    loop = Loop({SLOW.name: 40.0}, tools=18000)
    assert run(review(loop, chat(30000))) is False and loop._config.model is SLOW
    target["model"] = FAST
    loop = Loop({SLOW.name: 40.0, FAST.name: 30.0}, tools=18000)
    assert run(review(loop, chat(30000))) is False and loop._config.model is SLOW and not freed
    assert loop.prefill_estimate_s > 600                                  # the stall guard waits for it


def test_a_warm_chat_reads_only_what_follows_its_cache(monkeypatch):
    warm = SimpleNamespace(is_warm=lambda conversation, model: True,
                           last_main=lambda conversation: SimpleNamespace(prompt_tokens=50000, output_tokens=1000))
    ollama = SimpleNamespace(warm=warm, dispatch=None)

    async def loaded_models():
        return [{"name": SLOW.name}]

    ollama.loaded_models = loaded_models
    assert run(prefill_budget.tokens_to_read(ollama, "c1", SLOW.name, 52000)) == 1000
    assert run(prefill_budget.tokens_to_read(ollama, None, SLOW.name, 52000)) == 52000
    warm.is_warm = lambda conversation, model: False
    assert run(prefill_budget.tokens_to_read(ollama, "c1", SLOW.name, 52000)) == 52000


def test_the_speed_comes_from_the_planner_else_the_store(monkeypatch):
    services = SimpleNamespace(memory_planner=SimpleNamespace(prefill_speed=lambda name: 48.0), settings=None)
    assert run(prefill_budget.prefill_speed(services, SLOW.name)) == 48.0
    services.memory_planner = SimpleNamespace(prefill_speed=lambda name: None)
    entries = {"cold_prefill_tps": 35.49, "cold_prefill_samples": 139, "prefill_tps": 400.0, "prefill_samples": 2}

    async def identity(services, model):
        return f"{model}+llamacpp"

    async def machine(services):
        return "cpu20-ram62g-gpu8g-x86_64"

    store = SimpleNamespace(entry=lambda key, where: dict(entries))
    monkeypatch.setattr("engine.llm.speeds.identity.identity", identity)
    monkeypatch.setattr("engine.llm.speeds.machine.current_machine", machine)
    monkeypatch.setattr("engine.llm.speeds.store.store_for", lambda services: store)
    monkeypatch.setattr("engine.llm.speeds.machine.cold_prefill_stats", lambda settings: True)
    assert run(prefill_budget.prefill_speed(services, SLOW.name)) == 35.49
    monkeypatch.setattr("engine.llm.speeds.machine.cold_prefill_stats", lambda settings: False)
    assert run(prefill_budget.prefill_speed(services, SLOW.name)) is None     # fewer than MIN_SAMPLES samples
    entries["prefill_samples"] = MIN_SAMPLES
    assert run(prefill_budget.prefill_speed(services, SLOW.name)) == 400.0
