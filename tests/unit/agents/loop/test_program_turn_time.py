"""
A program turn's time budget (owner 2026-11-25, agent.program_turn_seconds): the 15:52 mountain turn stopped "after 2
of 8 steps" on the 300 s chat budget while a thinking 9B wrote, ran and fixed its script; a program turn gets its own,
longer budget. Other chat turns, deep / heavy effort and a shorter or zero value keep the behaviour as it was.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import chat_budget


def _loop(*, program: bool, chat: int = 300, program_seconds: int = 900):
    agent = SimpleNamespace(chat_turn_seconds=chat, program_turn_seconds=program_seconds)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _config=SimpleNamespace(program=program, coding=False))


def _seconds(loop, effort: str = "normal") -> float:
    return chat_budget._turn_seconds(loop, SimpleNamespace(effort=effort))


def test_a_program_turn_gets_its_own_longer_budget():
    assert _seconds(_loop(program=True)) == 900.0


def test_other_turns_and_long_efforts_are_unchanged():
    assert _seconds(_loop(program=False)) == 300.0
    assert _seconds(_loop(program=True), "deep") == 0.0
    assert _seconds(_loop(program=False, chat=0)) == 0.0


def test_a_shorter_or_zero_program_budget_keeps_the_chat_budget():
    assert _seconds(_loop(program=True, program_seconds=0)) == 300.0
    assert _seconds(_loop(program=True, program_seconds=120)) == 300.0
