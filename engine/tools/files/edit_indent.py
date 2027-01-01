"""
Exact mode (agent.edit_matching: exact): an edit whose text is in the file, once, line by line, and differs only in the
spaces at the edges of the lines, all in one regular way. It is applied, new_text re-indented the same way, and the
result says so (NOTE).

18 edits of the recorded coding runs failed on "not found" (~495 s of model time); 8 differed in whitespace alone over
the whole block, as a JavaScript file with 2-space steps quoted with 4. edit_match.py already places a block shifted or
drifted by the same number of spaces; what is left, for edit_file / multi_edit after those rules and for apply_patch:

  shift     every line has the same spaces more or less, and some also differ in trailing spaces: every indentation
            keeps its distance from the others. Any language whose strings can be read here, Python included
  step      another indentation step (4 -> 2, spaces -> tabs), the same nesting line by line: only in the languages of
            STEP_FREE, where indentation carries no meaning. Never Python, YAML, Makefile, Haml / Pug, Markdown

Refused, with the error of always (None here): more than one block of the file equal to old_text without its edge
spaces; lines that follow no single rule; a new_text line the rule cannot place; a string, template or heredoc on several
lines in the replaced block or in the new one (its spaces are content, not layout); a file that cannot be parsed to know
that.
"""

from __future__ import annotations

import logging
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import PurePath
from typing import Callable, Iterable

from engine.tools.files.edit_match import _indent, indent_unit

logger = logging.getLogger(__name__)

NOTE = ("(old_text matched lines {first}-{last} but for its indentation: {how}. The indentation of new_text was adapted "
        "to the file's.)")
_GRAMMARS = {
    "javascript": "js mjs cjs jsx", "typescript": "ts mts cts", "tsx": "tsx", "java": "java", "cpp": "c h cc cpp cxx hpp hh",
    "csharp": "cs", "go": "go", "rust": "rs", "kotlin": "kt kts", "swift": "swift", "php": "php", "ruby": "rb",
}
STEP_FREE = {f".{suffix}": grammar for grammar, suffixes in _GRAMMARS.items() for suffix in suffixes.split()}
NO_LITERALS = {".json", ".jsonc", ".css", ".scss", ".less"}         # no string on several lines but after a final "\"
SHIFT_ONLY = {".py": "python", ".pyi": "python"}
STEPS = ("\t", "    ", "  ", "   ", "        ")
EDGE = " \t"

Convert = Callable[[str], str | None]


@dataclass(frozen=True)
class Match:
    start: int                    # 0-based first line of the block in the file
    size: int
    convert: Convert              # a line of the edit's text -> the same line in the file's indentation (None: unknown)
    how: str                      # "4 spaces -> 2 spaces"


# --------------------------------------------------------------------------- #
# The rule between the two indentations
# --------------------------------------------------------------------------- #

def _shift_rule(pairs: list[tuple[str, str]]) -> tuple[Convert, str] | None:
    """Every line with the same spaces more, or less, than the file's; pairs: (given, the file's) indentations."""
    given, real = pairs[0]
    longer, shorter = (given, real) if len(given) > len(real) else (real, given)
    prefix = longer[:len(longer) - len(shorter)]
    if not longer.endswith(shorter):
        return None
    if longer is given and prefix:
        if any(wanted != prefix + have for wanted, have in pairs):
            return None
        return (lambda line: line[len(prefix):] if line.startswith(prefix) else None), f"{_words(prefix)} too many"
    if any(have != prefix + wanted for wanted, have in pairs):
        return None
    return (lambda line: prefix + line), f"{_words(prefix)} missing" if prefix else "trailing spaces only"


def _level(indent: str, step: str, line: str) -> tuple[int, int] | None:
    """(nesting level, the one extra space of a " * ..." comment line) of an indentation; None: not in these steps."""
    level = 0
    while indent.startswith(step):
        level, indent = level + 1, indent[len(step):]
    if not indent:
        return level, 0
    return (level, 1) if indent == " " and line.lstrip(EDGE).startswith("*") else None


def _step_rule(pairs: list[tuple[str, str]], old: list[str], new: list[str], unit: int) -> tuple[Convert, str] | None:
    """
    Another indentation step with the same nesting. Every (given step, file step) that explains all the lines is
    tried: they must agree on the lines of `new`, the ones with the nesting unchanged first.
    """
    found: dict[bool, dict[tuple[str | None, ...], tuple[Convert, str]]] = {True: {}, False: {}}
    for given in STEPS:
        for real in STEPS:
            if given == real or (unit and real != " " * unit and any(have for _, have in pairs)):
                continue
            offsets = set()
            for (wanted, have), line in zip(pairs, old):
                a, b = _level(wanted, given, line), _level(have, real, line)
                if a is None or b is None or a[1] != b[1]:
                    break
                offsets.add(b[0] - a[0])
            else:
                if len(offsets) == 1:
                    convert = _step_converter(given, real, offset := offsets.pop())
                    lines = tuple(convert(line) for line in new if line.strip())
                    if None not in lines:
                        found[offset == 0].setdefault(lines, (convert, f"{_words(given)} -> {_words(real)} a step"))
    rules = found[True] or found[False]
    return next(iter(rules.values())) if len(rules) == 1 else None


def _step_converter(given: str, real: str, offset: int) -> Convert:
    def convert(line: str) -> str | None:
        place = _level(_indent(line), given, line)
        if place is None or place[0] + offset < 0:
            return None
        return real * (place[0] + offset) + " " * place[1] + line.lstrip(EDGE)
    return convert


def _words(indent: str) -> str:
    if "\t" in indent:
        return "1 tab" if indent == "\t" else f"{len(indent)} tabs" if not indent.strip("\t") else "tabs and spaces"
    return "1 space" if len(indent) == 1 else f"{len(indent)} spaces"


