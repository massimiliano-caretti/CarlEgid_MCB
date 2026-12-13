"""
agent.coding_agent_offers (engine/domains/framework/on_demand.py): a coding turn runs the Agent Gate only when the
user asks for an agent ("@name", "usa l'agente ...", "ask the ... agent") with the default "explicit"; "all" keeps
the gate of every turn. Bench 2026-12-12: an agent was offered as "autonomous" on every coding task, and the gate's
embedding added up to 40 s before the first step.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.domains.framework import on_demand
from engine.domains.framework import agent_gate


def _settings(mode=None):
    agent = SimpleNamespace() if mode is None else SimpleNamespace(coding_agent_offers=mode)
    return SimpleNamespace(agent=agent)


@pytest.mark.parametrize("text", ["@reviewer look at the diff", "usa l'agente reviewer per il bug",
                                  "ask the reviewer agent to check app.py"])
def test_explicit_requests_keep_the_gate(text):
    assert on_demand.coding_offers_wanted(_settings(), text)


@pytest.mark.parametrize("text", ["Fix the failing test in tests/test_recurrence.py",
                                  "Rinomina Customer in Client e aggiorna il README"])
def test_a_plain_coding_request_skips_the_gate(text):
    assert not on_demand.coding_offers_wanted(_settings(), text)
    assert not on_demand.coding_offers_wanted(_settings("explicit"), text)


def test_mode_all_keeps_the_gate_of_every_turn():
    assert on_demand.coding_offers_wanted(_settings("all"), "Fix the failing test")


def test_for_turn_skips_the_gate_on_a_plain_coding_turn(monkeypatch):
    calls = []

    async def gate(*args, **kwargs):
        calls.append(args)
        return ["offered"], "note"

    monkeypatch.setattr(agent_gate, "for_turn", gate)
    services = SimpleNamespace(settings=_settings())
    tools = ["read_file"]

    async def run(text, coding):
        return await on_demand.for_turn(services, None, "c1", text, tools, None, coding=coding)

    assert asyncio.run(run("Fix the bug in app.py", True)) == (tools, "")
    assert calls == []
    assert asyncio.run(run("Fix the bug in app.py", False)) == (["offered"], "note")      # not coding: as before
    assert asyncio.run(run("@reviewer fix the bug in app.py", True)) == (["offered"], "note")
    assert len(calls) == 2
