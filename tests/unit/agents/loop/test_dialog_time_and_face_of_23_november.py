"""
23 November: a step waited 9 minutes for the owner's approval in a permission dialog, and that wait closed the chat
turn by its time after one step. The time the user takes to answer any dialog is not the turn's.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from engine.agents.loop import chat_budget


def _loop(seconds=300):
    turn = SimpleNamespace(chat_turn=True, started=time.monotonic(), effort="normal", must_answer=False)
    settings = SimpleNamespace(agent=SimpleNamespace(chat_turn_seconds=seconds))
    return SimpleNamespace(_ctx=SimpleNamespace(delegation=turn), _config=SimpleNamespace(coding=False),
                           _services=SimpleNamespace(settings=settings)), turn


def test_the_users_time_to_answer_a_dialog_is_not_the_turns():
    loop, turn = _loop()
    turn.started -= 548.0                                     # the 9 minutes of the dialog of 23/11
    assert chat_budget.time_left(loop)[0] == 0.0
    chat_budget.paused(loop, 548.0)
    assert chat_budget.time_left(loop)[0] > 290.0


def test_a_run_outside_a_chat_turn_is_untouched():
    loop = SimpleNamespace(_ctx=SimpleNamespace(delegation=None), _config=SimpleNamespace(coding=False))
    chat_budget.paused(loop, 100.0)                           # no turn: nothing to move, no error

