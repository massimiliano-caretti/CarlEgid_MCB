"""
Python mutants as minimal in-place edits (engine/coding/verification/mutation/py_sites.py python_mutants_in_place),
compared with the reference path (python_mutants, the whole file unparsed):
  - the same mutants, each one the same program as the reference mutant once parsed;
  - comments and formatting kept: the edit touches only the mutated line;
  - a splice that would need parentheses gets them; an unparsable text gives no mutant.
"""

from __future__ import annotations

import ast
import difflib

from engine.coding.verification.mutation.py_sites import python_mutants, python_mutants_in_place

SOURCE = '''"""Totals."""

LIMIT = 10  # the cap


def total(values, strict=False):
    # sum the positive values
    result = 0
    for value in values:
        if value > 0 and not strict:
            result += value
        elif value < -LIMIT:
            raise ValueError("too small")  # keep
    return result * 2 + 1


def label(name):
    return "x" + name if name else ("é" + name)
'''


def changed(before: str, after: str) -> list[str]:
    return [line for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
            if line[:1] in "+-" and not line.startswith(("---", "+++"))]


def test_the_same_mutants_as_the_reference_path():
    lines = range(1, len(SOURCE.splitlines()) + 1)
    reference = python_mutants("totals.py", SOURCE, lines)
    in_place = python_mutants_in_place("totals.py", SOURCE, lines)
    assert len(reference) > 10
    assert [(m.line, m.operator, m.description) for m in in_place] == \
        [(m.line, m.operator, m.description) for m in reference]
    for spliced, unparsed in zip(in_place, reference):
        assert ast.unparse(ast.parse(spliced.source)) == unparsed.source


def test_comments_and_formatting_stay():
    for mutant in python_mutants_in_place("totals.py", SOURCE, range(1, len(SOURCE.splitlines()) + 1)):
        diff = changed(SOURCE, mutant.source)
        assert len(diff) == 2, (mutant.description, diff)                  # one line out, one line in
        assert diff[0][1:].strip() and diff[0][0] == "-" and diff[1][0] == "+"
        assert "# the cap" in mutant.source and "# sum the positive values" in mutant.source


def test_only_the_requested_lines_and_unparsable_text():
    only = python_mutants_in_place("totals.py", SOURCE, {14})
    assert only and {m.line for m in only} == {14}
    assert any("result * 2 - 1" in m.source or "result * 2 + 2" in m.source for m in only)
    assert python_mutants_in_place("broken.py", "def (:\n", {1}) == []


def test_non_ascii_text_before_the_site_keeps_its_columns():
    text = 'def f(a, b):\n    s = "éé"; return s if a < b else ""  # ok\n'
    comparison = [m for m in python_mutants_in_place("f.py", text, {2}) if m.operator == "comparison"]
    assert [m.source for m in comparison] == ['def f(a, b):\n    s = "éé"; return s if a <= b else ""  # ok\n']
