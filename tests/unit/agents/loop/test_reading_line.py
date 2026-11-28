"""
The final check of a reading acted on (agent.readings, engine/agents/loop/reading_line.py): an answer that drops the
line is withdrawn once; nothing else is ever touched.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.intent import readings
from engine.agents.intent.contract import IntentContract
from engine.agents.loop import reading_line

LINE = "the block button || switch it off like WEB || the toggles do that || a lock against presses || cheap"


def _loop(decision: str = readings.STATE, autonomous: bool = False, stream: bool = True):
    contract = IntentContract(goal="g", autonomous=autonomous)
    contract.reading = readings.parse(LINE)
    contract.reading.decision = decision
    return SimpleNamespace(intent=contract, _config=SimpleNamespace(stream_to_user=stream))


def test_an_answer_without_the_line_gets_one_note():
    note = reading_line.note(_loop(), "I added the button to the panel.")
    assert "\"the block button\"" in note and "a lock against presses" in note


def test_the_line_said_or_a_question_back_passes():
    loop = _loop()
    assert reading_line.note(loop, "Added. I took it as switching it off because the toggles do that; if you meant "
                                   "a lock, tell me and I'll change it.") == ""
    assert reading_line.note(loop, "Before I start: switch it off, or a lock against presses?") == ""
    assert reading_line.note(loop, "") == ""


def test_never_without_a_stated_reading_or_a_reader():
    assert reading_line.note(_loop(readings.ASK), "Added.") == ""
    assert reading_line.note(_loop(autonomous=True), "Added.") == ""
    assert reading_line.note(_loop(stream=False), "Added.") == ""
    assert reading_line.note(SimpleNamespace(intent=IntentContract()), "Added.") == ""
    assert reading_line.note(SimpleNamespace(intent=None), "Added.") == ""
