"""
The coding bench's paired arms (scripts/bench/harness_compare.py, I220): a chat request may set agent.evidence_ledger /
task_ledger / debug_experiment_gate for its own turn (engine/core/settings/agent_coding.turn_setting). Without them
the turn reads the settings exactly as before; with them only that turn changes, never the settings or the next turn.
Fakes only: a scripted model, no GPU.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from engine.agents.chat.turn_phases.loop_run import turn_switches
from engine.core.settings.agent_coding import TURN_SWITCHES, turn_setting


def _loop(overrides=None, **agent):
    return SimpleNamespace(_config=SimpleNamespace(agent_overrides=overrides or {}),
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**agent))))


def test_turn_setting_prefers_the_turns_own_value():
    assert turn_setting(_loop(task_ledger=False), "task_ledger", False) is False
    assert turn_setting(_loop({"task_ledger": True}, task_ledger=False), "task_ledger", False) is True
    assert turn_setting(_loop({"task_ledger": False}, task_ledger=True), "task_ledger", False) is False
    assert turn_setting(_loop({"evidence_ledger": True}, task_ledger=True), "task_ledger", False) is True
    assert turn_setting(SimpleNamespace(), "task_ledger", "default") == "default"     # a bare object: the default
    assert turn_setting(SimpleNamespace(_config=SimpleNamespace(), _services=None), "x", 1) == 1


def test_only_the_switches_the_request_sets():
    request = SimpleNamespace(evidence_ledger=None, task_ledger=False, debug_experiment_gate="note", blueprints=True)
    assert turn_switches(request) == {"task_ledger": False, "debug_experiment_gate": "note"}
    assert turn_switches(SimpleNamespace()) == {}
    assert set(TURN_SWITCHES) == {"evidence_ledger", "task_ledger", "debug_experiment_gate"}


def test_the_chat_body_accepts_the_switches_and_refuses_an_unknown_gate():
    from engine.api.routes.chat.chat import ChatBody

    from engine.agents.chat.request import ChatTurnRequest

    body = ChatBody(message="x", task_ledger=True, debug_experiment_gate="note")
    assert body.task_ledger is True and body.evidence_ledger is None and body.debug_experiment_gate == "note"
    request = ChatTurnRequest(**body.model_dump())                     # the route builds the turn's request so
    assert turn_switches(request) == {"task_ledger": True, "debug_experiment_gate": "note"}
    assert ChatBody(message="x").debug_experiment_gate is None
    with pytest.raises(ValidationError):
        ChatBody(message="x", debug_experiment_gate="block")


def test_the_request_switches_its_own_turn_only(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.chat.turn_phases import loop_run
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    seen: list[tuple[dict, bool]] = []
    real = loop_run.AgentLoop

    class Built(Exception):
        pass

    def spy(*args, **kwargs):                    # the loop as the turn built it; the rest of the turn is not needed
        loop = real(*args, **kwargs)
        seen.append((dict(loop._config.agent_overrides), loop.task_ledger is not None))
        raise Built

    monkeypatch.setattr(loop_run, "AgentLoop", spy)
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    assert services.settings.agent.task_ledger is False

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST, model=MODEL,
                                                       language="en", task_ledger=True, debug_experiment_gate="note")))
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST, model=MODEL,
                                                       language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)

    asyncio.run(scenario())
    assert seen[0] == ({"task_ledger": True, "debug_experiment_gate": "note"}, True)
    assert seen[-1] == ({}, False)
    assert services.settings.agent.task_ledger is False and services.settings.agent.debug_experiment_gate == "off"
