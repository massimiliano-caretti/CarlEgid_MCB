"""Plain text, Markdown, CSV, HTML and Jupyter notebooks."""

from __future__ import annotations

import csv
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from engine.formats.common.safety import (DamagedDocument)

from engine.knowledge.loaders.documents.model import LINES_PER_TEXT_SECTION, Section, markdown_table


# ---------------------------------------------------------------------------
# Plain text, Markdown, CSV, HTML, notebooks
# ---------------------------------------------------------------------------

def load_text(path: Path) -> list[Section]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    sections = []
    for start in range(0, len(lines), LINES_PER_TEXT_SECTION):
        chunk = "\n".join(lines[start:start + LINES_PER_TEXT_SECTION])
        if chunk.strip():
            sections.append(Section(chunk, f"lines {start + 1}-{min(start + LINES_PER_TEXT_SECTION, len(lines))}"))
    return sections


MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def markdown_sections(lines: list[str], location_prefix: str = "lines") -> list[Section]:
    """Sections at the headings, each with its heading path ("lines 12-40 · Setup > Install") for citations."""
    sections: list[Section] = []
    trail: list[tuple[int, str]] = []
    start, fence = 0, False

    def close(end: int) -> None:
        body = "\n".join(lines[start:end])
        if not body.strip():
            return
        heading = " > ".join(title for _, title in trail)
        for offset in range(0, end - start, LINES_PER_TEXT_SECTION):
            first, last = start + offset, min(start + offset + LINES_PER_TEXT_SECTION, end)
            piece = "\n".join(lines[first:last])
            if piece.strip():
                where = f"{location_prefix} {first + 1}-{last}"
                sections.append(Section(piece, f"{where} · {heading[:100]}" if heading else where))

    for number, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        match = None if fence else MARKDOWN_HEADING.match(line)
        if match:
            close(number)
            level = len(match.group(1))
            trail = [(lvl, title) for lvl, title in trail if lvl < level] + [(level, match.group(2).strip()[:60])]
            start = number
    close(len(lines))
    return sections


def load_markdown(path: Path) -> list[Section]:
    return markdown_sections(path.read_text(encoding="utf-8", errors="replace").splitlines())


def load_csv(path: Path) -> list[Section]:
    """Markdown table in blocks of rows, the header row repeated in every block (and in every chunk)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
    try:
        rows = [row for row in csv.reader(text.splitlines(), dialect) if any(cell.strip() for cell in row)]
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise DamagedDocument(f"{path.name}: unreadable table ({exc})") from None
    if not rows:
        return []
    header, body = rows[0], rows[1:]
    if not body:
        return [Section(markdown_table([header]), "rows 1-1")]
    sections = []
    for start in range(0, len(body), LINES_PER_TEXT_SECTION):
        block = body[start:start + LINES_PER_TEXT_SECTION]
        sections.append(Section(markdown_table([header, *block]), f"rows {start + 2}-{start + 1 + len(block)}"))
    return sections


FOOTNOTE_TYPES = {"footnote", "endnote", "rearnote", "note"}


class _HtmlText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self._skip += 1
        elif any(name == "epub:type" and value and set(value.split()) & FOOTNOTE_TYPES for name, value in attrs):
            self.parts.append("\n[Note] ")              # EPUB 3 footnotes / endnotes: kept, marked as notes
        elif tag in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "aside",
                     "blockquote", "dt", "dd"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


HTML_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def html_text(markup: str) -> str:
    parser = _HtmlText()
    parser.feed(markup)
    return re.sub(r"\n\s*\n+", "\n\n", "".join(parser.parts)).strip()


def load_html(path: Path) -> list[Section]:
    text = html_text(path.read_text(encoding="utf-8", errors="replace"))
    return [Section(text, "page")] if text.strip() else []


def load_ipynb(path: Path) -> list[Section]:
    notebook = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    sections = []
    for index, cell in enumerate(notebook.get("cells", []), 1):
        source = "".join(cell.get("source", []))
        if source.strip():
            sections.append(Section(source, f"cell {index} ({cell.get('cell_type', '?')})"))
    return sections
