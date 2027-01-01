"""
The Italian form repairs of a finished answer (engine/assistant/style/italian_forms.py, agent.italian_forms_fix): every
repair in place, quotes and code untouched, only with the switch on and only in the user's own conversation turn.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.loop import answer_rewrite
from engine.assistant.style import italian_forms, italian_words

needs_dictionary = pytest.mark.skipif(not italian_words.available(), reason="no Italian dictionary on this machine")
DRAFT = "Ho ragione, Alex: il treno parte alle nove. Non ricordo qual'è il binario."
FIXED = "Hai ragione, Alex: il treno parte alle nove. Non ricordo qual è il binario."


def _loop(on: bool, **context) -> SimpleNamespace:
    ctx = dict(plan_mode=False, restricted=False, delegation_depth=0, interactive=True, learn=True)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
                               italian_forms_fix=on))),
                           _config=SimpleNamespace(coding=False, stream_to_user=True), tool_log=[], _trace=None,
                           _messages=[{"role": "user", "content": "a che ora parte il treno?"}],
                           _ctx=SimpleNamespace(**{**ctx, **context}), echo_request="a che ora parte il treno?")


def _review(loop, monkeypatch) -> tuple[str, list[str]]:
    written: list[str] = []

    async def replaced(loop_, turn, message_id, text):
        written.append(text)
        return "m2"
    monkeypatch.setattr(answer_rewrite, "replace_streamed", replaced)
    return asyncio.run(italian_forms.review(loop, SimpleNamespace(content=DRAFT), "m1")), written


@needs_dictionary
def test_the_forms_are_repaired_in_place():
    assert italian_forms.fix(DRAFT) == FIXED and italian_forms.fix(FIXED) == FIXED
    assert italian_forms.fix("") == ""


@pytest.mark.parametrize("kept", ["Ho ragione di credere che piova.", "Lui pensa: se ho ragione, vinco io.",
                                  'Ha scritto "Ho ragione, Alex" sul biglietto.', "`Ho ragione, Alex`"])
def test_a_reason_to_believe_a_quote_and_code_stay(kept):
    assert italian_forms.you_are_right(kept) == kept


@needs_dictionary
def test_the_switch_and_the_turn_decide(monkeypatch):
    assert _review(_loop(True), monkeypatch) == ("m2", [FIXED])
    assert _review(_loop(False), monkeypatch) == ("m1", [])                        # off: the default
    assert _review(_loop(True, restricted=True), monkeypatch) == ("m1", [])        # a network user's turn
    assert _review(_loop(True, plan_mode=True), monkeypatch) == ("m1", [])


def test_it_is_off_by_default():
    from engine.core.settings.agent import AgentSettings

    assert AgentSettings().italian_forms_fix is False
