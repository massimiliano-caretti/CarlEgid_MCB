"""
Nobody can answer: an unattended run never stops on a question (engine/agents/delegation/unattended.py).

Trial 2026-12-12 (PC-7): a project's planner, a detached sub-agent, called ask_user, ended WAITING and the whole
project failed with no plan. Now:

  - an autonomous request (benchmark, automation, API "autonomous") and every detached run are marked unattended,
    and the mark reaches the sub-agents' contexts;
  - a sub-agent of an unattended run is not offered ask_user and its brief says to assume, state it and go on;
  - a call to ask_user that still arrives returns ASK_REFUSED and the run continues (no end of turn);
  - an attended chat is unchanged: the sub-agent's question still ends the turn on it (delegation/waiting.py).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.delegation import unattended
from tests.unit.agents.chat.test_workflow_examples import call
from tests.unit.agents.delegation.test_delegation_waiting_question import (FABRICATED, OPTIONS, QUESTION, REQUEST,
                                                                          _is_teacher, _teacher_chat)
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn

COURSE = "Corso pronto: 4 lezioni per principianti (livello assunto: principiante)."
SUMMARY = "Il teacher ha preparato il corso, assumendo un livello principiante."


@pytest.fixture(autouse=True)
def no_waiting_runs():
    from engine.agents.delegation import waiting

    waiting.clear()
    yield
    waiting.clear()


def test_mark_carry_and_tools():
    attended, child = SimpleNamespace(), SimpleNamespace()
    assert not unattended.of(attended)
    unattended.carry(attended, child)
    assert not unattended.of(child)
    unattended.mark(attended)
    unattended.carry(attended, child)
    assert unattended.of(child)
    tools = [SimpleNamespace(name="read_file"), SimpleNamespace(name="ask_user")]
    assert unattended.without_ask(tools, SimpleNamespace()) == (tools, False)
    kept, removed = unattended.without_ask(tools, child)
    assert [tool.name for tool in kept] == ["read_file"] and removed
    assert unattended.with_assume_line("plan it", False) == "plan it"
    assert unattended.with_assume_line("plan it", True) == "plan it\n\n" + unattended.ASSUME_LINE
    assert unattended.with_assume_line("plan it\n\n" + unattended.ASSUME_LINE, True).count(unattended.ASSUME_LINE) == 1


def test_detached_runs_are_unattended():
    from engine.agents.delegation.background import detached

    context = SimpleNamespace(services=SimpleNamespace(), delegation=None, interactive=True)
    own = detached(context, "run-1", [])
    assert unattended.of(own) and not own.interactive and not unattended.of(context)


def test_ask_user_never_ends_an_unattended_run():
    from engine.tools.orchestration.ask_user import AskUserTool

    arguments = {"question": "Which level?", "options": ["easy", "hard"]}
    context = SimpleNamespace(services=SimpleNamespace(settings=None))
    asked = asyncio.run(AskUserTool().run(arguments, context))
    assert asked.end_turn and asked.choices == ["easy", "hard"]
    unattended.mark(context)
    refused = asyncio.run(AskUserTool().run(arguments, context))
    assert refused.output == unattended.ASK_REFUSED and not refused.end_turn and not refused.choices


def _offers_ask(request) -> bool:
    tools = request.get("tools") or []
    return '"ask_user"' in (tools if isinstance(tools, str) else json.dumps(tools))


def test_autonomous_turn_sub_agent_assumes_instead_of_asking(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, autonomous=True, scripts=[
        call("delegate_task", agent="teacher", task="Prepara un corso di 4 lezioni sulla fotosintesi con video"),
        call("ask_user", question=QUESTION, options=OPTIONS),       # a model that still asks: refused, it goes on
        {"message": {"content": COURSE}, "done": True},
        {"message": {"content": SUMMARY}, "done": True}])
    assert fake.scripts == []                                       # nothing stopped on the question
    teacher = [r for r in _requests(seen, start) if _is_teacher(r)]
    assert teacher and not any(_offers_ask(r) for r in teacher)
    assert unattended.ASSUME_LINE in teacher[0]["messages"][1]["content"]
    assert len(teacher) == 2                                        # the call not offered is answered, the run goes on
    texts = [m.get("content") or "" for m in services.conversations.list_messages(chat["id"])]
    assert texts[-1] == SUMMARY and not any(FABRICATED in text for text in texts)


def test_attended_turn_still_forwards_the_question(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _teacher_chat(services, tmp_path, monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, scripts=[
        call("delegate_task", agent="teacher", task="Prepara un corso di 4 lezioni sulla fotosintesi con video"),
        call("ask_user", question=QUESTION, options=OPTIONS),
        {"message": {"content": FABRICATED}, "done": True}])
    teacher = [r for r in _requests(seen, start) if _is_teacher(r)]
    assert _offers_ask(teacher[0])
    assert unattended.ASSUME_LINE not in teacher[0]["messages"][1]["content"]
    messages = services.conversations.list_messages(chat["id"])
    assert messages[-1]["content"] == QUESTION