# --------------------------------------------------------------------------- #
# The block of the file
# --------------------------------------------------------------------------- #

def find(lines: list[str], old: list[str], new: Iterable[str], name: str) -> Match | None:
    """The one block of `lines` equal to `old` but for the edges of its lines, with the rule that places `new`."""
    suffix = PurePath(name or "").suffix.lower()
    free = suffix in STEP_FREE or suffix in NO_LITERALS
    if not (free or suffix in SHIFT_ONLY):
        return None
    bare = [line.strip(EDGE) for line in old]
    if not any(bare) or any("\r" in line for line in lines[:1]):
        return None
    stripped = [line.strip(EDGE) for line in lines]
    starts = [i for i in range(len(lines) - len(old) + 1) if stripped[i] == bare[0] and stripped[i:i + len(old)] == bare]
    if len(starts) != 1:
        return None
    start = starts[0]
    texts = [line for line in old if line.strip()]
    pairs = [(_indent(line), _indent(have)) for line, have in zip(old, lines[start:start + len(old)]) if line.strip()]
    rule = _shift_rule(pairs)
    if rule is None and free:
        rule = _step_rule(pairs, texts, list(new), indent_unit(lines))
    if rule is None:
        return None
    return Match(start, len(old), lambda line: rule[0](line) if line.strip() else line, rule[1])


# --------------------------------------------------------------------------- #
# Strings on several lines
# --------------------------------------------------------------------------- #

def _literal_lines(text: str, grammar: str, whole: bool) -> list[tuple[int, int]] | None:
    """0-based (first, last) lines of every string on several lines; None: not known (no grammar, or, when `whole`
    is asked, a text that does not parse)."""
    from engine.coding.analysis import tree_sitter_grammars

    source = text.encode("utf-8", "replace")
    try:
        tree = tree_sitter_grammars.parse(grammar, source)
    except Exception as exc:
        logger.debug("%s text not parsed: %s", grammar, exc)
        return None
    if tree is None or (whole and tree.root_node.has_error):
        return None
    breaks = [i for i, byte in enumerate(source) if byte == 10]
    found, stack = [], [tree.root_node]
    while stack:
        node = stack.pop()
        # offsets, not start_point: it crashed the binding on large trees (edit_guard.py)
        first, last = bisect_right(breaks, node.start_byte - 1), bisect_right(breaks, max(node.start_byte, node.end_byte) - 1)
        if first == last:
            continue                                      # nothing inside it can be on several lines
        if any(word in node.type for word in ("string", "heredoc", "template_literal")) or node.type == "text":
            found.append((first, last))
        else:
            stack.extend(node.children)
    return found


def keeps_literals(before: str, start: int, size: int, after: str, new_size: int, name: str) -> bool:
    """No string on several lines touches the replaced lines, nor the new ones."""
    suffix = PurePath(name).suffix.lower()
    if suffix in NO_LITERALS:
        block = before.split("\n")[max(0, start - 1):start + size] + after.split("\n")[start:start + new_size]
        return not any(line.rstrip().endswith("\\") for line in block)
    grammar = STEP_FREE.get(suffix) or SHIFT_ONLY.get(suffix, "")
    for text, count, whole in ((before, size, True), (after, new_size, False)):     # the guard judges the new syntax
        literals = _literal_lines(text, grammar, whole)
        if literals is None or any(first < start + count and last >= start for first, last in literals):
            return False
    return True


# --------------------------------------------------------------------------- #
# edit_file / multi_edit
# --------------------------------------------------------------------------- #

def _lines_of(text: str, drop_last: bool) -> list[str]:
    lines = text.split("\n")
    return lines[:-1] if drop_last and lines[-1] == "" else lines


def replacement(content: str, old_text: str, new_text: str, name: str) -> tuple[str, str] | None:
    """(content with old_text -> new_text in the file's indentation, the note for the model), or None: a miss."""
    old, new = _lines_of(old_text, True), _lines_of(new_text, old_text.endswith("\n"))
    lines = content.split("\n")
    match = find(lines, old, new, name) if old else None
    if match is None:
        return None
    converted = [match.convert(line) for line in new]
    if None in converted:
        return None
    after = "\n".join(lines[:match.start] + converted + lines[match.start + match.size:])
    if after == content or not keeps_literals(content, match.start, match.size, after, len(converted), name):
        return None
    return after, NOTE.format(first=match.start + 1, last=match.start + match.size, how=match.how)


# --------------------------------------------------------------------------- #
# apply_patch
# --------------------------------------------------------------------------- #

def hunk(lines: list[str], hunk_lines: list[tuple[str, str]], name: str) -> tuple[int, list[tuple[str, str]], str] | None:
    """(first line, the hunk's lines as in the file, how) of a hunk that misses only by its indentation, or None."""
    old = [text for op, text in hunk_lines if op in " -"]
    match = find(lines, old, [text for op, text in hunk_lines if op == "+"], name) if old else None
    if match is None:
        return None
    adapted, position = [], match.start
    for op, text in hunk_lines:
        if op in " -":
            adapted.append((op, lines[position]))
            position += 1
        elif (line := match.convert(text)) is None:
            return None
        else:
            adapted.append((op, line))
    new = [text for op, text in adapted if op in " +"]
    after = "\n".join(lines[:match.start] + new + lines[match.start + match.size:])
    if not keeps_literals("\n".join(lines), match.start, match.size, after, len(new), name):
        return None
    return match.start, adapted, f"indentation adapted: {match.how}"


__all__ = ["NOTE", "STEP_FREE", "find", "hunk", "keeps_literals", "replacement"]
