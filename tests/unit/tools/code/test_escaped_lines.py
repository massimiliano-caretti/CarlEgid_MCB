"""A one-line script with its line breaks written as backslash + n (live 2026-10-24, lfm2.5:8b: SyntaxError)."""

from __future__ import annotations

from engine.tools.code.execution import escaped_lines


def test_a_one_line_script_with_written_line_breaks_gets_real_ones():
    code = 'import os\\npath = "/x y/a.png"\\nif os.path.exists(path):\\n    print("yes")\\nelse:\\n    print("no")'
    assert escaped_lines(code) == 'import os\npath = "/x y/a.png"\nif os.path.exists(path):\n    print("yes")\nelse:\n    print("no")'


def test_valid_code_is_never_touched():
    assert escaped_lines('print("a\\nb")') is None                  # a one-liner that compiles: its \n is a string's
    assert escaped_lines("x = 1\nprint(x)") is None                   # real line breaks
    assert escaped_lines("def (\\n") is None                          # broken either way: as written
