"""
Every round of the engine calibration asks other questions (engine/llm/engines/calibration_prompts.py): an engine that
copies its answer to the same question must not be measured faster than it writes, and the proposals made from the
measures of the earlier method are not shown any more, while what the owner decided stays.
"""

from __future__ import annotations

import pytest

from engine.llm.engines.calibration_driver import MAX_REPEATS
from engine.llm.engines.calibration_probe import METHOD
from engine.llm.engines.calibration_prompts import FUNCTIONS, KINDS, SUBJECTS, TEXTS, of_round
from engine.llm.engines.calibration_store import migrate
from tests.unit.llm.engines.test_engine_calibration_validity import measure


def test_no_question_comes_back_within_the_rounds_a_measure_may_take():
    rounds = [of_round(index) for index in range(MAX_REPEATS)]
    assert all(tuple(kind for kind, _ in found) == KINDS for found in rounds)
    asked = [text for found in rounds for _, text in found]
    assert len(set(asked)) == len(asked) == MAX_REPEATS * len(KINDS)
    assert len(SUBJECTS) == len(FUNCTIONS) == len(TEXTS) >= MAX_REPEATS
    starts = {dict(found)["long"][:60] for found in rounds}     # no shared beginning: no prompt cache to read from
    assert len(starts) == MAX_REPEATS
    assert of_round(len(SUBJECTS)) == of_round(0)


@pytest.mark.parametrize("engine", ["ollama", "llamacpp"])
def test_an_engine_that_copies_its_earlier_answer_is_measured_at_its_real_speed(engine):
    seen: list[str] = []

    def copies(index, text):
        question = text.split(". ", 1)[-1] if text.startswith("Round ") else text     # as the earlier method asked
        known, _ = question in seen, seen.append(question)
        return ("text", 64, 0.002 if known else 0.02)           # ten times faster on a question it has answered

    result, _, _ = measure(engine, copies, cold_runs=1)
    assert result.ok and result.decode_tps == pytest.approx(50.0) and result.warm["decode_tps"]["p95"] == pytest.approx(50.0)


def _proposal(status, **measured):
    return {"id": status, "status": status, "group": "g", "model": "quill:q4", "engine": "llamacpp", "today": "ollama",
            "measured": {engine: {"decode_tps": 50.0, **extra} for engine, extra in measured.items()}}


def test_open_proposals_of_an_earlier_method_are_dropped_and_decisions_stay():
    old, new = {}, {"method": METHOD}
    raw = {"version": 1, "groups": {}, "proposals": {
        "a": _proposal("open", ollama=old, llamacpp=old), "b": _proposal("open", ollama=new, llamacpp={"method": 2}),
        "c": _proposal("open", ollama=new, llamacpp=new), "d": _proposal("accepted", ollama=old, llamacpp=old),
        "e": _proposal("dismissed", ollama=old, llamacpp=old)}}
    data, write, ours = migrate(raw)
    assert set(data["proposals"]) == {"c", "d", "e"} and write and ours
    assert migrate(data)[0] == data and migrate(data)[1] is False
