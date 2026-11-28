"""
F110 red/green reproduction: a new test proves a fix only when it FAILS ON AN ASSERTION (or the bug's own error) on
the original code and passes on the changed code. A red caused by an import error, a collection or syntax error, a
missing fixture or a name the old code does not have is not a reproduction (reported "unproven", never "effective").
Real pytest processes on a tiny project in tmp_path; no model, no network.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest

from engine.coding.verification import VerificationSession
from engine.coding.verification.redgreen import wrong_red

CALC = "def clamp(x, lo, hi):\n    return x\n"                                   # the bug: no clamping
CALC_FIXED = "def clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n"
WRAP = CALC_FIXED + "\n\ndef wrap(x, n):\n    return x % n\n"                   # the fix adds a new function too
TEST_OLD = "from calc import clamp\n\n\ndef test_inside():\n    assert clamp(1, 0, 3) == 1\n"
NEW_TEST = "\n\ndef test_clamps_high():\n    assert clamp(5, 0, 3) == 3\n"
TARGET = "tests/test_calc.py::test_clamps_high"
WRAPS = "tests/test_calc.py::test_wraps"


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def run_turn(tmp_path: Path, source: str, tests: str, before: dict[str, str] | None = None,
             after: dict[str, str] | None = None):
    """A turn that writes `source` into calc.py (plus the `after` files) and `tests` into the test file."""
    root = tmp_path / "proj"
    write(root, {"pytest.ini": "[pytest]\n", "calc.py": CALC, "tests/test_calc.py": TEST_OLD, **(before or {})})
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard")
    for relative, text in {"calc.py": source, **(after or {}), "tests/test_calc.py": tests}.items():
        asyncio.run(session.before_edit([root / relative]))
        write(root, {relative: text})
        session.note_edit(root / relative)
    try:
        report = asyncio.run(session.finalize())
    finally:
        session.cleanup()
    assert report.proofs, report.skipped
    return report.proofs[0], report


# --------------------------------------------------------------------------- #
# Red for the expected bug, then green
# --------------------------------------------------------------------------- #

def test_assertion_failure_before_and_pass_after_is_a_reproduction(tmp_path):
    proof, report = run_turn(tmp_path, CALC_FIXED, TEST_OLD + NEW_TEST)
    assert proof["effective"] == [TARGET] and not proof["unproven"] and not proof["ineffective"]
    assert not report.of_kind("ineffective_test")
    red = [r for r in report.records if r.source == "redgreen" and r.in_copy]
    assert red and TARGET in red[-1].failed                                   # red in the original copy
    assert any(TARGET in r.passed for r in report.records if not r.in_copy)  # green in the project


def test_a_test_that_passes_before_too_is_not_a_reproduction(tmp_path):
    proof, report = run_turn(tmp_path, CALC_FIXED, TEST_OLD + "\n\ndef test_low_ok():\n    assert clamp(0, 0, 3) == 0\n")
    assert proof["ineffective"] == ["tests/test_calc.py::test_low_ok"] and not proof["effective"]
    assert report.of_kind("ineffective_test")


def test_extra_tests_beside_a_proving_one_do_not_block(tmp_path):
    # lean-9b m01 (2026-11-23): the fix was proven by one new test; the extra ones guarding what already worked blocked
    extra = "\n\ndef test_low_ok():\n    assert clamp(0, 0, 3) == 0\n"
    proof, report = run_turn(tmp_path, CALC_FIXED, TEST_OLD + NEW_TEST + extra)
    assert proof["effective"] == [TARGET] and proof["ineffective"] == ["tests/test_calc.py::test_low_ok"]
    found = report.of_kind("ineffective_test")
    assert found and all(not f.blocking for f in found)
    middle = "\n\ndef test_middle():\n    assert clamp(2, 0, 3) == 2\n"
    alone = run_turn(tmp_path / "alone", CALC_FIXED, TEST_OLD + middle)[1].of_kind("ineffective_test")
    assert alone and alone[0].blocking                                     # without a proving test it still blocks


def test_the_bugs_own_error_in_the_source_is_a_reproduction(tmp_path):
    # the old code raises inside the function under test (a NameError in calc.py): that IS the bug
    buggy = "def clamp(x, lo, hi):\n    return bound(x)\n"
    proof, _ = run_turn(tmp_path, CALC_FIXED, TEST_OLD + NEW_TEST, before={"calc.py": buggy})
    assert proof["effective"] == [TARGET]


# --------------------------------------------------------------------------- #
# Red for another reason: not a reproduction
# --------------------------------------------------------------------------- #

NOT_A_REPRODUCTION = {
    # the old module lacks the new function: collection error (module-level import)
    "module_import": "from calc import clamp, wrap\n\n\ndef test_inside():\n    assert clamp(1, 0, 3) == 1\n"
                     "\n\ndef test_wraps():\n    assert wrap(5, 3) == 2\n",
    # the same import inside the test: pytest says FAILED, but the cause is an ImportError
    "local_import": TEST_OLD + "\n\ndef test_wraps():\n    from calc import wrap\n    assert wrap(5, 3) == 2\n",
    # a name the old module does not have, reached through the module: AttributeError raised in the test
    "missing_attribute": "import calc\n" + TEST_OLD + "\n\ndef test_wraps():\n    assert calc.wrap(5, 3) == 2\n",
    # a star import: the old module does not define the name, a NameError raised in the test
    "missing_name": "from calc import *  # noqa\n" + TEST_OLD + "\n\ndef test_wraps():\n    assert wrap(5, 3) == 2\n",
}


@pytest.mark.parametrize("case", sorted(NOT_A_REPRODUCTION))
def test_import_and_missing_name_reds_are_not_reproductions(tmp_path, case):
    proof, report = run_turn(tmp_path, WRAP, NOT_A_REPRODUCTION[case])
    assert WRAPS in proof["unproven"], proof
    assert WRAPS not in proof["effective"] and not report.of_kind("ineffective_test")
    assert any("not conclusive" in reason for reason in report.skipped)


def test_syntax_error_in_the_old_source_is_not_a_reproduction(tmp_path):
    proof, _ = run_turn(tmp_path, CALC_FIXED, TEST_OLD + NEW_TEST,
                        before={"calc.py": "def clamp(x, lo, hi)\n    return x\n"})
    assert TARGET in proof["unproven"] and not proof["effective"]


def test_missing_fixture_before_is_not_a_reproduction(tmp_path):
    # the fixture is new in a helper module of the project: on the old code it is not found (a setup error)
    helpers_new = "import pytest\n\n\n@pytest.fixture\ndef limits():\n    return (0, 3)\n"
    tests = ("from calc import clamp\nfrom helpers import *  # noqa\n\n\ndef test_inside():\n"
             "    assert clamp(1, 0, 3) == 1\n\n\ndef test_with_limits(limits):\n    assert clamp(5, *limits) == 3\n")
    proof, _ = run_turn(tmp_path, CALC_FIXED, tests, before={"helpers.py": "import pytest\n"},
                        after={"helpers.py": helpers_new})
    assert proof["unproven"] == ["tests/test_calc.py::test_with_limits"] and not proof["effective"]


def test_wrong_red_reasons():
    assert wrong_red("E   AssertionError: assert 5 == 3\ntests/test_calc.py:9: AssertionError") == ""
    assert wrong_red("E   ImportError: cannot import name 'wrap' from 'calc'") == "import error"
    assert wrong_red("E   ModuleNotFoundError: No module named 'calc2'") == "import error"
    assert wrong_red("E     File \"calc.py\", line 1\nE   SyntaxError: expected ':'") == "syntax error"
    assert wrong_red("E       fixture 'limits' not found") == "missing fixture"
    assert wrong_red("E   NameError: name 'wrap' is not defined\ntests/test_calc.py:9: NameError") == "missing name"
    assert wrong_red("E   AttributeError: module 'calc' has no attribute 'wrap'\n"
                     "tests/test_calc.py:9: AttributeError") == "missing name"
    # raised inside the code under test: the bug's own error
    assert wrong_red("E   NameError: name 'bound' is not defined\ncalc.py:2: NameError") == ""
    assert wrong_red("E   AttributeError: 'NoneType' object has no attribute 'x'\n"
                     "tests/test_calc.py:9: AttributeError") == ""
    # JavaScript: the innermost frame is the first of the stack
    assert wrong_red("error: 'calc.wrap is not a function'\nname: 'TypeError'\n"
                     "  TestContext.<anonymous> (/p/calc.test.js:5:47)") == "missing name"
    assert wrong_red("TypeError: opts.cb is not a function\n    at run (/p/calc.js:3:9)\n"
                     "    at Object.<anonymous> (/p/calc.test.js:5:47)") == ""


# --------------------------------------------------------------------------- #
# The node test runner (when node is installed)
# --------------------------------------------------------------------------- #

JS_CALC = "exports.clamp = (x, lo, hi) => x;\n"
JS_FIXED = "exports.clamp = (x, lo, hi) => Math.max(lo, Math.min(x, hi));\nexports.wrap = (x, n) => x % n;\n"
JS_OLD = ("const test = require('node:test');\nconst assert = require('node:assert');\nconst calc = require('./calc.js');\n"
          "\ntest('inside', () => { assert.strictEqual(calc.clamp(1, 0, 3), 1); });\n")
JS_NEW = JS_OLD + ("\ntest('clamps high', () => { assert.strictEqual(calc.clamp(5, 0, 3), 3); });\n"
                   "\ntest('wraps', () => { assert.strictEqual(calc.wrap(5, 3), 2); });\n")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_node_runner_red_green(tmp_path):
    root = tmp_path / "proj"
    write(root, {"package.json": json.dumps({"name": "p", "scripts": {"test": "node --test"}}), "calc.js": JS_CALC,
                 "calc.test.js": JS_OLD})
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard")
    for relative, text in (("calc.js", JS_FIXED), ("calc.test.js", JS_NEW)):
        asyncio.run(session.before_edit([root / relative]))
        write(root, {relative: text})
        session.note_edit(root / relative)
    try:
        report = asyncio.run(session.finalize())
    finally:
        session.cleanup()
    proof = report.proofs[0]
    assert proof["effective"] == ["calc.test.js::clamps high"]               # an assertion fails on the old code
    assert proof["unproven"] == ["calc.test.js::wraps"]                       # the old module lacks the export
    assert "calc.test.js::inside" not in proof["checked"]                     # unchanged: only a test appended after it
    assert not report.of_kind("ineffective_test")


# --------------------------------------------------------------------------- #
# The debugging protocol's reproduction test (engine/coding/analysis/reproduction.py)
# --------------------------------------------------------------------------- #

PYTEST_RED = {
    "assertion": ">       assert clamp(5, 0, 3) == 3\nE       assert 5 == 3\ntests/test_calc.py:9: AssertionError",
    "source_error": ">       return bound(x)\nE       NameError: name 'bound' is not defined\ncalc.py:2: NameError",
    "import": ">       from calc import wrap\nE   ImportError: cannot import name 'wrap' from 'calc'",
    "syntax": "E     File \"calc.py\", line 1\nE   SyntaxError: expected ':'\nERROR collecting tests/test_calc.py",
    "fixture": "E       fixture 'limits' not found",
    "missing_attribute": ">       assert calc.wrap(5, 3) == 2\nE       AttributeError: module 'calc' has no attribute 'wrap'\n"
                         "tests/test_calc.py:9: AttributeError",
    "missing_name": ">       assert wrap(5, 3) == 2\nE       NameError: name 'wrap' is not defined\n"
                    "tests/test_calc.py:9: NameError",
}


@pytest.mark.parametrize("case", sorted(PYTEST_RED))
def test_reproduction_test_confirmed_only_for_the_bug(case):
    from engine.coding.analysis.reproduction import failure_relates

    relates, reason = failure_relates(PYTEST_RED[case] + "\nFAILED", "clamp does not clamp values above hi")
    assert relates == (case in ("assertion", "source_error")), (case, reason)


def test_reproduction_of_a_reported_missing_name_is_confirmed():
    from engine.coding.analysis.reproduction import failure_relates

    assert failure_relates(PYTEST_RED["missing_name"], "NameError: name 'wrap' is not defined")[0]
