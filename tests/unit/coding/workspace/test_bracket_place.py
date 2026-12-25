"""The syntax guard names the bracket never closed, not the end or the first line of the file (bracket_place.py)."""

from __future__ import annotations

import re

import pytest

from engine.coding.workspace.bracket_place import unclosed
from engine.coding.workspace.edit_guard import available_grammars, check_edit

UNITS = {
    ".ts": ("typescript", 'import { x } from "./x";\n', "export function f#(a: number) {\n  if (a > #) {\n    return a;\n  }\n  return x(a);\n}\n"),
    ".rs": ("rust", "use std::fmt;\n", "fn f#(a: i32) -> i32 {\n    if a > # {\n        return a;\n    }\n    a + #\n}\n"),
    ".c": ("c", "#include <stdio.h>\n", "int f#(int a) {\n  if (a > #) {\n    return a;\n  }\n  return #;\n}\n"),
    ".java": ("java", "", "class A# {\n  int f(int a) {\n    if (a > #) {\n      return a;\n    }\n    return #;\n  }\n}\n"),
    ".mjs": ("javascript", 'import x from "x";\n', "export function f#(a) {\n  if (a &&\n      a > #) {\n    return `${a} }`;\n  }\n  return x(a, {\n    b: #, // {\n  });\n}\n"),
}


def tokens(text: str) -> list[tuple[str, int, int]]:
    return [(char, number, column) for number, line in enumerate(text.split("\n"), 1)
            for column, char in enumerate(line, 1) if char in "{}()[]"]


@pytest.mark.parametrize("suffix", sorted(UNITS))
def test_a_block_never_closed_is_named_where_it_opens(suffix):
    language, head, unit = UNITS[suffix]
    if language not in available_grammars():
        pytest.skip(f"no grammar for {language}")
    good = head + "".join(unit.replace("#", str(i)) for i in range(20))
    assert check_edit(f"a{suffix}", None, good) is None
    lines = good.split("\n")
    # the closer of an inner "if", in the middle of the file
    closer = next(i for i in range(len(lines) // 2, len(lines)) if lines[i].strip() == "}" and lines[i - 1].strip().startswith("return")
                  and lines[i].startswith(" "))
    opener = next(i for i in range(closer, 0, -1) if lines[i].strip().endswith("{"))
    message = check_edit(f"a{suffix}", None, "\n".join(lines[:closer] + lines[closer + 1:]))
    assert int(re.search(r"\): line (\d+)", message).group(1)) == opener + 1
    assert "not closed ('}' missing)" in message and "was not applied" in message


def test_balanced_brackets_are_never_named_whatever_the_layout():
    assert unclosed("f(a,\n      b) {\n}\n  g();\n      }".replace("      }", ""), []) is None
    odd = "if (a &&\n        b) {\n   x();\n }\n"
    assert unclosed(odd, tokens(odd)) is None


def test_a_condition_on_two_lines_is_one_statement():
    text = "function f() {\n  if (a &&\n        b) {\n    x();\n  }\n  g(1;\n}\n"
    assert unclosed(text, tokens(text))[:2] == (6, 4)


def test_a_closer_in_excess_is_left_to_the_parser():
    for text in ("f(a));\n", "function f() {\n  g(a));\n}\n", "function f() {\n    }\n}\n"):
        assert unclosed(text, tokens(text)) is None


def test_several_open_at_the_end_name_the_innermost():
    text = "a {\n  b {\n    c(\n"
    assert unclosed(text, tokens(text))[:2] == (3, 6)
