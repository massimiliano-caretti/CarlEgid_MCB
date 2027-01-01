"""
What a turn's answer mostly writes (engine/agents/strategy/output_kind.py) and how the turn tells the backends
(engine/agents/chat/turn_phases/prepare.py _tell_request_kind; TODO_LIST.md INF-6): EDIT for a coding turn that may
edit or a program follow-up, QUOTE for a rewrite of a given text (a rewriting verb + a long message or a file),
CODE for a new program, CHAT otherwise; told with llamacpp.speculation_per_turn or llamacpp.draft_rule on, both off
sets nothing.
"""

from __future__ import annotations

import contextvars
from types import SimpleNamespace

from engine.agents.chat.turn_phases.prepare import _tell_request_kind
from engine.agents.strategy.output_kind import QUOTE_MIN_CHARS, of_turn
from engine.llm.context import request_kind

LONG = "La lettera dice: " + "il mulino girava in ogni stagione. " * 25


def kind(text="", coding=False, plan=False, follow_up=False, attached=False, program=False):
    return of_turn(coding=coding, plan=plan, program_follow_up=follow_up, user_text=text, attached=attached,
                   program=program)


def test_a_new_program_is_code_an_edit_or_a_quote_first():
    assert kind("write a python script that renames files", program=True) == request_kind.CODE
    assert kind("fix the bug in a.py", coding=True, program=True) == request_kind.EDIT
    assert kind(f"Riassumi: {LONG}", program=True) == request_kind.QUOTE
    assert request_kind.CODE in request_kind.KINDS


def test_coding_and_program_follow_ups_are_edits():
    assert kind("fix the bug in a.py", coding=True) == request_kind.EDIT
    assert kind("what would you change?", coding=True, plan=True) == request_kind.CHAT     # read-only plan
    assert kind("make the ball red", follow_up=True) == request_kind.EDIT


def test_a_rewrite_of_a_given_text_is_a_quote_in_any_language():
    assert len(LONG) >= QUOTE_MIN_CHARS
    for verb in ("Correggi i refusi", "Riassumi", "Rewrite this", "Traduci in inglese", "Übersetze", "Résume",
                 "Перепиши", "总结", "要約して"):
        assert kind(f"{verb}: {LONG}") == request_kind.QUOTE, verb
    assert kind("Riassumi il documento allegato", attached=True) == request_kind.QUOTE


def test_short_or_free_messages_are_chat():
    assert kind("Riassumi la tua giornata") == request_kind.CHAT          # nothing given to rewrite
    assert kind(LONG) == request_kind.CHAT                                 # long, but no rewriting asked
    assert kind("Come stai oggi?") == request_kind.CHAT


def turn(on: bool, **facts):
    settings = SimpleNamespace(llamacpp=SimpleNamespace(speculation_per_turn=on))
    base = {"coding_task": False, "plan_turn": False, "program_origin": "", "user_text": "ciao",
            "request": SimpleNamespace(attachment_ids=[])}
    return SimpleNamespace(services=SimpleNamespace(settings=settings), **{**base, **facts})


def told(state) -> str | None:
    context = contextvars.copy_context()
    context.run(_tell_request_kind, state)
    return context.run(request_kind.current)


def test_the_turn_tells_its_kind_only_with_the_switch_on():
    assert told(turn(False, coding_task=True)) is None
    assert told(turn(True, coding_task=True)) == request_kind.EDIT
    assert told(turn(True)) == request_kind.CHAT
    assert told(turn(True, user_text="falla rossa", program_origin="fammi un gioco in python")) == request_kind.EDIT
    assert told(turn(True, user_text="fammi un gioco", program_origin="fammi un gioco")) == request_kind.CHAT


def test_the_drafter_rule_alone_tells_the_kind_and_a_new_program_is_code():
    state = turn(False, user_text="scrivi una funzione python che ordina una lista")
    assert told(state) is None
    state.services.settings.llamacpp.draft_rule = True
    assert told(state) == request_kind.CODE
    assert told(turn(True, user_text="Come stai oggi?")) == request_kind.CHAT
