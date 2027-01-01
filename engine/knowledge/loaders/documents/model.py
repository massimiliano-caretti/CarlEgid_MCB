"""A loaded document (sections, metadata, quality) and helpers shared by the loaders."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path



logger = logging.getLogger("engine.knowledge.loaders.documents")

TEXT_EXTENSIONS = {
    ".txt", ".md", ".rst", ".tex", ".bib", ".py", ".r", ".jl", ".m", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".h",
    ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".sh", ".bash", ".sql", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".json", ".xml", ".css", ".scss", ".csv", ".tsv", ".log", ".org", ".jsonl", ".ndjson",
}
LINES_PER_TEXT_SECTION = 80
MAX_SPREADSHEET_ROWS = 2000
MAX_TABLE_ROWS = 400                 # rows of one table kept in the text (the rest is noted)
SPARSE_CHARS_PER_UNIT = 200          # fewer characters per page/section than this: a poor text layer
QUALITY_OK, QUALITY_SPARSE, QUALITY_EMPTY = "ok", "sparse", "empty"


@dataclass
class Section:
    text: str
    location: str


@dataclass
class LoadedDocument:
    """Sections plus what the contextual chunk headers need (title, date) and the PDF pages without a text layer."""
    sections: list[Section]
    title: str = ""
    date: str = ""                                         # YYYY-MM-DD
    pages_without_text: list[int] = field(default_factory=list)
    author: str = ""
    extractor: str = ""                                    # name of the Extractor that read the file
    quality: str = ""                                      # QUALITY_OK | QUALITY_SPARSE | QUALITY_EMPTY
    pages_unread: list[int] = field(default_factory=list)  # page images whose text nothing read (index_build._load)

    @property
    def chars(self) -> int:
        return sum(len(section.text) for section in self.sections)


def _title_from_name(path: Path) -> str:
    return re.sub(r"[_]+|(?<=\w)-(?=\w)", " ", path.stem).strip() or path.name


def _file_date(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return ""


def _iso_date(value) -> str:
    """YYYY-MM-DD of a datetime, of an ISO string or of a PDF date (D:20240131...); "" when it is not a date."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    match = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", str(value or ""))
    if match and 1900 < int(match.group(1)) < 2200 and 1 <= int(match.group(2)) <= 12 and 1 <= int(match.group(3)) <= 31:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    return ""


def _clean_cell(value) -> str:
    return " ".join(str(value if value is not None else "").split()).replace("|", "\\|")


def markdown_table(rows: list[list], note: str = "") -> str:
    """
    Rows as a Markdown table (first row = header, then the separator): what the chunker recognises to repeat
    the header in every chunk. Empty rows are dropped; more than MAX_TABLE_ROWS rows are cut with a note.
    """
    cleaned = [[_clean_cell(cell) for cell in row] for row in rows if any(str(cell if cell is not None else "").strip() for cell in row)]
    if not cleaned:
        return ""
    width = max(len(row) for row in cleaned)
    lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in cleaned[:MAX_TABLE_ROWS]]
    lines.insert(1, "|" + "---|" * width)
    if len(cleaned) > MAX_TABLE_ROWS:
        lines.append(f"(... {len(cleaned) - MAX_TABLE_ROWS} more rows{': ' + note if note else ''})")
    return "\n".join(lines)


def text_quality(document: LoadedDocument) -> str:
    """ok, sparse (a poor text layer: few characters per page or section, pages without text) or empty."""
    chars = document.chars
    if not chars:
        return QUALITY_EMPTY
    units = len(document.sections) + len(document.pages_without_text)
    if document.pages_without_text and chars / max(1, units) < SPARSE_CHARS_PER_UNIT:
        return QUALITY_SPARSE
    return QUALITY_OK
