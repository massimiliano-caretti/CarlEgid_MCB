"""JavaScript mutants: the code spans outside strings and comments, and the mutants."""

from __future__ import annotations

import re
from pathlib import Path


from engine.coding.verification.mutation.common import (
    JS_OPERATORS,
    JS_RETURN,
    Mutant,
    NO_MUTATE,
    REGEX_KEYWORDS,
    REGEX_PRECEDERS,
)
from engine.coding.verification.mutation.py_sites import _short


def js_code_spans(text: str) -> list[tuple[int, int]]:
    """Spans of real code: strings, template literals, comments and regex literals are excluded."""
    spans: list[tuple[int, int]] = []
    i, n, start = 0, len(text), 0
    last_significant = ""                    # last non-space code character (regex vs division)
    last_word = ""

    def close(end: int) -> None:
        if end > start:
            spans.append((start, end))

    while i < n:
        char = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if char == "/" and nxt == "/":
            close(i)
            end = text.find("\n", i)
            i = n if end < 0 else end
            start = i
            continue
        if char == "/" and nxt == "*":
            close(i)
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            start = i
            continue
        if char in "'\"":
            close(i)
            i += 1
            while i < n and text[i] != char and text[i] != "\n":
                i += 2 if text[i] == "\\" else 1
            i += 1
            start = i
            last_significant, last_word = "a", ""
            continue
        if char == "`":
            close(i)
            i += 1
            depth = 0
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if depth == 0 and text[i] == "`":
                    break
                if text[i:i + 2] == "${":
                    depth += 1
                    i += 2
                    continue
                if depth and text[i] == "}":
                    depth -= 1
                elif depth and text[i] == "{":
                    depth += 1
                i += 1
            i += 1
            start = i
            last_significant, last_word = "a", ""
            continue
        if char == "/" and (not last_significant or last_significant in REGEX_PRECEDERS or last_word in REGEX_KEYWORDS):
            close(i)
            i += 1
            in_class = False
            while i < n and text[i] != "\n":
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "[":
                    in_class = True
                elif text[i] == "]":
                    in_class = False
                elif text[i] == "/" and not in_class:
                    break
                i += 1
            i += 1
            while i < n and (text[i].isalpha()):
                i += 1
            start = i
            last_significant, last_word = "a", ""
            continue
        if not char.isspace():
            if char.isalnum() or char in "_$":
                j = i
                while j < n and (text[j].isalnum() or text[j] in "_$"):
                    j += 1
                last_word = text[i:j]
                last_significant = "a"
                i = j
                continue
            last_significant, last_word = char, ""
        i += 1
    close(n)
    return spans


def js_mutants(relative: str, text: str, lines: set[int] | list[int]) -> list[Mutant]:
    lines = set(lines)
    suffix = Path(relative).suffix.lower()
    spans = js_code_spans(text)
    line_starts = [0]
    for match in re.finditer(r"\n", text):
        line_starts.append(match.end())

    def line_of(position: int) -> int:
        low, high = 0, len(line_starts) - 1
        while low < high:
            mid = (low + high + 1) // 2
            if line_starts[mid] <= position:
                low = mid
            else:
                high = mid - 1
        return low + 1

    def in_code(a: int, b: int) -> bool:
        return any(s <= a and b <= e for s, e in spans)

    mutants: list[Mutant] = []
    source_lines = text.split("\n")  # "\n" only, as the line numbers count (review 2026-10-29)
    for operator, pattern, swap in JS_OPERATORS:
        if suffix in (".jsx", ".tsx") and pattern is JS_OPERATORS[1][1]:
            continue                                         # < and > of JSX tags
        for match in pattern.finditer(text):
            a, b = match.start(), match.end()
            line = line_of(a)
            if line not in lines or not in_code(a, b) or NO_MUTATE in source_lines[line - 1]:
                continue
            token = match.group(0)
            replacement = swap[token] if swap else str(int(token) + 1)
            mutated = text[:a] + replacement + text[b:]
            mutants.append(Mutant(relative, line, operator, f"`{token}` -> `{replacement}` in "
                                  f"`{_short(source_lines[line - 1].strip(), 50)}`", mutated))
    for line in sorted(lines):
        if line > len(source_lines):
            continue
        content = source_lines[line - 1]
        match = JS_RETURN.search(content)
        if not match or match.group(1).strip() in ("null", "undefined") or NO_MUTATE in content:
            continue
        a = line_starts[line - 1] + match.start(1)
        b = line_starts[line - 1] + match.end(1)
        if not in_code(line_starts[line - 1] + match.start(), line_starts[line - 1] + match.start() + 6):
            continue
        mutants.append(Mutant(relative, line, "return", f"`return {_short(match.group(1), 40)};` -> `return null;`",
                              text[:a] + "null" + text[b:]))
    mutants.sort(key=lambda m: (m.line, m.operator))
    return mutants
