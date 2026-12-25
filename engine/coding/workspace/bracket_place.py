"""
Which bracket was never closed, for the syntax guard's message (edit_guard.py).

A parser stops where the text can no longer be read, not where the bracket was forgotten: with one `}` missing at line
110 of a 210-line file, tree-sitter and node name the last line, or line 1 when the whole file became an ERROR node.
The model is then shown lines that are right. The brackets themselves (the parser's own tokens, so those in strings and
comments do not count) and the indentation tell which one:

  unclosed(text, tokens)   (line, column, message) of the bracket with no closer; None when there is none to name

  - a closer that starts its line further left than the statement of the open bracket: that bracket was never closed
  - a closer of another kind than a bracket opened on its own line: that bracket
  - brackets still open at the end, all well indented: the innermost one

A closer in excess is not named: the parser stops on it, or close by, and is right more often than the indentation
(measured on brackets removed and doubled in the project's own files). Indentation is only read when the brackets do
not balance, so an unusual layout alone is never called an error. For the place and the words of a refusal already
decided, never for the verdict.
"""

from __future__ import annotations

from typing import NamedTuple

CLOSER = {"{": "}", "(": ")", "[": "]"}
OPENER = {closer: opener for opener, closer in CLOSER.items()}
TAB = 4


class Place(NamedTuple):
    line: int                 # 1-based
    column: int
    message: str


class _Open(NamedTuple):
    kind: str
    line: int
    column: int
    indent: int               # of the statement the bracket belongs to


def _balanced(tokens: list[tuple[str, int, int]]) -> bool:
    stack: list[str] = []
    for kind, _line, _column in tokens:
        if kind in CLOSER:
            stack.append(kind)
        elif not stack or stack.pop() != OPENER[kind]:
            return False
    return not stack


def _indent(line: str) -> int:
    expanded = line.expandtabs(TAB)
    return len(expanded) - len(expanded.lstrip())


def _unclosed(found: _Open) -> Place:
    return Place(found.line, found.column, f"the '{found.kind}' opened here is not closed ('{CLOSER[found.kind]}' missing)")


def unclosed(text: str, tokens: list[tuple[str, int, int]]) -> Place | None:
    """The bracket with no closer. tokens: (bracket, line, column), 1-based, in the order of the text."""
    if not tokens or _balanced(tokens):
        return None
    lines = text.split("\n")
    stack: list[_Open] = []
    statement: dict[int, int] = {}            # line -> indentation of the statement it continues ("    b) {" -> the "if")
    for kind, line, column in tokens:
        content = lines[line - 1] if 0 < line <= len(lines) else ""
        own = statement.get(line, _indent(content))
        if kind in CLOSER:
            stack.append(_Open(kind, line, column, own))
            continue
        if not stack:
            return None
        opened = stack[-1]
        first = not content[:column - 1].strip()
        if CLOSER[opened.kind] != kind:
            if not any(CLOSER[other.kind] == kind for other in stack):
                return None
            if opened.line != line and (not first or _indent(content) > opened.indent):
                return None                        # "  foo(a));" inside a block: the line is wrong, not the block
            return _unclosed(opened)
        if first and opened.line != line:
            indent = _indent(content)
            if indent < opened.indent:
                return _unclosed(opened)
            if indent > opened.indent and kind == "}":
                return None                        # a closer in excess
        stack.pop()
        if opened.line != line:
            statement[line] = opened.indent
    return _unclosed(stack[-1]) if stack else None


__all__ = ["Place", "unclosed"]
