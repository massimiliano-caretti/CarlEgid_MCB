"""
Thinking on the delegation step (engine/agents/loop/delegation_thinking.py, agent.delegation_step_thinking; the
model-reliability part of the Agent Gate item):

  - wanted(): the first step only, on an explicit request for an agent or the gate's tier A; never in a delegated
    run, with the fast effort, without delegate_task in the turn, or with the setting off;
  - through the ChatRunner (scripted model with the thinking capability): "@mathematics ..." gets think=True on its
    first step only, the step after the delegation and a plain request keep the turn's flag; with the fast effort
    nothing changes; with the setting off every request is byte-identical (messages and tools) and the think flag is
    the one difference: thinking is a request option, never prompt text.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.loop import delegation_thinking as dt
from engine.domains.framework import registry
from tests.unit.agents.chat.test_agents_turns import setup, stable
from tests.unit.agents.chat.test_workflow_examples import MODEL
from tests.unit.agents.loop.test_loop_agent_claim import _fake_delegation, answer
from tests.unit.coding.verification.test_agent_loop_fixes import calls_of
from tests.unit.domains.framework.test_framework_on_demand import _requests, _select_with_delegation

KEPT = {"mathematics", "physics", "chemistry"}
REQUEST = "@mathematics calcola autovalori e autovettori della matrice [[1,0,2],[0,3,0],[2,0,1]]"
PLAIN = "calcola autovalori e autovettori della matrice [[1,0,2],[0,3,0],[2,0,1]]"


def _loop(text=REQUEST, *, on=True, depth=0, effort="normal", tools=("delegate_task", "read_file"), tier="", note=""):
    settings = SimpleNamespace(agent=SimpleNamespace(delegation_step_thinking=on))
    ctx = SimpleNamespace(delegation_depth=depth, effort=effort, delegation=SimpleNamespace(gate_tier=tier),
                          restricted=False, user_id=None)
    return SimpleNamespace(_services=SimpleNamespace(settings=settings), _ctx=ctx, _tools={name: object() for name in tools},
                           echo_request=text, _request_text="", _turn_note=note)


@pytest.mark.parametrize("loop, first, reason", [
    (_loop(), True, dt.REASON_REQUEST),
    (_loop("usa l'agente di matematica per questo problema"), True, dt.REASON_REQUEST),
    (_loop("ask the physics agent to check it"), True, dt.REASON_REQUEST),
    (_loop(PLAIN, tier="A"), True, dt.REASON_GATE),
    (_loop(PLAIN, tier="a"), True, dt.REASON_GATE),
    (_loop(PLAIN, tier="B"), True, ""),
    (_loop(PLAIN), True, ""),
    (_loop(), False, ""),                                               # a later step
    (_loop(on=False), True, ""),                                        # the setting off
    (_loop(depth=1), True, ""),                                         # a delegated run
    (_loop(effort="fast"), True, ""),                                   # the user's choice wins
    (_loop(tools=("read_file",)), True, ""),                            # no delegate_task in the turn
    (_loop(""), True, ""),
    (_loop("chiedi all'agente immobiliare il prezzo"), True, ""),       # not CarlEgid's agents
])
def test_wanted(loop, first, reason):
    assert dt.wanted(loop, first) == reason


def test_enabled_reads_strings_too():
    assert dt.enabled(SimpleNamespace(agent=SimpleNamespace(delegation_step_thinking="on"))) is True
    assert dt.enabled(SimpleNamespace(agent=SimpleNamespace(delegation_step_thinking="off"))) is False
    assert dt.enabled(SimpleNamespace()) is False


# --------------------------------------------------------------------------- #
# Through the chat (ChatRunner, scripted model with the thinking capability)
# --------------------------------------------------------------------------- #

def _chat(services, tmp_path, monkeypatch):
    from engine.llm.catalogue.model_registry import ModelInfo

    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)          # harness delegation off, examples off
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - KEPT)
    services.tool_selector.select = _select_with_delegation(services)
    thinker = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=8192, parameter_size="4.0B")

    async def get_model(name):
        return thinker if name == MODEL else None

    services.models.get = get_model
    stream = services.ollama.chat_stream

    def chat_stream(model, messages, tools=None, think=None, **kwargs):
        result = stream(model, messages, tools, think=think, **kwargs)
        seen[-1]["think"] = think                                            # next to the request it recorded
        return result

    services.ollama.chat_stream = chat_stream
    ran: list[str] = []
    _fake_delegation(monkeypatch, ran)
    return runner, fake, seen, ran


def _turn(runner, fake, conversation, message, scripts, **options):
    from engine.agents.chat.request import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    fake.scripts = list(scripts)
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language="it", verification="light",
        **options))))


def _delegating_scripts():
    return [calls_of(("delegate_task", {"agent": "mathematics", "task": "eigenvalues of [[1,0,2],[0,3,0],[2,0,1]]"})),
            answer("Risultato dell'agente di matematica: autovalori 3 (doppio) e -1.")]


def _run(services, runner, fake, seen, message, scripts, **options):
    conversation = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, conversation, message, scripts, **options)
    requests = _requests(seen, start)
    return conversation["id"], requests


def test_delegation_step_thinks_only_with_the_setting_on(services, tmp_path, monkeypatch):
    runner, fake, seen, ran = _chat(services, tmp_path, monkeypatch)
    assert services.settings.agent.delegation_step_thinking is False
    off_id, off = _run(services, runner, fake, seen, REQUEST, _delegating_scripts())
    assert ran == ["mathematics"] and [item["think"] for item in off] == [False, False]   # a chat turn: never thinks

    services.settings.agent.delegation_step_thinking = True
    on_id, on = _run(services, runner, fake, seen, REQUEST, _delegating_scripts())
    assert ran == ["mathematics", "mathematics"]
    assert [item["think"] for item in on] == [True, False]                  # the delegation step only
    # The option is the one difference: messages and tools byte-identical (chat ids and clock aside)
    assert len(on) == len(off) == 2
    for request_on, request_off in zip(on, off):
        assert stable(json.dumps(request_on["messages"], ensure_ascii=False), on_id) == \
            stable(json.dumps(request_off["messages"], ensure_ascii=False), off_id)
        assert request_on["tools"] == request_off["tools"] and request_on["schemas"] == request_off["schemas"]

    # A plain request (no agent asked for), and the fast effort: the turn's flag as before
    _, plain = _run(services, runner, fake, seen, PLAIN, [answer("Autovalori: 3, 3, -1.")])
    assert [item["think"] for item in plain] == [False]
    _, fast = _run(services, runner, fake, seen, REQUEST, _delegating_scripts(), effort="fast")
    assert [item["think"] for item in fast] == [False, False]


def test_models_without_thinking_get_no_flag(services, tmp_path, monkeypatch):
    runner, fake, seen, _ = _chat(services, tmp_path, monkeypatch)
    from engine.llm.catalogue.model_registry import ModelInfo

    plain_model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192, parameter_size="4.0B")

    async def get_model(name):
        return plain_model if name == MODEL else None

    services.models.get = get_model
    services.settings.agent.delegation_step_thinking = True
    _, requests = _run(services, runner, fake, seen, REQUEST, _delegating_scripts())
    assert [item["think"] for item in requests] == [None, None]
