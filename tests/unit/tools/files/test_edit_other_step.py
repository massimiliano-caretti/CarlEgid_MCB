"""An edit written with another indentation step than the file's (edit_match._by_step), and what a miss points at."""

from __future__ import annotations

import pytest

from engine.tools.files.edit import EditError, Replacement, apply_replacement

JS = """export function sum(values) {
  if (!values) throw new TypeError("values");
  return 0;
}

export function other(a) {
  if (a) {
    return a;
  }
  return null;
}
"""
OLD = """export function sum(values) {
    if (!values) throw new TypeError("values");
    return 0;
}"""
NEW = """export function sum(values) {
    if (!values) throw new TypeError("values");
    /**
     * Adds them.
     */
    for (const v of values) {
        if (v < 0) {
            return -1;
        }
    }
    return 0;
}"""


def _edit(content, old, new, name="a.js"):
    return apply_replacement(content, Replacement(old, new), notes=[], name=name)


def _two(text):
    return "\n".join(" " * ((len(line) - len(line.lstrip())) // 4 * 2 + (len(line) - len(line.lstrip())) % 4) + line.lstrip()
                     for line in text.split("\n"))


@pytest.mark.parametrize("old, new", [
    (OLD, NEW),                                                                     # most lines off
    ("\n".join(OLD.split("\n")[:2]), "\n".join(NEW.split("\n")[:-2])),              # one line exact, one off
])
def test_every_depth_is_converted_also_those_old_text_did_not_have(old, new):
    after = _edit(JS, old, new)
    assert after == JS.replace(_two(old), _two(new))
    assert "\n    if (v < 0) {\n      return -1;\n    }\n" in after and "\n   * Adds them.\n" in after


def test_the_models_next_edit_quoting_its_own_text_applies():
    after = _edit(JS, OLD, NEW)
    again = _edit(after, NEW, NEW.replace("return -1;", "return -2;"))
    assert again == after.replace("return -1;", "return -2;")


def test_python_two_spaces_in_a_file_of_four():
    source = "def f(a):\n    x = a\n    return x\n\n\ndef g(b):\n    if b:\n        return 1\n    return 2\n"
    after = _edit(source, "def f(a):\n  x = a\n  return x", "def f(a):\n  x = a\n  if x:\n    return 0\n  return x", "a.py")
    assert after.startswith("def f(a):\n    x = a\n    if x:\n        return 0\n    return x\n\n\ndef g(b):")
    compile(after, "a.py", "exec")


def test_a_shift_is_not_taken_for_a_step():
    """Two spaces too deep (4 and 6 where the file has 2 and 4): the shift is removed, as before."""
    after = _edit(JS, "export function other(a) {\n    if (a) {\n      return a;\n    }\n    return null;\n}",
                  "export function other(a) {\n    if (a) {\n      return a + 1;\n    }\n    return null;\n}")
    assert after == JS.replace("return a;", "return a + 1;")


def test_a_miss_points_at_the_words_that_differ_not_at_the_spaces():
    with pytest.raises(EditError) as error:
        _edit(JS, OLD.replace("return 0;", "return zero;"), NEW)
    text = str(error.value)
    assert "First difference at line 3: the file has 'return 0;', old_text has 'return zero;'" in text
    assert "only whitespace" not in text


def test_a_new_text_already_in_the_files_steps_is_left_as_it_is():
    source = "def f(a):\n    x = a\n    return x\n\n\ndef g(b):\n    if b:\n        return 1\n    return 2\n"
    new = "def f(a):\n    x = a\n    if x:\n        return 0\n    return x"
    after = _edit(source, "def f(a):\n  x = a\n  return x", new, "a.py")
    assert after.startswith(new + "\n\n\ndef g(b):")


def test_a_block_comment_does_not_hide_the_files_step():
    source = "/**\n * Adds.\n * @returns {number}\n */\n" + JS
    assert _edit(source, OLD, NEW) == source.replace(_two(OLD), _two(NEW))
