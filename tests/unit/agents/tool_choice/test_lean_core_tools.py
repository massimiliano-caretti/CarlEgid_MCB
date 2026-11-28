"""P2-9 (the owner's decision, 2026-10-24): three rarely used base tools are sent only when a request asks for them."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.tool_choice import tool_selector as S


def test_the_lean_base_leaves_out_the_three_tools_and_off_restores_them(monkeypatch):
    assert set(S.LEAN_OUT) == {"schedule_task", "remember", "create_document"}
    assert not set(S.LEAN_OUT) & set(S.core_tools())
    from engine.core.settings import loading

    monkeypatch.setattr(loading, "get_settings", lambda: SimpleNamespace(agent=SimpleNamespace(lean_core_tools=False)))
    assert S.core_tools() == S.CORE_TOOLS


@pytest.mark.parametrize("text, tool", [
    ("ricordati che sono allergico alle arachidi", "remember"),
    ("tieni a mente che domani lavoro da casa", "remember"),
    ("remember that my daughter is called Anna", "remember"),
    ("ricordami tra due minuti di chiamare Marco", "schedule_task"),
    ("fammi un documento word con il riassunto", "create_document"),
])
def test_requests_still_offer_them(text, tool):
    assert tool in S.keyword_tool_names(text.lower())


def test_ricordami_is_a_reminder_not_a_fact():
    assert "remember" not in S.keyword_tool_names("ricordami domani alle 9 di comprare il latte")


def test_the_loop_keeps_them_callable_by_name():
    from engine.agents.chat.turn_phases.loop_run import keep_callable

    tools = {name: SimpleNamespace(name=name) for name in S.LEAN_OUT}
    services = SimpleNamespace(tools=SimpleNamespace(select=lambda names, computer_access: [tools[n] for n in names]))
    loop = SimpleNamespace(_tools={"web_search": object(), "create_document": object()}, _hidden_tools={})
    turn = SimpleNamespace(narrowed=False, plan_turn=False, lean=False, loop=loop,
                           tool_context=SimpleNamespace(computer_access=True))
    keep_callable(services, turn, SimpleNamespace(fixed_tools=None))
    assert set(loop._hidden_tools) == {"schedule_task", "remember"}            # create_document was offered already
    loop._hidden_tools.clear()
    keep_callable(services, SimpleNamespace(**{**vars(turn), "plan_turn": True}), SimpleNamespace(fixed_tools=None))
    assert loop._hidden_tools == {}
