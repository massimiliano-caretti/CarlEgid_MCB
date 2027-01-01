"""
Which bracket was never closed, for the syntax guard's message (edit_guard.py).

A parser stops where the text can no longer be read, not where the bracket was forgotten: with one `}` missing at line
110 of a 210-line file, tree-sitter and node name the last line, or line 1 when the whole file became an ERROR node.
The model is then shown lines that are right. The brackets themselves (the parser's own tokens, so those in strings and
comments do not count) and the indentation tell which one:

  unclosed(text, tokens)     the bracket that seems to have no closer, and where the closer was expected; None = none
  proven(text, tokens, ok)   the same as (line, column, message), only when the text with that one closer added passes
                             ok(text): a missing quote, tag or operator also unbalances what follows, and is not a
                             bracket's fault

  unclosed_blocks(...)       several blocks never closed: each with the line that should have come after its end
  proven_blocks(...)         the same as (line, column, message), only when closing all of them passes ok(text)

  - a closer that starts its line further left than the statement of the open bracket: that bracket was never closed
  - a closer of another kind than a bracket opened on its own line: that bracket
  - brackets still open at the end, all well indented: the innermost one

Several blocks (trace 2026-12-25, v2/14: a 480-line test file whose four `test("...", () => {` had no `});`, refused with
"line 480: unexpected end of input"; the turn ended there): a block with an indented body, then a line back at the
block's own indentation that does not close it.

A closer in excess is not named: the parser stops on it, or close by, and is right more often than the indentation
(measured on brackets removed and doubled in the project's own files). Indentation is only read when the brackets do
not balance, so an unusual layout alone is never called an error. For the place and the words of a refusal already
decided, never for the verdict.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import NamedTuple

CLOSER = {"{": "}", "(": ")", "[": "]"}
OPENER = {closer: opener for opener, closer in CLOSER.items()}
TAB = 4
MAX_BLOCKS = 8            # blocks named in one message
MAX_TAIL = 5              # places tried at the end of the bracket's own line


class Place(NamedTuple):
    line: int                 # 1-based
    column: int
    message: str


class Unclosed(NamedTuple):
    kind: str
    line: int
    column: int
    before: tuple[int, int] | None      # (line, column) of the closer that came instead; None = the end of the text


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


def unclosed(text: str, tokens: list[tuple[str, int, int]]) -> Unclosed | None:
    """The bracket that seems to have no closer. tokens: (bracket, line, column), 1-based, in the order of the text."""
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
            return Unclosed(*opened[:3], (line, column))
        if first and opened.line != line:
            indent = _indent(content)
            if indent < opened.indent:
                return Unclosed(*opened[:3], (line, column))
            if indent > opened.indent and kind == "}":
                return None                        # a closer in excess
        stack.pop()
        if opened.line != line:
            statement[line] = opened.indent
    return Unclosed(*stack[-1][:3], None) if stack else None


def _closed(text: str, found: Unclosed) -> Iterator[str]:
    """The text with the missing closer added where it may belong: before the closer that came instead, or at the end
    of the bracket's own line (before its ; or ,)."""
    closer, lines = CLOSER[found.kind], text.split("\n")

    def with_closer(line: int, column: int) -> str:
        content = lines[line - 1]
        return "\n".join([*lines[:line - 1], content[:column] + closer + content[column:], *lines[line:]])

    if found.before is None:
        yield f"{text}\n{closer}\n"
    else:
        yield with_closer(found.before[0], found.before[1] - 1)
    own = lines[found.line - 1].rstrip()
    ends = [len(own)]
    while ends[-1] > found.column and own[ends[-1] - 1] in ";,{: )":       # "if (a {", "f(g(1);": inside the tail
        ends.append(ends[-1] - 1)
    for end in ends[:MAX_TAIL]:
        yield with_closer(found.line, end)


def proven(text: str, tokens: list[tuple[str, int, int]], ok: Callable[[str], bool]) -> Place | None:
    """The bracket never closed, when closing it is all the text needs."""
    found = unclosed(text, tokens)
    if found is None or not any(ok(candidate) for candidate in _closed(text, found)):
        return None
    return Place(found.line, found.column,
                 f"the '{found.kind}' opened here is not closed ('{CLOSER[found.kind]}' missing)")


class Block(NamedTuple):
    kinds: str                # the brackets its first line leaves open, "({"
    line: int
    column: int
    before: int | None        # the line that should come after its end; None = the end of the text

    @property
    def closers(self) -> str:
        return "".join(CLOSER[kind] for kind in reversed(self.kinds))


def unclosed_blocks(text: str, tokens: list[tuple[str, int, int]]) -> list[Block]:
    """Every block never closed, in the order of the text ([] when the indentation does not tell)."""
    lines = text.split("\n")
    by_line: dict[int, list[tuple[str, int]]] = {}
    for kind, line, column in tokens:
        by_line.setdefault(line, []).append((kind, column))
    stack: list[_Open] = []
    body: set[int] = set()                                     # first lines of the blocks followed by a deeper line
    found: list[Block] = []

    def close(first: int, before: int | None) -> None:
        opened = [item for item in stack if item.line == first]
        found.append(Block("".join(item.kind for item in opened), first, opened[0].column, before))
        stack[:] = [item for item in stack if item.line != first]

    for number, content in enumerate(lines, 1):
        if content.strip():
            indent = _indent(content)
            closing = content.lstrip()[0] in OPENER            # it closes a block of its own indentation, no deeper one
            while stack and stack[-1].line in body and indent + closing <= stack[-1].indent:
                close(stack[-1].line, number)
            if stack and indent > stack[-1].indent:
                body.add(stack[-1].line)
        for kind, column in by_line.get(number, ()):
            if kind in CLOSER:
                stack.append(_Open(kind, number, column, _indent(content)))
            elif not stack or CLOSER[stack[-1].kind] != kind:
                return []
            else:
                stack.pop()
    while stack:
        close(stack[-1].line, None)
    return sorted(found, key=lambda block: block.line)


def proven_blocks(text: str, tokens: list[tuple[str, int, int]], ok: Callable[[str], bool]) -> Place | None:
    """The blocks never closed, when closing them is all the text needs."""
    blocks = unclosed_blocks(text, tokens)
    if not blocks:
        return None
    lines = text.split("\n")
    for block in sorted(blocks, key=lambda item: (item.before or len(lines) + 1, item.line), reverse=True):
        # from the end, so the numbers before stay right; the inner block of two that end together is closed first
        lines.insert((block.before or len(lines) + 1) - 1, block.closers)
    if not ok("\n".join(lines)):
        return None
    shown = "; ".join(f"line {block.line} ('{block.closers}' missing " + (
        f"before line {block.before})" if block.before else "at the end)") for block in blocks[:MAX_BLOCKS])
    more = f"; and {len(blocks) - MAX_BLOCKS} more" if len(blocks) > MAX_BLOCKS else ""
    what = f"{len(blocks)} blocks are opened and never closed" if len(blocks) > 1 else "a block is opened and never closed"
    return Place(blocks[0].line, blocks[0].column, f"{what}: {shown}{more}")


__all__ = ["Block", "Place", "Unclosed", "proven", "proven_blocks", "unclosed", "unclosed_blocks"]
