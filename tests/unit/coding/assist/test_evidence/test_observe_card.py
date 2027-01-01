"""
agent.test_evidence, the run and the note (observe.py, py_harness.py, js_harness.py, card.py):

  - the Python harness imports the module, calls every function on the plan's cases and records value or error; a
    class is prepared (identifiers opened, money deposited) and each method row starts from a fresh object, with
    the attribute changes it made
  - the note shows the calls in the test's own syntax, both sides of every boundary and the error messages
  - the same calls on a changed copy of the code (same_calls) differ on a shown line: a test copying it catches it
  - a call that never returns is cut by the per-call timeout; a module that does not import is reported, not raised
  - the Node harness does the same for an ES module (skipped without node)
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest

from engine.coding.assist.probes.runner.execution import local_executor
from engine.coding.assist.test_evidence.card import TITLE, all_rows, select, shown_rows, table_note
from engine.coding.assist.test_evidence.observe import observe

LEDGER = '''
FEE_FROM = 1000


class Broke(Exception):
    pass


class Book:
    def __init__(self):
        self.funds = {}

    def open(self, name):
        if name in self.funds:
            raise ValueError(f"account {name} exists")
        self.funds[name] = 0

    def deposit(self, name, amount):
        if amount <= 0:
            raise ValueError("amount must be positive")
        if name not in self.funds:
            raise KeyError(name)
        self.funds[name] += amount

    def withdraw(self, name, amount):
        total = amount + (amount // 100 if amount > FEE_FROM else 0)
        if total > self.funds.get(name, 0):
            raise Broke(f"needs {total}")
        self.funds[name] -= total
        return total

    def balance(self, name):
        return self.funds.get(name, 0)


def band(score):
    if score >= 50:
        return "pass"
    return "fail"
'''

JS_MODULE = '''
export function band(score) {
  if (score >= 50) return "pass";
  return "fail";
}

export function initials(name) {
  if (name.length > 12) throw new RangeError("name too long");
  return name.split(" ").map((w) => w[0]).join("");
}
'''


def _observe(root: Path, files: list[str], tmp_path: Path, **kwargs):
    folder = tmp_path / "job"
    folder.mkdir(exist_ok=True)
    return asyncio.run(observe(root, files, local_executor, folder, python=sys.executable, **kwargs))


def _project(tmp_path: Path, text: str = LEDGER) -> Path:
    root = tmp_path / "project"
    (root / "bank").mkdir(parents=True)
    (root / "bank" / "__init__.py").write_text("")
    (root / "bank" / "book.py").write_text(text)
    return root


def test_the_python_harness_records_values_errors_and_prepared_objects(tmp_path):
    table = _observe(_project(tmp_path), ["bank/book.py"], tmp_path)
    assert table.not_run == "" and table.rows > 10 and table.seconds < 10
    note = table_note(table)
    assert note.startswith(TITLE)
    assert "band(49) -> 'fail'" in note and "band(50) -> 'pass'" in note
    assert "ValueError" in note and "amount must be positive" in note
    assert "Broke" in note and "needs" in note                           # a withdrawal beyond the funds
    assert "Book()" in note and ".deposit(" in note


def test_the_same_calls_on_a_changed_copy_differ_on_a_shown_line(tmp_path):
    root = _project(tmp_path)
    base = _observe(root, ["bank/book.py"], tmp_path)
    changed = _project(tmp_path / "copy", LEDGER.replace("if score >= 50:", "if score > 50:"))
    again = _observe(changed, ["bank/book.py"], tmp_path, same_calls=base)
    shown, mutated = shown_rows(base), all_rows(again)
    assert any(mutated.get(key) != value for key, value in shown.items())
    same = _observe(_project(tmp_path / "same"), ["bank/book.py"], tmp_path, same_calls=base)
    assert all_rows(same) == all_rows(base)                             # the harness is deterministic


def test_a_call_that_never_returns_is_cut_and_a_broken_module_is_reported(tmp_path):
    root = _project(tmp_path, "def spin(count):\n    while True:\n        pass\n\n\ndef ok(count):\n    return count\n")
    table = _observe(root, ["bank/book.py"], tmp_path, per_call_s=0.2, budget_s=3)
    assert "ok(" in table_note(table) and table.seconds < 8
    broken = _project(tmp_path / "broken", "import not_a_module_anywhere\n\ndef f(count):\n    return count\n")
    report = _observe(broken, ["bank/book.py"], tmp_path)
    assert report.rows == 0 and "not_a_module_anywhere" in report.not_run and table_note(report) == ""


def test_nothing_to_observe_is_said_plainly(tmp_path):
    root = _project(tmp_path, "_x = 1\n")
    assert _observe(root, ["bank/book.py"], tmp_path).not_run.startswith("no Python or JavaScript module")


def test_select_keeps_both_sides_of_a_change_and_one_row_per_outcome():
    rows = [{"c": i, "v": 0, "out": "fail" if i < 3 else "pass", "raised": False} for i in range(6)]
    cases = [[n] for n in range(6)]
    chosen = [row["c"] for row in select(rows, cases, [-1, 0, 0, 0, 0, 0])]
    assert 0 in chosen and 2 in chosen and 3 in chosen                # the base row and both sides of the change
    assert len(chosen) < 6


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_node_harness_records_an_es_module_in_javascript_syntax(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "package.json").write_text('{"type": "module"}')
    (root / "src" / "grade.js").write_text(JS_MODULE)
    table = _observe(root, ["src/grade.js"], tmp_path)
    note = table_note(table)
    assert table.not_run == "", table.not_run
    assert 'band(49) -> "fail"' in note and 'band(50) -> "pass"' in note
    assert "RangeError" in note and "name too long" in note
