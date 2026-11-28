"""
A reply with no visible text and no tool call in a coding turn that changed nothing yet is told to go on working.

Live 2026-11-21 (FACE_TAG, "procedi all'implementazione"): a thinking-only step was told "Write your answer now"; the
model spent 194 s writing a text before its first tool call of the work.
"""

from __future__ import annotations

from engine.agents.loop.common import EMPTY_ANSWER_NUDGE, EMPTY_STEP_NUDGE, empty_nudge


def test_an_empty_step_of_a_coding_turn_that_changed_nothing_asks_to_go_on_working():
    assert empty_nudge(True, True, []) == EMPTY_STEP_NUDGE


def test_otherwise_the_answer_is_what_is_missing():
    assert empty_nudge(True, True, ["app.py"]) == EMPTY_ANSWER_NUDGE       # work done
    assert empty_nudge(False, True, []) == EMPTY_ANSWER_NUDGE              # a conversation turn
    assert empty_nudge(True, False, []) == EMPTY_ANSWER_NUDGE              # a model without tools
