"""
A compaction at the start of a turn runs before the new request's own turn note is saved, so it keeps the past
turn's note (the latest it sees, as designed). That note, with a 100-token step note on top, then pushed the window
over TRIM_TARGET a few steps later and the "past turn notes need room" rule compacted MID-TURN: the prompt prefix
changed between two steps of the same turn (seen with agent.project_memory on, 2026-11-20). The rule now acts only at
the start of a turn; a real overflow still compacts at any step.
"""
from __future__ import annotations

from engine.llm.context.context_builder import (
    TRIM_HIGH_WATER, TRIM_TARGET, TURN_NOTES_MAX_SHARE, WindowState, estimate_text_tokens, estimate_tokens,
    plan_window, with_turn_note,
)

BUDGET = 2600
PAST_NOTE = "## Time orientation\n- Now: Friday\n" + "Memory of the person: likes short answers. " * 40
NEW_NOTE = "## Time orientation\n- later"


def user(seq, text, note=""):
    stored = {"seq": seq, "role": "user", "content": text}
    if note:
        stored["turn_note"] = note
    return stored, {"role": "user", "content": text}


def reply(seq, text):
    return {"seq": seq, "role": "assistant", "content": text}, {"role": "assistant", "content": text}


def filler(tokens: float) -> str:
    text = "The helper returns None for a zero divisor. "
    while estimate_text_tokens(text) < tokens:
        text += "The helper returns None for a zero divisor. "
    return text


def second_turn(state: WindowState) -> list:
    """Turn 1 with a large note, then turn 2 starting a little under TRIM_TARGET (its note saved after the start)."""
    assert estimate_text_tokens(PAST_NOTE) > TURN_NOTES_MAX_SHARE * BUDGET
    history = [user(1, "Summarise the code", PAST_NOTE)]
    plan_window(list(history), BUDGET, state, turn_start=True)
    used = estimate_text_tokens(with_turn_note("Summarise the code", PAST_NOTE))
    history.append(reply(2, filler((TRIM_TARGET - 0.06) * BUDGET - used)))
    history.append(user(3, "Now summarise the tests"))
    plan_window(list(history), BUDGET, state, turn_start=True)
    history[2] = user(3, "Now summarise the tests", NEW_NOTE)
    return history


def test_past_turn_notes_never_force_a_compaction_mid_turn():
    state = WindowState()
    history = second_turn(state)
    compactions = state.compactions
    steps = []
    for seq in range(4, 12):                                       # steps that cross TRIM_TARGET, under the budget
        window = [m for _, m in plan_window(list(history), BUDGET, state)]
        steps.append(window)
        history.append(reply(seq, filler(25)))
    assert sum(estimate_tokens(m) for m in steps[-1]) > TRIM_TARGET * BUDGET
    assert state.compactions == compactions and state.note_frontier == 0
    for before, after in zip(steps, steps[1:]):
        assert after[:len(before)] == before
    assert steps[-1][0]["content"] == with_turn_note("Summarise the code", PAST_NOTE)   # dropped at the next turn


def test_the_next_turn_start_drops_the_old_note_and_an_overflow_still_compacts():
    state = WindowState()
    history = second_turn(state)
    for seq in range(4, 12):
        plan_window(list(history), BUDGET, state)
        history.append(reply(seq, filler(25)))
    history.append(user(12, "And the README?", "## Time orientation\n- even later"))
    plan_window(list(history), BUDGET, state, turn_start=True)    # the start of turn 3: the rule acts
    assert state.note_frontier >= 1
    compactions = state.compactions
    history.append(reply(13, filler(TRIM_HIGH_WATER * BUDGET)))   # mid-turn, over the budget: compacts anyway
    window = [m for _, m in plan_window(list(history), BUDGET, state)]
    assert state.compactions == compactions + 1 and sum(estimate_tokens(m) for m in window) <= BUDGET
