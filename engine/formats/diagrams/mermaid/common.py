"""Mermaid headers, fenced blocks in Markdown, comments and quoting shared by the readers."""

from __future__ import annotations

import bisect
import re

from engine.formats.diagrams.model import (DiagramError, Graph, check_source)


HEADERS = {"flowchart": "flowchart", "graph": "flowchart", "sequencediagram": "sequence", "classdiagram": "class",
           "classdiagram-v2": "class", "erdiagram": "er", "statediagram": "state", "statediagram-v2": "state"}
FENCE_OPEN = re.compile(r"^(```+|~~~+)\s*mermaid\b", re.IGNORECASE)
MAX_LINE_CHARS = 8000          # a longer line is not Mermaid anyone writes; the line regexes would backtrack on it
STYLE_LINE = re.compile(r"^\s*(classDef|class|style|linkStyle|click|accTitle|accDescr)\b", re.IGNORECASE)


def fenced_blocks(markdown: str) -> list[str]:
    """
    The sources of the ```mermaid blocks of a Markdown text, in order: an opening ```mermaid (or ~~~mermaid) line,
    the lines up to the next line made of the same fence, an opening fence never closed is skipped. One pass over the
    lines (a regular expression searching the rest of the text for each unclosed fence would be quadratic).
    """
    lines = markdown.split("\n")
    closers: dict[str, list[int]] = {}
    for number, line in enumerate(lines):
        stripped = line.strip()
        if stripped and stripped[0] in "`~" and stripped == stripped[0] * len(stripped) and line[:1] == stripped[0]:
            closers.setdefault(stripped, []).append(number)
    blocks: list[str] = []
    number = 0
    while number < len(lines) - 1:
        opening = FENCE_OPEN.match(lines[number])
        if opening:
            fence = opening.group(1)
            candidates = closers.get(fence, [])
            found = bisect.bisect_right(candidates, number)
            if found < len(candidates):
                end = candidates[found]
                body = lines[number + 1:end]
                blocks.append("\n".join(body) + "\n" if body else "")
                number = end + 1
                continue
        number += 1
    return blocks


def looks_like_mermaid(text: str) -> bool:
    try:
        return _header(_lines(text))[0] is not None
    except DiagramError:
        return False


def _lines(text: str) -> list[str]:
    check_source(text, "Mermaid source")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.split("\n")


def _strip_comment(line: str) -> str:
    if line.lstrip().startswith("%%"):
        return ""
    return line


def _header(lines: list[str]) -> tuple[str | None, int, str, str]:
    """(kind, index of the first body line, header rest, front-matter title)."""
    title = ""
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index < len(lines) and lines[index].strip() == "---":
        end = next((i for i in range(index + 1, len(lines)) if lines[i].strip() == "---"), None)
        if end is not None:
            for line in lines[index + 1:end]:
                match = re.match(r"\s*title:\s*(.*)$", line)
                if match:
                    title = match.group(1).strip().strip("\"'")
            index = end + 1
    while index < len(lines):
        line = lines[index].strip()
        if not line or line.startswith("%%"):
            index += 1
            continue
        word, _, rest = line.partition(" ")
        kind = HEADERS.get(word.lower().rstrip(";"))
        return kind, index + 1, rest.strip(), title
    return None, index, "", title


def _keep_style(graph: Graph, line: str) -> bool:
    """A flowchart styling line (classDef, class a,b name, style, linkStyle, click): kept, not drawn."""
    if STYLE_LINE.match(line):
        graph.attrs.setdefault("mermaid_extra", []).append(line.strip())
        return True
    return False


def unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    if len(text) >= 2 and text[0] == text[-1] == "`":
        text = text[1:-1]                                  # markdown string
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    return text.replace("#quot;", '"').replace("#124;", "|").replace("#59;", ";").replace("#35;", "#")
