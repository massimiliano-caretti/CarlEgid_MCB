"""An edit whose two texts are one whole function: done as replace_symbol does, when old_text misremembers a line."""

from __future__ import annotations

import pytest

from engine.tools.files import whole_definition
from engine.tools.files.edit import NotFoundError, Replacement, apply_replacement

JS = """// Money helpers.

export function format(cents, currency = "EUR") {
  if (!Number.isInteger(cents)) throw new TypeError("integer");
  const units = Math.abs(cents) / 100;
  // the sign goes first
  if (cents < 0) {
    return "-" + units.toFixed(2);
  }
  return units.toFixed(2);
}

export function sum(values) {
  return values.reduce((a, b) => a + b, 0);
}
"""
OLD_JS = """export function format(cents, currency = "EUR") {
    if (!Number.isInteger(cents)) throw new TypeError("integer");
    const units = Math.abs(cents) / 100;
    // the sign goes first, then the symbol
    if (cents < 0) {
        return "-" + units.toFixed(2);
    }
    return units.toFixed(2);
}"""
NEW_JS = OLD_JS.replace("units.toFixed(2)", "units.toLocaleString(\"it-IT\")")
PY = '''import re


class Report:
    def title(self):
        return "x"

    def lines(self, rows):
        found = []
        for row in rows:
            if row.skip:
                continue
            found.append(row.text.strip())
        return found
'''
OLD_PY = '''    def lines(self, rows):
        found = []
        for row in rows:
            if row.hidden:
                continue
            found.append(row.text.strip())
        return found'''


def apply(content: str, old: str, new: str, name: str) -> tuple[str, list[str]]:
    notes: list[str] = []
    return apply_replacement(content, Replacement(old, new), notes=notes, name=name), notes


def test_a_whole_function_misremembered_is_replaced_and_the_lost_lines_are_said():
    after, notes = apply(JS, OLD_JS, NEW_JS, "money.js")
    assert after.count("toLocaleString") == 2 and "toFixed" not in after
    assert after.count("export function format") == 1 and "export function sum(values)" in after
    assert after.startswith("// Money helpers.\n")
    assert len(notes) == 1 and "lines 3-11" in notes[0] and "`// the sign goes first`" in notes[0]


def test_a_method_keeps_its_place_and_its_indentation():
    after, notes = apply(PY, OLD_PY, OLD_PY.replace("found.append(row.text.strip())", "found.append(row.text)"), "report.py")
    assert "            found.append(row.text)\n" in after and "class Report:" in after and "def title" in after
    compile(after, "report.py", "exec")
    assert "`if row.skip:`" in notes[0]


@pytest.mark.parametrize("old, new, name", [
    (OLD_JS.replace("function format", "function other"), NEW_JS.replace("function format", "function other"), "money.js"),
    (OLD_JS, NEW_JS.replace("function format", "function render"), "money.js"),              # a rename: not the same name
    (OLD_JS + "\n\nformat(1);", NEW_JS, "money.js"),                                           # something around it
    (OLD_JS, NEW_JS, "money.txt"),                                                             # no definitions known
    (OLD_JS, NEW_JS.rsplit("}", 1)[0], "money.js"),                                            # not complete
], ids=["unknown name", "rename", "more than one definition", "no language", "cut"])
def test_anything_else_is_refused_as_always(old, new, name):
    with pytest.raises(NotFoundError):
        apply(JS, old, new, name)


def test_a_name_defined_twice_or_a_far_text_is_refused():
    with pytest.raises(NotFoundError):
        apply(PY + "\n\nclass Other:\n" + PY.split("class Report:\n")[1], OLD_PY, OLD_PY.replace("[]", "list()"), "report.py")
    far = "def lines(self, rows):\n" + "".join(f"    step_{n} = compute({n})\n" for n in range(9)) + "    return step_1"
    assert whole_definition.replacement(PY, far, far.replace("step_1", "step_2"), "report.py") is None


def test_an_exact_edit_and_a_short_definition_do_not_pass_here():
    after, notes = apply(JS, "return values.reduce", "return values.map", "money.js")
    assert "values.map" in after and notes == []
    short = "def title(self):\n    return 'y'"
    assert whole_definition.replacement(PY, short, short.replace("y", "z"), "report.py") is None
