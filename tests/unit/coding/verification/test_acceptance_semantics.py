"""
Verification semantics of the turn's own tests and where they live (engine/coding/verification: classification.py,
redgreen.negative_case, acceptance.py, session.py; engine/coding/analysis/reproduction.py):
  - a test written in the turn that fails BEFORE any source edit is "acceptance pending" (not blocking); after the
    first source edit it is "not yet green": not blocking after an edit batch, blocking at the final check; never a
    "regression" (the model would weaken its own acceptance tests to match the code)
  - the red/green proof reports a negative-case test (asserts only what must not happen, or quotes a negative example
    of the request) as ineffective WITHOUT blocking; a positive test that passes on the old code still blocks
  - the acceptance-first note and the coding method name the project's tests folder, never outputs/ or the workspace
  - standard: a cheap mutation sample when the turn added tests (agent.mutation_on_new_tests); off or no new test = none
The Python scenarios run real pytest processes on tiny projects in tmp_path.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.coding.verification import acceptance
from engine.coding.verification.acceptance import acceptance_note
from engine.coding.verification.redgreen import negative_case
from tests.unit.coding.verification.test_verification_core import (CALC, CALC_FIXED, TEST_CALC, edit, kinds, make_project,
                                                                    new_session, write)

CLAMP_TESTS = TEST_CALC.replace("import add", "import add, clamp") + (
    "\n\ndef test_clamp():\n    assert clamp(5, 0, 3) == 3\n    assert clamp(-1, 0, 3) == 0\n")
WRONG_FIX = CALC.replace("return x", "return min(x, hi)")          # the upper bound only: test_clamp still fails
CLAMP_TEST_ID = "tests/test_calc.py::test_clamp"


def impact(session):
    return asyncio.run(session.run_impact())


# --------------------------------------------------------------------------- #
# The turn's own tests: acceptance pending -> not yet green -> green (never "regression")
# --------------------------------------------------------------------------- #

def test_new_tests_are_acceptance_pending_then_not_yet_green_never_regressions(tmp_path):
    from engine.agents.review.evidence_port import TurnEvidence, merge_verification

    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)
    # 1. the acceptance test first: red before any source edit = expected, not blocking, not re-run for flakiness
    edit(session, root, "tests/test_calc.py", CLAMP_TESTS)
    report = impact(session)
    assert kinds(report) == {"acceptance_pending": [CLAMP_TEST_ID]} and report.ok
    note = report.note_for_model()
    assert "Your new tests (not blocking at this stage)" in note and "[acceptance_pending]" in note
    assert "fail as expected" in note and "do not weaken" in note and "regression" not in note
    assert all(r.source != "flaky_rerun" for r in session.evidence.records)
    # 2. a first (wrong) source edit: still red = "not yet green", not blocking after an edit batch
    edit(session, root, "calc.py", WRONG_FIX)
    report = impact(session)
    assert kinds(report) == {"not_yet_green": [CLAMP_TEST_ID]}
    [finding] = report.findings
    assert not finding.blocking and finding.severity == "warning" and "keep implementing" in finding.details
    # 3. the final check with the test still red: blocking (a fix round), still not a regression; in the card
    report = asyncio.run(session.finalize())
    assert [f.kind for f in report.blocking] == ["not_yet_green"] and "regression" not in kinds(report)
    assert report.blocking[0].severity == "error" and "must pass before you finish" in report.blocking[0].details
    assert "Problems to fix" in report.note_for_model(fix=True)
    evidence = TurnEvidence()
    merge_verification(evidence, session)
    assert [f["kind"] for f in evidence.findings] == ["not_yet_green"]
    # 4. the real fix: green, proven by red/green; standard + tests added = a cheap mutation sample (<= 6 mutants)
    edit(session, root, "calc.py", CALC_FIXED)
    report = asyncio.run(session.finalize())
    assert report.ok and not ({"not_yet_green", "acceptance_pending"} & set(kinds(report)))
    assert report.proofs and report.proofs[0]["effective"] == [CLAMP_TEST_ID]
    assert session.mutation_report is not None and not session.mutation_report.not_run, session.mutation_report
    assert 0 < len(session.mutation_report.mutants) <= 6
    evidence = TurnEvidence()
    merge_verification(evidence, session)
    assert evidence.mutation and evidence.mutation["total"] == len(session.mutation_report.mutants)
    session.cleanup()


def test_mutation_sample_only_when_tests_were_added_and_enabled(tmp_path):
    from engine.coding.verification.loop_hooks import security_options

    assert security_options(SimpleNamespace(mutation_on_new_tests=False))["mutation_on_new_tests"] is False
    assert security_options(SimpleNamespace())["mutation_on_new_tests"] is True
    root = make_project(tmp_path / "off")
    session = new_session(root, tmp_path / "s1", security={"mutation_on_new_tests": False})
    edit(session, root, "calc.py", CALC_FIXED)
    edit(session, root, "tests/test_calc.py", CLAMP_TESTS)
    report = asyncio.run(session.finalize())
    assert report.ok and session.mutation_report is None                       # off: no mutation at standard
    session.cleanup()
    root = make_project(tmp_path / "sources-only")
    session = new_session(root, tmp_path / "s2")
    edit(session, root, "calc.py", CALC_FIXED)
    report = asyncio.run(session.finalize())
    assert report.ok and session.mutation_report is None                       # no test added: no sample
    session.cleanup()


# --------------------------------------------------------------------------- #
# Negative cases in the red/green proof
# --------------------------------------------------------------------------- #

AGENDA = "def format_line(title, tags=()):\n    return title\n"
AGENDA_TAGGED = ("def format_line(title, tags=()):\n    if tags:\n        return f\"{title} [{', '.join(sorted(tags))}]\"\n"
                 "    return title\n")
AGENDA_TESTS = ("from agenda import format_line\n\n\n"
                "def test_plain():\n    assert format_line('x') == 'x'\n\n\n"
                "def test_with_tags():\n    assert format_line('Meeting', ['work', 'urgent']) == 'Meeting [urgent, work]'\n\n\n"
                "def test_no_tags_unchanged():\n    assert '[' not in format_line('Meeting')\n\n\n"
                "def test_example_case():\n    assert format_line('Solo') == 'Solo'\n\n\n"
                "def test_weak_positive():\n    assert format_line('A') == 'A'\n")


def test_negative_case_tests_are_ineffective_without_blocking(tmp_path):
    root = tmp_path / "agenda"
    write(root, {"pytest.ini": "[pytest]\n", "agenda.py": AGENDA,
                 "tests/test_agenda.py": "from agenda import format_line\n\n\ndef test_plain():\n    assert format_line('x') == 'x'\n"})
    session = new_session(root, tmp_path)
    session.negative_examples = ["format_line('Solo')"]       # a negative example of the request ("stays unchanged")
    edit(session, root, "agenda.py", AGENDA_TAGGED)
    edit(session, root, "tests/test_agenda.py", AGENDA_TESTS)
    report = asyncio.run(session.finalize())
    found = report.of_kind("ineffective_test")
    negative = next(f for f in found if f.severity == "info")
    positive = next(f for f in found if f.severity == "warning")
    assert not positive.blocking                     # test_with_tags proves the change: the weak one is only reported
    assert sorted(negative.test_ids) == ["tests/test_agenda.py::test_example_case", "tests/test_agenda.py::test_no_tags_unchanged"]
    assert negative.severity == "info" and "negative case" in negative.details and "not a problem" in negative.details
    assert str(negative.message).startswith("2 negative-case test(s) also pass")
    assert positive.test_ids == ["tests/test_agenda.py::test_weak_positive"] and positive.severity == "warning"
    assert report.proofs[0]["effective"] == ["tests/test_agenda.py::test_with_tags"]
    assert set(report.proofs[0]["ineffective"]) == set(negative.test_ids) | set(positive.test_ids)
    note = report.note_for_model(fix=True)
    assert "test_weak_positive" in note and "test_no_tags_unchanged" in note
    session.cleanup()


SHAPES = '''import pytest
import unittest


def test_raises():
    with pytest.raises(ValueError):
        int("x")


def test_not_in():
    assert "a" not in "xyz"


def test_empty():
    assert [] == []
    assert not "".strip()


def test_none():
    assert dict().get("k") is None


def test_mixed():
    assert "a" not in "xyz"
    assert len("abc") == 3


def test_no_assertion():
    print("nothing")


class Cases(unittest.TestCase):
    def test_raises_method(self):
        with self.assertRaises(KeyError):
            {}["k"]

    def test_equal_empty(self):
        self.assertEqual([], [])

    def test_positive(self):
        self.assertEqual(1 + 1, 2)
'''
JS_SHAPES = '''test("rejects bad input", () => {
  expect(() => parse("")).toThrow();
  expect(parse("a")).not.toContain("b");
});
test("parses", () => {
  expect(parse("a")).toBe("a");
});
'''


def test_negative_case_recognises_the_assertion_shapes(tmp_path):
    root = tmp_path / "shapes"
    write(root, {"tests/__init__.py": "", "tests/test_shapes.py": SHAPES, "src/thing.test.js": JS_SHAPES})

    def negative(target, framework="pytest", examples=None):
        return negative_case(framework, root, target, examples)

    for name in ("test_raises", "test_not_in", "test_empty", "test_none", "Cases::test_raises_method", "Cases::test_equal_empty"):
        assert negative(f"tests/test_shapes.py::{name}"), name
    for name in ("test_mixed", "test_no_assertion", "Cases::test_positive"):
        assert not negative(f"tests/test_shapes.py::{name}"), name
    assert negative("tests.test_shapes.Cases.test_raises_method", "unittest")
    assert not negative("tests.test_shapes.Cases.test_positive", "unittest")
    assert negative("src/thing.test.js::rejects bad input", "jest") and not negative("src/thing.test.js::parses", "jest")
    assert not negative("tests/test_missing.py::test_x") and not negative("tests/test_shapes.py::test_absent")
    # the input of a negative example of the request, quoted by the test: a negative case whatever its assertions
    assert negative("tests/test_shapes.py::test_mixed", examples=['len("abc")'])
    assert not negative("tests/test_shapes.py::test_mixed", examples=["ab"])            # too short to mean anything


# --------------------------------------------------------------------------- #
# Where the project's tests go
# --------------------------------------------------------------------------- #

def test_notes_name_the_projects_tests_folder(tmp_path):
    from engine.agents.prompts.prompts import CODING_MODE, WORKING_METHOD

    with_tests, nested, beside, bare = (tmp_path / name for name in ("a", "b", "c", "d"))
    write(with_tests, {"tests/test_a.py": "", "a.py": ""})
    write(nested, {"src/__tests__/a.test.js": "", "src/a.js": ""})
    write(beside, {"pkg/x.go": "", "pkg/x_test.go": "", "go.mod": "", "node_modules/dep/dep.test.js": ""})
    write(bare, {"main.py": ""})
    location = acceptance.tests_location
    assert location(with_tests) == "the tests/ folder" and acceptance.tests_folder(with_tests) == "tests/"
    assert location(nested) == "the src/__tests__/ folder"
    assert location(beside) == "the folder of the module they test, as the project does (e.g. pkg/x_test.go)"
    assert location(bare) == "a tests/ folder at the project root (create it)" == location(None)
    note = acceptance_note(with_tests)
    assert "in the tests/ folder: NOT in outputs/ and NOT in the chat working folder" in note
    assert "acceptance pending" in note and note.startswith("[Acceptance tests first]")
    # the coding method agrees; the generic "save elsewhere in outputs/" rule stays for the non-coding method
    assert "never in outputs/ or the chat working folder" in CODING_MODE
    assert "create the file in outputs/" in WORKING_METHOD and "create the file in outputs/" not in CODING_MODE
