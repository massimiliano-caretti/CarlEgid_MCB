"""An error named as the new behaviour of a change is a specification, not a bug report (night trial 2026-12-20)."""

from __future__ import annotations

import pytest

from engine.agents.modes.debug_mode.detection import SPEC_ERRORS, is_bug_task


@pytest.mark.parametrize("text", [
    # a feature change that specifies its error case (v2/17's shape)
    "In this package, distance() returns metres. Change it to return kilometres by default, with a new keyword-only "
    "parameter `unit` (\"km\" or \"m\"; anything else raises ValueError).",
    # an Italian change request with an error after an arrow and "perché" meaning "so that" (v2/18's shape)
    "formatPrice(cents) restituisce solo \"12.50\". Cambiala in formatPrice(cents, currency):\n- EUR -> \"12,50 €\";\n"
    "- altre valute -> RangeError.\nPoi aggiorna il negozio perché lo scontrino usi il nuovo formato.",
    # a test-writing request that lists the error messages to pin down (v2/14's shape)
    "Le funzioni di src/check.js non hanno test. Scrivi una suite che ne fissi il comportamento: casi validi, casi "
    "limite e tutti i messaggi di errore. I test devono passare con il codice attuale.",
    "Add validate(x): negative numbers must raise ValueError and strings must throw a TypeError.",
    "Write tests for every error case of the parser.",
    "Lancia ValueError per input non validi in parse_age().",
])
def test_specified_errors_are_not_a_bug_report(text):
    assert is_bug_task(text) is False


@pytest.mark.parametrize("text", [
    "Calling load() raises KeyError when the file is empty, fix it",
    "parse() throws a TypeError on empty input",
    "Why does save() raise PermissionError? Fix it.",
    "Il parser va in crash: TypeError: unsupported operand",
    "TypeError: unsupported operand when I call total()",
    "pytest fails on test_login",
    "The total is wrong: it returns 190, it should be 180. Change the discount code.",
    "Fix the bug: anything else raises ValueError but it should return None",     # "bug" decides
])
def test_reported_errors_stay_a_bug_report(text):
    assert is_bug_task(text) is True


def test_spec_errors_patterns():
    assert SPEC_ERRORS.search("altre valute -> RangeError")
    assert SPEC_ERRORS.search("must also raise `ValueError`")
    assert SPEC_ERRORS.search("anything else raises ValueError")
    assert SPEC_ERRORS.search("tutti i messaggi di errore")
    assert not SPEC_ERRORS.search("load() raises KeyError on an empty file")
    assert not SPEC_ERRORS.search("si pianta con un errore")


def _loop_with_protocol():
    from types import SimpleNamespace

    from engine.agents.modes.debug_mode.protocol import DebugProtocol
    from engine.agents.modes.debug_mode.sessions import DebugSession

    protocol = DebugProtocol()
    protocol.activate("available stock is wrong with two orders")
    notes: list[str] = []
    loop = SimpleNamespace(debug=DebugSession(protocol=protocol, conversation_id="c"), add_note=notes.append,
                           _step_progress=False)
    return loop, protocol


def test_a_confirmed_reproduction_is_progress():
    """The red run the protocol asked for moves it to the hypotheses: the step made progress (v2/03, 2026-12-20)."""
    from types import SimpleNamespace

    from engine.agents.modes.debug_mode import observe
    from engine.agents.modes.debug_mode.detection import HYPOTHESIZE

    loop, protocol = _loop_with_protocol()
    failed = SimpleNamespace(ok=False, output="FAILED tests/test_repro.py::test_two - AssertionError: assert 8 == 5",
                             cards=None)
    observe(loop, {"name": "run_tests", "arguments": {"path": "tests/test_repro.py"}}, failed)
    assert protocol.stage == HYPOTHESIZE and loop._step_progress is True
    # a later failing run (no stage left) leaves the progress flag of its step alone
    loop._step_progress = False
    observe(loop, {"name": "run_tests", "arguments": {"path": "tests/test_repro.py"}}, failed)
    assert loop._step_progress is False
