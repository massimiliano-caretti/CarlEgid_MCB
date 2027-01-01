"""
What the safe mode and the reproduction step claim must be true (review 2026-12-25, dev runs: 8 patches called
"validated" with no test that failed before, 0 tasks resolved; right patches refused because their file was not shown).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.coding.analysis.reproduction import failure_excerpt, failure_relates
from engine.coding.strategies import agentless as A
from engine.coding.strategies.agentless_patches import CONTEXT_FILES, EXTRA_CHARS, code_context

RULES = "=================== FAILURES ===================\n{body}\n=========== short test summary info ===========\n1 failed"


def _localized(*paths):
    return SimpleNamespace(ranges=[], files=[SimpleNamespace(path=path) for path in paths])


def test_a_runners_rules_are_not_a_comparison():
    assert not failure_relates(RULES.format(body="the runner stopped"), "wrong total")[0]


@pytest.mark.parametrize("body, relates, words", [
    (">       assert total() == 3\nE       assert 4 == 3\ntests/test_a.py:4: AssertionError", True, "assertion"),
    # the assertion is only the quoted source line: another exception stopped the test
    (">       assert total(load('x')) == 3\nE       ValueError: bad input\ntests/test_a.py:4: ValueError", False, "test itself"),
    (">       assert total() == 3\ntests/test_a.py:4:\n>       return int(raw)\nE       ValueError: bad\nshop/total.py:9: ValueError",
     True, "the code raises ValueError"),
    ("E       Failed: DID NOT RAISE <class 'ValueError'>\ntests/test_a.py:4: Failed", True, "assertion"),
])
def test_who_failed_decides_whether_the_bug_is_reproduced(body, relates, words):
    result, reason = failure_relates(RULES.format(body=body), "the total is wrong")
    assert result is relates and words in reason, reason


def test_the_excerpt_keeps_the_values_to_compare():
    output = "E       assert {'2024-04': 5} == {'2024-03': 5}\n" + "warning: something else\n" * 60 + "1 failed in 0.1s"
    assert "2024-03" in failure_excerpt(output) and failure_excerpt("short") == "short"


def test_small_projects_are_shown_whole_and_empty_files_take_no_place(tmp_path):
    (tmp_path / "__init__.py").write_text("")
    names = [f"m{n}.py" for n in range(5)]
    for name in names:
        (tmp_path / name).write_text(f"value = '{name}'\n")
    text, contents = code_context(tmp_path, _localized("__init__.py", *names))
    assert list(contents) == names and "m4.py" in text


def test_a_large_project_shows_as_many_files_as_before(tmp_path):
    names = [f"m{n}.py" for n in range(6)]
    for name in names:
        (tmp_path / name).write_text("x = 1\n" * (EXTRA_CHARS // 12))
    assert list(code_context(tmp_path, _localized(*names))[1]) == names[:CONTEXT_FILES]


def test_only_a_proven_patch_is_called_validated():
    chosen = A.Candidate(1, 0.0, "", tests_ran=True, failures=0, passed=1, diff="+x\n")
    result = A.SafeModeResult(applied=True, candidates=[chosen], chosen=chosen)
    assert A.applied_note(result).startswith("[Safe mode: an UNPROVEN change was applied]")
    result.proven = True
    assert A.applied_note(result).startswith("[Safe mode: a validated fix was applied]")


def test_one_note_orders_the_one_test():
    from engine.coding.verification.acceptance import EXAMPLES_TITLE, acceptance_note, drop_minimal_note
    full, minimal = acceptance_note(None), acceptance_note(None, minimal=True)
    loop = SimpleNamespace(_pending_notes=["a", minimal, full, f"{minimal}\n{EXAMPLES_TITLE}\n1 -> 2"])
    drop_minimal_note(loop)
    assert loop._pending_notes == ["a", full, f"{EXAMPLES_TITLE}\n1 -> 2"]
