"""
Model of a delegated run by its measured tool-call reliability (engine/agents/delegation/budget.py reliable_choice /
run_model_choice, agent.run_model_by_reliability; the model-reliability part of the Agent Gate item):

  - off (the default): the candidate as chosen, then the residency rule exactly as before;
  - on: the chat's loaded model replaces an unreliable candidate (one INFO line names both), a candidate at least as
    reliable stays, a fixed model (agent.specialists.<name>.model, a custom agent's own model) is never replaced, a
    chosen model that is unknown or has no tools keeps the candidate, a residency that cannot be read counts only
    the chat's model as loaded;
  - a real sub-agent run (specialist runner, scripted model) goes through run_model_choice with the agent's name,
    and with the setting off its requests are byte-identical to the behaviour before.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from types import SimpleNamespace

import pytest

from engine.agents.delegation import budget
from engine.agents.strategy import strategy_budget
from engine.llm.catalogue import tool_reliability as tr
from tests.unit.agents.chat.test_agents_turns import stable

MACHINE = "test-machine"


@pytest.fixture()
def machine(monkeypatch):
    monkeypatch.setattr("engine.llm.speeds.machine._MACHINE", [MACHINE])
    tr.forget_stores()
    yield MACHINE
    tr.forget_stores()


class Residency:
    def __init__(self, loaded, fits=True, broken=False):
        self._loaded, self.fits, self.broken = list(loaded), fits, broken

    async def loaded(self):
        if self.broken:
            raise RuntimeError("no /api/ps")
        return [SimpleNamespace(name=name, is_embedding=False) for name in self._loaded]

    async def is_resident(self, name):
        return name in self._loaded

    async def fits_alongside(self, name):
        return self.fits


def _model(name, tools=True, source="ollama"):
    return SimpleNamespace(name=name, has_tools=tools, source=source)


def _services(tmp_path, models, loaded=("chat:4b",), **agent):
    defaults = {"tool_call_telemetry": True, "tool_reliability_window": 200, "tool_reliability_min_calls": 10,
                "run_model_by_reliability": True, "run_model_min_reliability": 0.6, "run_model_may_evict": False,
                "delegation_model_residency": True, "specialists": {}}
    defaults.update(agent)

    async def get(name):
        return models.get(name)

    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**defaults),
                                                    paths=SimpleNamespace(data_dir=tmp_path)),
                           residency=Residency(loaded), models=SimpleNamespace(get=get))


def _seed(services, model, called, total):
    store = tr.store_for(services)
    for index in range(total):
        store.record(model, MACHINE, index < called)


def test_reliable_choice_replaces_an_unreliable_candidate_only_when_on(tmp_path, machine, caplog):
    chat, big = _model("chat:4b"), _model("big:30b")
    services = _services(tmp_path, {"chat:4b": chat, "big:30b": big})
    _seed(services, "chat:4b", 8, 10)                 # 0.8, loaded
    _seed(services, "big:30b", 2, 10)                 # 0.2: the abliterated case

    with caplog.at_level(logging.INFO, logger="engine.agents.delegation.budget"):
        assert asyncio.run(budget.reliable_choice(services, big, "chat:4b", "physics")) == (chat, "big:30b")
    assert "Agent physics runs on chat:4b instead of big:30b: measured tool-call reliability 0.80 vs 0.20" in caplog.text
    # run_model_choice: the reliability choice, then the residency rule (the chat's model is resident: nothing avoided)
    assert asyncio.run(budget.run_model_choice(services, big, "chat:4b", "normal", agent="physics")) == (chat, "")
    # Off: today's choice (big fits alongside: the residency rule keeps it too)
    services.settings.agent.run_model_by_reliability = False
    assert asyncio.run(budget.reliable_choice(services, big, "chat:4b", "physics")) == (big, "")
    assert asyncio.run(budget.run_model_choice(services, big, "chat:4b", "normal", agent="physics")) == (big, "")
    services.residency.fits = False
    assert asyncio.run(budget.run_model_choice(services, big, "chat:4b", "normal", agent="physics")) == (chat, "big:30b")


def test_reliable_choice_keeps_the_candidate_when_it_should(tmp_path, machine):
    chat, big, other = _model("chat:4b"), _model("big:30b"), _model("other:14b")
    services = _services(tmp_path, {"chat:4b": chat, "big:30b": big, "other:14b": other}, loaded=("chat:4b", "big:30b"))
    _seed(services, "chat:4b", 8, 10)
    _seed(services, "big:30b", 9, 10)
    _seed(services, "other:14b", 10, 10)
    run = lambda candidate, **kw: asyncio.run(budget.reliable_choice(services, candidate, "chat:4b", "physics", **kw))  # noqa: E731
    assert run(big) == (big, "")                                   # loaded and the most reliable: stays
    assert run(None) == (None, "")
    # A fixed model: a custom agent's own model, or the owner's agent.specialists setting
    _seed(services, "big:30b", 0, 10)                              # the window: 20 samples, 9 of 20 called = 0.45
    assert run(big, fixed=True) == (big, "")
    services.settings.agent.specialists = {"physics": {"model": "big:30b"}}
    assert run(big) == (big, "")
    services.settings.agent.specialists = {}
    assert run(big) == (chat, "big:30b")
    # The chosen model must exist with tools on Ollama
    services.models = SimpleNamespace(get=lambda name: _missing())
    assert run(big) == (big, "")
    chat_no_tools = _model("chat:4b", tools=False)

    async def get(name):
        return {"chat:4b": chat_no_tools, "big:30b": big}.get(name)

    services.models = SimpleNamespace(get=get)
    assert run(big) == (big, "")
    # A residency that cannot be read: the chat's model still counts as loaded
    services.models = SimpleNamespace(get=_services(tmp_path, {"chat:4b": chat, "big:30b": big}).models.get)
    services.residency = Residency([], broken=True)
    assert run(big) == (chat, "big:30b")


async def _missing():
    return None


def test_specialist_run_goes_through_run_model_choice(services, tmp_path, monkeypatch):
    from engine.agents.delegation import model_policy
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.delegation.test_delegation import _context, _turn_state, setup

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    turn = _turn_state(request_text="Trova i prezzi dei biglietti per Salone del Libro")
    calls: list[tuple] = []
    original = budget.run_model_choice

    async def spy(services_, candidate, chat_model_name, effort, *, agent, fixed=False):
        calls.append((agent, fixed, getattr(candidate, "name", None), chat_model_name, effort))
        return await original(services_, candidate, chat_model_name, effort, agent=agent, fixed=fixed)

    monkeypatch.setattr(model_policy, "run_model_choice", spy)

    def run(context):
        fake.scripts = [{"message": {"content": "Prices: 20 EUR."}, "done": True}]
        start = len(seen)
        outcome = asyncio.run(run_specialist_outcome("researcher", "find ticket prices", context))
        # The requests of the run, with the chat id and the run number taken out (a new chat each time)
        return outcome, [re.sub(r"researcher-\d+", "researcher-N", stable(json.dumps(item, sort_keys=True), context.conversation_id))
                         for item in seen[start:]]

    outcome, before = run(_context(services, project, turn))
    assert outcome.status == "finished" and calls == [("researcher", False, "m-small", "m-small", "normal")]
    # Off by default, and on with nothing measured: the same run, byte-identical requests
    assert services.settings.agent.run_model_by_reliability is False
    assert run(_context(services, project, turn))[1] == before
    services.settings.agent.run_model_by_reliability = True
    assert run(_context(services, project, turn))[1] == before and len(calls) == 3
