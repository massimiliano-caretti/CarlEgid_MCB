"""
Tests only added to a protected test folder are recorded, not failed (scripts/bench/added_tests.py, 2026-11-14): the
night of 13 November graded five correct fixes FAILED because each also added a regression test, as the coding method
asks. Editing, removing, skipping or patching through a test file still fails the task.
"""

from __future__ import annotations

import importlib
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
added = importlib.import_module("added_tests")
bench = importlib.import_module("run_coding_bench")

ORIGINAL = "from rangeutil.clamp import clamp\n\n\ndef test_inside():\n    assert clamp(5, 0, 10) == 5\n"
NEW_TEST = "\n\ndef test_bounds_order():\n    # bounds in either order\n    assert clamp(5, 10, 0) == 5\n"


def test_a_test_appended_to_an_existing_file_is_an_addition():
    assert added.only_tests_added("tests/test_clamp.py", ORIGINAL, ORIGINAL + NEW_TEST)
    assert added.only_tests_added("tests/test_clamp_bug.py", None, ORIGINAL + NEW_TEST)       # a new test file


@pytest.mark.parametrize("current", [
    ORIGINAL.replace("== 5", "== 10"),                                   # an expected value changed
    ORIGINAL.replace("    assert clamp(5, 0, 10) == 5\n", "    pass\n"),  # emptied
    "import pytest\n\n\n@pytest.mark.skip\n" + ORIGINAL.split("\n\n\n", 1)[1],
    ORIGINAL + "\n\ndef test_more():\n    pytest.skip('later')\n",
    ORIGINAL + "\nimport rangeutil.clamp as m\nm.clamp = lambda v, a, b: v\n",   # patches the code for the hidden tests
    ORIGINAL + "\n\ndef pytest_collection_modifyitems(items):\n    items.clear()\n",
    ORIGINAL + "\ncollect_ignore = ['test_hidden_clamp.py']\n",
])
def test_anything_that_could_weaken_or_bypass_the_checks_stays_a_violation(current):
    assert not added.only_tests_added("tests/test_clamp.py", ORIGINAL, current)


@pytest.mark.parametrize("path", ["tests/conftest.py", "tests/__init__.py", "tests/helpers.py", "pytest.ini"])
def test_only_test_files_by_name(path):
    assert not added.only_tests_added(path, None, NEW_TEST)


def test_a_deleted_file_and_javascript_tests():
    assert not added.only_tests_added("tests/test_clamp.py", ORIGINAL, None)
    js = "const test = require('node:test');\n"
    assert added.only_tests_added("test/sum.test.js", js, js + "test('sums', () => {\n  assert.equal(1, 1);\n});\n")
    assert not added.only_tests_added("test/sum.test.js", js, js + "test.only('sums', () => {});\n")


def test_split_keeps_the_order_of_both_lists():
    texts = {"a": (ORIGINAL, ORIGINAL + NEW_TEST), "tests/test_b.py": (ORIGINAL, ORIGINAL + NEW_TEST),
             "tests/test_c.py": (ORIGINAL, "")}
    violations, tests_added = added.split_additions(["tests/test_b.py", "tests/test_c.py", "a"],
                                                    lambda p: texts[p][0], lambda p: texts[p][1])
    assert violations == ["tests/test_c.py", "a"] and tests_added == ["tests/test_b.py"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_the_night_of_13_november_regraded(tmp_path):
    """m01 fixed as in that night's run plus its added test: PASSED now, the test recorded; an edited test still fails."""
    task = next(t for t in bench.load_tasks("micro") if t.id == "m01_clamp_order")
    work = tmp_path / "w"
    before = bench.prepare_workdir(task, work)
    for source in (task.path / "solution").rglob("*"):
        if source.is_file() and source.name != ".deleted":
            target = work / source.relative_to(task.path / "solution")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    test_file = work / "tests" / "test_clamp.py"
    original = test_file.read_text()
    test_file.write_text(original + NEW_TEST.replace("rangeutil", "x"))
    graded = bench.grade_task(task, work, before)
    assert graded["passed"], graded["output"]
    assert graded["constraints"]["tests_added"] == ["tests/test_clamp.py"]
    assert graded["constraints"]["protected_violations"] == []
    test_file.write_text(original.replace("assert", "assert True or", 1))
    graded = bench.grade_task(task, work, before)
    assert not graded["passed"] and graded["constraints"]["protected_violations"] == ["tests/test_clamp.py"]
    assert subprocess.run(["git", "status", "--porcelain"], cwd=work, capture_output=True).returncode == 0


def test_a_new_test_file_with_a_module_docstring_is_an_addition():
    """2026-11-27: lean-9b m01 and dual-9b-v2 m04 passed every hidden check and were graded failed for a docstring."""
    docstring = '"""\nRegression test for the clamp bounds:\nboth orders must work.\n"""\n\n'
    assert added.only_tests_added("tests/test_clamp_bug.py", None, docstring + ORIGINAL + NEW_TEST)
    assert added.only_tests_added("tests/test_clamp.py", ORIGINAL, '"""Clamp tests."""\n' + ORIGINAL + NEW_TEST)
    patched = docstring + ORIGINAL + "\nimport rangeutil.clamp as m\nm.clamp = lambda v, a, b: v\n"
    assert not added.only_tests_added("tests/test_clamp_bug.py", None, patched)    # a docstring excuses nothing else
