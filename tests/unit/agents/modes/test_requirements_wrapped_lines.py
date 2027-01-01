"""
The requirements of a request whose lines were wrapped (an e-mail, an editor, an issue): the sentence stays whole
(bench 2026-12-25: "Our bank exports dates as" / "DD/MM/YYYY;" lost the format, the fact that decides the task).
"""

from __future__ import annotations

import pytest

from engine.agents.modes.requirements import split_sentences


@pytest.mark.parametrize("request_text, expected", [
    ("Rows whose day is greater than 12 are fine. Our bank exports dates as\nDD/MM/YYYY; ISO dates must keep working.",
     ["Rows whose day is greater than 12 are fine.", "Our bank exports dates as DD/MM/YYYY;", "ISO dates must keep working."]),
    ("After the grace period every day late (including the grace days) costs\nLATE_FEE_PER_DAY.",
     ["After the grace period every day late (including the grace days) costs LATE_FEE_PER_DAY."]),
    ("- the parser accepts every format that the bank has ever used, including\n  DD/MM/YYYY\n- add tests",
     ["the parser accepts every format that the bank has ever used, including DD/MM/YYYY", "add tests"]),
    ("Exit code (0 ok,\n2 for usage errors) stays.", ["Exit code (0 ok, 2 for usage errors) stays."]),
    ('It returns an error that names the line, e.g.\n"line 2: ...".', ['It returns an error that names the line, e.g. "line 2: ...".']),
])
def test_a_wrapped_sentence_stays_whole(request_text, expected):
    assert split_sentences(request_text) == expected


@pytest.mark.parametrize("request_text, expected", [
    ("Fix the login\nAdd a test", ["Fix the login", "Add a test"]),
    ("Fix the login page.\nAdd a test.", ["Fix the login page.", "Add a test."]),
    ("# Goals of the release that ships next month to every customer\nAdd a test",
     ["# Goals of the release that ships next month to every customer", "Add a test"]),
    ("Rename the class that holds the customers and their open orders\n\nAdd a test",
     ["Rename the class that holds the customers and their open orders", "Add a test"]),
])
def test_separate_lines_stay_separate(request_text, expected):
    assert split_sentences(request_text) == expected


@pytest.mark.parametrize("request_text", [
    "Build with `make a; make b` first.",
    'The text "The cat. the CAT" counts three words.',
    'Accept `unit` ("km" or "m"; anything else raises ValueError).',
    "Build and test: cmake -S . -B build && ctest",
])
def test_code_quotations_and_parentheses_are_not_cut(request_text):
    assert split_sentences(request_text) == [request_text]


def test_an_unclosed_parenthesis_does_not_hide_the_next_sentences():
    assert split_sentences("Fix this :( now. Add a test.") == ["Fix this :( now.", "Add a test."]
