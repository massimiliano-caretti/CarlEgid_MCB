"""
Preferred or required model of a sub-agent run (engine/agents/delegation/model_policy.py, audit 2026-10-14 item 3).

  - no requirement (the default): today's choice, the residency rule replaces a model that would need a swap;
  - model_required + wait: the required model runs, the swap is accepted and announced;
  - model_required + refuse: the run does not start, the reason names the setting (and a real run returns NO_MODEL
    without calling the model);
  - model_required + notice: today's replacement, announced;
  - a required model that is missing / without tools: refused (wait, refuse) or the chat's model with a notice;
  - a bad fallback reads as wait, model_required without a model is ignored.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.delegation import model_policy
from engine.agents.delegation.model_policy import NOTICE, REFUSE, WAIT, Requirement, choose_run_model, requirement

CHAT = SimpleNamespace(name="chat:4b", has_tools=True, source="ollama")
BIG = SimpleNamespace(name="big:30b", has_tools=True, source="ollama")
NO_TOOLS = SimpleNamespace(name="tiny:1b", has_tools=False, source="ollama")


class Residency:
    def __init__(self, resident=("chat:4b",), fits=False):
        self.resident, self.fits = set(resident), fits

    async def is_resident(self, name):
        return name in self.resident

    async def fits_alongside(self, name):
        return self.fits

    async def loaded(self):
        return [SimpleNamespace(name=name, is_embedding=False) for name in self.resident]


def _context(specialists, residency=None):
    models = {m.name: m for m in (CHAT, BIG, NO_TOOLS)}

    async def get(name):
        return models.get(name)

    settings = SimpleNamespace(agent=SimpleNamespace(specialists=specialists, delegation_model_residency=True,
                                                     run_model_by_reliability=False))
    services = SimpleNamespace(settings=settings, models=SimpleNamespace(get=get),
                               residency=residency or Residency())
    return SimpleNamespace(services=services, model_name="chat:4b")


def _choose(specialists, effort="normal", residency=None):
    return asyncio.run(choose_run_model("researcher", _context(specialists, residency), effort=effort))


def test_requirement_reading():
    settings = lambda conf: SimpleNamespace(agent=SimpleNamespace(specialists={"researcher": conf}))  # noqa: E731
    assert requirement(settings({"model": "big:30b"}), "researcher") == Requirement()
    assert requirement(settings({"model": "big:30b", "model_required": True}), "researcher") == \
        Requirement("big:30b", WAIT)
    assert requirement(settings({"model": "big:30b", "model_required": "yes", "model_fallback": "Refuse"}),
                       "researcher") == Requirement("big:30b", REFUSE)
    assert requirement(settings({"model": "big:30b", "model_required": True, "model_fallback": "sometimes"}),
                       "researcher").fallback == WAIT
    assert requirement(settings({"model_required": True}), "researcher") == Requirement()      # nothing to require
    # A custom agent: the model of its file when the setting has none
    assert requirement(settings({"model_required": True}), "researcher", "big:30b").model == "big:30b"
    assert requirement(SimpleNamespace(), "researcher") == Requirement()


def test_preference_is_todays_choice():
    choice = _choose({"researcher": {"model": "big:30b"}})
    assert (choice.model, choice.avoided, choice.refused, choice.notice) == (CHAT, "big:30b", "", "")
    choice = _choose({"researcher": {"model": "big:30b"}}, effort="deep")
    assert (choice.model, choice.avoided) == (BIG, "")


def test_required_wait_accepts_the_swap():
    choice = _choose({"researcher": {"model": "big:30b", "model_required": True}})
    assert choice.model is BIG and not choice.avoided and not choice.refused
    assert "model swap accepted" in choice.notice
    # Resident or fitting: no notice at all
    choice = _choose({"researcher": {"model": "big:30b", "model_required": True}}, residency=Residency(fits=True))
    assert (choice.model, choice.notice) == (BIG, "")


def test_required_refuse_and_notice():
    conf = {"model": "big:30b", "model_required": True, "model_fallback": REFUSE}
    choice = _choose({"researcher": conf})
    assert choice.model is None and "model_fallback: refuse" in choice.refused
    assert _choose({"researcher": conf}, effort="heavy").model is BIG          # a swap is accepted with heavy effort
    conf["model_fallback"] = NOTICE
    choice = _choose({"researcher": conf})
    assert (choice.model, choice.avoided, choice.refused) == (CHAT, "big:30b", "")


def test_required_model_missing_is_never_downloaded():
    for fallback in (WAIT, REFUSE):
        choice = _choose({"researcher": {"model": "absent:7b", "model_required": True, "model_fallback": fallback}})
        assert choice.model is None and "not installed" in choice.refused and "never downloads" in choice.refused
    choice = _choose({"researcher": {"model": "tiny:1b", "model_required": True}})
    assert "without tool support" in choice.refused
    choice = _choose({"researcher": {"model": "absent:7b", "model_required": True, "model_fallback": NOTICE}})
    assert choice.model is CHAT and "absent:7b" in choice.notice and not choice.refused


def test_required_model_skips_the_reliability_choice(monkeypatch):
    called = []

    async def spy(*args, **kwargs):
        called.append(args)
        return args[1], ""

    monkeypatch.setattr(model_policy, "run_model_choice", spy)
    _choose({"researcher": {"model": "big:30b", "model_required": True}}, residency=Residency(fits=True))
    assert called == []
    _choose({"researcher": {"model": "big:30b"}})
    assert len(called) == 1


def test_refused_run_does_not_call_the_model(services, tmp_path, monkeypatch):
    from engine.agents.delegation.outcome import NO_MODEL
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.delegation.test_delegation import _context as tool_context
    from tests.unit.agents.delegation.test_delegation import setup

    project, _runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.specialists = {"researcher": {"model": "absent:7b", "model_required": True,
                                                          "model_fallback": REFUSE}}
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("researcher", "find ticket prices", tool_context(services, project)))
    assert outcome.status == NO_MODEL and "absent:7b" in outcome.report and len(seen) == start
