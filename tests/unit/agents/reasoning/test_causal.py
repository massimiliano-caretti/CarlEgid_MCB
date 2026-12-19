"""
RSN-6, causal hypotheses and the most informative question (engine/agents/reasoning/causal.py, switch
reasoning.causal_hypotheses, joined to the investigation notebook engine/agents/modes/investigation.py): the cause /
effect / mechanism split (English and Italian), the observation that tells each open hypothesis apart, the one
question whose worse answer removes the most, the notebook's next step and summary only with the switch, nothing
stored that the previous version cannot read, the tool's schema unchanged, and the cost.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from engine.agents.modes.investigation import Notebook
from engine.agents.reasoning import causal


@pytest.mark.parametrize("text, expected", [
    ("The USB autosuspend causes the device to drop via the power management of the hub",
     {"cause": "The USB autosuspend", "effect": "the device to drop", "mechanism": "the power management of the hub"}),
    ("The device drops because of USB autosuspend",
     {"cause": "USB autosuspend", "effect": "The device drops", "mechanism": ""}),
    ("wrong baud rate -> garbled frames (via the UART clock divider)",
     {"cause": "wrong baud rate", "effect": "garbled frames", "mechanism": "the UART clock divider"}),
    ("Il sensore non risponde perché manca il firmware, tramite il bootloader",
     {"cause": "manca il firmware", "effect": "Il sensore non risponde", "mechanism": "il bootloader"}),
    ("The vendor app sends a magic packet", None),
])
def test_a_hypothesis_is_split_into_cause_effect_and_mechanism(text, expected):
    assert causal.parse(text) == expected


def notebook(on: bool) -> Notebook:
    book = Notebook()
    book.causal = on
    book.start("Make the sensor work on Linux", "the reading tool prints a value")
    return book


HYPOTHESES = [
    ("Missing firmware causes the sensor to stay silent via the bootloader", "dmesg shows a firmware request"),
    ("Wrong baud rate causes garbled frames", "the serial port shows bytes that are not frames"),
    ("The sensor is silent because of a missing init command", "the vendor trace starts with an init command"),
    ("Missing firmware causes the sensor to reset via the watchdog", "dmesg shows a watchdog reset"),
]


def test_the_question_removing_the_most_on_its_worse_answer_is_chosen():
    book = notebook(True)
    for text, prediction in HYPOTHESES:
        book.add_hypothesis(text, prediction)
    assert book.hypotheses[0]["cause"] == "Missing firmware" and book.hypotheses[3]["mechanism"] == "the watchdog"
    question = causal.best_question(book.hypotheses)
    # "missing firmware is present" splits 4 hypotheses 2 / 2: each answer removes two (any single prediction: one)
    assert question.kind == "cause" and question.statement == "Missing firmware is present"
    assert question.keeps_on_yes == ("H1", "H4") and question.keeps_on_no == ("H2", "H3")
    assert question.removed() == (2, 2)
    assert book.next_key == "ask:H1+H4" and "Does this hold: Missing firmware is present?" in book.next_step
    assert "ask the owner exactly this one question" in book.next_step


def test_each_open_hypothesis_has_the_observation_that_tells_it_apart():
    book = notebook(True)
    for text, prediction in HYPOTHESES:
        book.add_hypothesis(text, prediction)
    apart = causal.tells_apart(book.hypotheses)
    assert apart == {"H1": "dmesg shows a firmware request", "H2": "the serial port shows bytes that are not frames",
                     "H3": "the vendor trace starts with an init command", "H4": "dmesg shows a watchdog reset"}
    summary = book.summary(4000)
    assert ("Open H1: Missing firmware causes the sensor to stay silent via the bootloader -> predicts dmesg shows a "
            "firmware request [cause: Missing firmware; effect: the sensor to stay silent; mechanism: the bootloader] "
            "[tells it apart: dmesg shows a firmware request]") in summary


def test_a_question_only_when_it_removes_something_on_both_answers():
    book = notebook(True)
    book.add_hypothesis(*HYPOTHESES[0])
    assert causal.best_question(book.hypotheses) is None and book.next_key == "H1"       # one open: test it
    book.add_hypothesis(*HYPOTHESES[1])
    question = causal.best_question(book.hypotheses)
    assert question.removed() == (1, 1) and question.kind == "prediction"               # an observation first
    book.resolve("H2", "disproven", "the frames are clean", missing="what the device waits for")
    assert book.next_key == "H1"                                                        # back to the usual order


def test_ignored_twice_the_question_gives_way_to_the_usual_order():
    book = notebook(True)
    for text, prediction in HYPOTHESES[:2]:
        book.add_hypothesis(text, prediction)
    first = book.next_key
    assert first.startswith("ask:")
    book.stalled()
    book.stalled()
    assert book.next_key == "H1"


def test_off_the_notebook_is_as_before_and_stored_entries_stay_readable():
    on, off = notebook(True), notebook(False)
    for text, prediction in HYPOTHESES:
        on.add_hypothesis(text, prediction)
        off.add_hypothesis(text, prediction)
    assert off.next_key == "H1" and "cause" not in off.hypotheses[0]
    assert "[cause:" not in off.summary(4000) and "tells it apart" not in off.summary(4000)
    assert "causal" not in off.to_json() and "causal" not in on.to_json()               # the switch is never stored
    again = Notebook.from_json(on.to_json())                    # the previous version reads the extra entry keys
    assert again.hypotheses[0]["cause"] == "Missing firmware" and again.causal is False
    assert again.summary(4000).count("Open H") == 4


def test_the_tool_and_the_turn_read_the_switch_and_the_schema_is_unchanged():
    from engine.tools.personal.investigation import InvestigationTool

    assert set(InvestigationTool.input_schema["properties"]) == {"operation", "text", "check", "source", "where",
                                                                 "prediction", "id", "outcome", "missing"}
    assert causal.enabled(SimpleNamespace(reasoning=SimpleNamespace(causal_hypotheses=True)))
    assert not causal.enabled(SimpleNamespace(reasoning=SimpleNamespace()))
    assert not causal.enabled(None)


def test_the_cost_is_measured():
    book = notebook(True)
    for text, prediction in HYPOTHESES:
        book.add_hypothesis(text, prediction)
    times = []
    for _ in range(200):
        started = time.perf_counter()
        causal.best_question(book.hypotheses)
        causal.tells_apart(book.hypotheses)
        times.append((time.perf_counter() - started) * 1000)
    times.sort()
    print(f"\ncausal question + tells apart, 4 hypotheses: median {times[100]:.3f} ms, max {times[-1]:.3f} ms")
    assert times[100] < 5
