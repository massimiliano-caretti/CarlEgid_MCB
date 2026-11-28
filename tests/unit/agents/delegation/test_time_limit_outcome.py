"""
A run of a chat turn stopped by the turn's time tells that reason, never "its step limit" (live 2026-11-17, chat
00000000: the researcher came back "INCOMPLETE (stopped at its step limit) · 5/16 steps" when the 300 s of the chat
turn ran out in its acceptance retry), and the owner's "usa il massimo resoning" asks for deep effort (no time limit).
"""

from types import SimpleNamespace

from engine.agents.delegation.acceptance import deterministic_problems
from engine.agents.delegation.helpers import repeat_refusal
from engine.agents.delegation.outcome import STEP_LIMIT, TIME_LIMIT, from_loop
from engine.agents.delegation.turn import DelegationTurn
from engine.agents.loop import chat_budget
from engine.agents.strategy.difficulty import estimate_difficulty

LIVE = ("usa un ageste esperto per informasrti meglio su quale architettura usare per il drag discovery e fsallo cercar "
        "bene in rete usa il massimo resoning per ragionare mai agire a caso o rispondere senza aver cercato prima ed "
        "essersi documentata")


def loop_of(closed_by_time: bool, steps=5, max_steps=5):
    return SimpleNamespace(stop_reason="step_limit", _closed_by_time=closed_by_time, steps=steps, tool_log=[],
                           _config=SimpleNamespace(max_steps=max_steps), question=None)


def test_the_outcome_of_a_run_closed_by_the_turns_time_says_so():
    outcome = from_loop("researcher", loop_of(True), "report", [], seconds=392.1)
    outcome.max_steps = 16
    header = outcome.header()
    assert outcome.status == TIME_LIMIT and "stopped at its step limit" not in header
    assert "time limit of the chat turn" in header and "after 392 s" in header and "5/16 steps" in header
    assert "time of the chat turn ran out" in deterministic_problems(outcome)[0]
    assert from_loop("researcher", loop_of(False), "report", []).status == STEP_LIMIT


def test_the_trace_line_tells_time_from_steps():
    assert chat_budget.stop_text(loop_of(True, steps=1, max_steps=15)) == \
        "stopped by the time budget of the chat turn after 1 of 15 steps"
    assert chat_budget.stop_text(loop_of(False, max_steps=15)) == "stopped at the limit of 15 steps"


def test_an_agent_stopped_by_time_is_not_asked_again_in_the_turn():
    turn = DelegationTurn(chat_turn=True)
    turn.record({"agent": "researcher", "status": TIME_LIMIT, "accepted": False})
    assert "not asked again" in repeat_refusal(SimpleNamespace(delegation=turn, delegation_depth=0), "researcher")


def test_maximum_reasoning_asked_in_words_is_deep_effort():
    assert estimate_difficulty(LIVE).effort == "deep"
    assert estimate_difficulty("think hard and search thoroughly about the best architecture for drug discovery").effort \
        == "deep"
    assert estimate_difficulty("il massimo che posso fare è venire domani").effort == "fast"
