"""
Domain probes of a deliverable (EV-1, EV26-14): what a result actually holds, read with the readers CarlEgid already
has, never a model call. The receipts (engine/tools/framework/receipts.py, receipt_probes.py) check that an effect
exists and has the right format; these read its content, so a readable but wrong file fails the property it was
asked for (engine/agents/review/deliverable_check.py decides the statuses):

  tables      engine/formats/tabular.py (csv module, openpyxl with the saved values): the total row, the data rows,
              the columns, the labels; the expected total of an INPUT table (quantity x price, or its one amount
              column), computed here and never taken from the result
  documents   the knowledge loaders (engine/knowledge/loaders/documents: python-docx, pypdf, the HTML text, ODF,
              RTF, PPTX) and plain text: the shown total, the heading lines, the Markdown tables, pages, slides
  media       receipt_probes.media_seconds (the file's own header) and ffprobe when installed: the length
  3D          engine/formats/mesh3d (STL, OBJ, PLY, OFF, 3MF, glTF / GLB): the bounding box in millimetres
  pictures    Pillow (or an SVG's width / height), ffprobe for a video: the size in pixels

A reader that is missing, or a file it cannot read, raises Unreadable with the reason: the property is then
"unverified", never passed. Every function reads; none writes.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.agents.intent.properties import (APPLICE, AUDIO, DOCUMENT, IMAGE, MODEL3D, PARTS, TABLE, VIDEO,
                                             parse_number)
from engine.core.i18n import msg

TABLE_SUFFIXES = frozenset({".csv", ".tsv", ".xlsx", ".xlsm"})
OTHER_TABLES = frozenset({".xls", ".ods", ".numbers"})
DOCUMENT_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".html", ".htm", ".docx", ".pdf", ".odt", ".rtf", ".pptx",
                               ".odp", ".tex", ".rst", ".doc"})
PLAIN_TEXT = frozenset({".md", ".markdown", ".txt", ".tex", ".rst"})
AUDIO_SUFFIXES = frozenset({".wav", ".flac", ".mp3", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".aif", ".aiff"})
VIDEO_SUFFIXES = frozenset({".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".tif", ".tiff"})
MODEL_SUFFIXES = frozenset({".stl", ".obj", ".ply", ".off", ".3mf", ".gltf", ".glb"})
UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8, "um": 0.001}
MAX_TEXT_CHARS = 2_000_000
HEADING_WORDS = 8
FFPROBE_TIMEOUT_S = 5.0

TOTAL_LABEL = re.compile(r"(?<![\w-])(?:grand[ -]?total|total[ei]?|totaux|totales|totaal|somma|summe|"
                         r"gesamt(?:summe|betrag)?|insgesamt)\b", re.IGNORECASE)
NUMBER_IN_TEXT = re.compile(r"(?<![\w.])[+-]?\d+(?:[ '’.,]\d+)*")
TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
SEPARATOR_LINE = re.compile(r"^\s*\|?\s*:?-{2,}")
HEADING_PREFIX = re.compile(r"^[\s#>*_|•\-–—]*(?:\d+(?:\.\d+)*[.)]?\s+)?")
HTML_HEADING = re.compile(r"<(h[1-6]|caption|legend|summary|th)\b[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
CHART_MARKS = ("<svg", "<canvas", "<img", "![")
CHART_ENTRIES = ("word/media/", "word/charts/", "xl/charts/", "xl/media/", "ppt/charts/", "ppt/media/", "Pictures/")
QUANTITY = {"qty", "quantity", "quantities", "quantità", "quantita", "qta", "qtà", "q.tà", "pezzi", "pz", "pcs",
            "units", "unità", "n", "num", "quantité", "cantidad", "menge", "anzahl", "quantidade", "stück"}
PRICE = {"price", "unit price", "unitprice", "prezzo", "prezzo unitario", "costo", "cost", "unit cost",
         "costo unitario", "prix", "prix unitaire", "precio", "precio unitario", "preis", "einzelpreis", "preço",
         "preço unitário", "valore unitario"}
AMOUNT = {"amount", "total", "totale", "importo", "subtotal", "line total", "total price", "montant", "betrag",
          "importe", "valor", "valore", "gesamt", "totaal"}

# --------------------------------------------------------------------------- #
# Deliverables and their kinds
# --------------------------------------------------------------------------- #


class Unreadable(Exception):
    """The probe could not read what it needs: `reason` (msg() text) says why; the property stays unverified."""

    def __init__(self, reason: Any):
        super().__init__(str(reason))
        self.reason = reason


@dataclass(frozen=True)
class Deliverable:
    """A result of the turn: a file (path) or an AppliCE's entry file (text, no path)."""
    name: str
    kind: str
    suffix: str
    path: Path | None = None
    text: str | None = None


def kind_of(suffix: str) -> str:
    """The kind of deliverable a file suffix is ("" for a file that is none of them: code, archives...)."""
    suffix = suffix.lower()
    if suffix in TABLE_SUFFIXES or suffix in OTHER_TABLES:
        return TABLE
    if suffix in DOCUMENT_SUFFIXES:
        return DOCUMENT
    if suffix in AUDIO_SUFFIXES:
        return AUDIO
    if suffix in VIDEO_SUFFIXES:
        return VIDEO
    if suffix in IMAGE_SUFFIXES:
        return IMAGE
    if suffix in MODEL_SUFFIXES:
        return MODEL3D
    return ""


def deliverable(path: Path | str) -> Deliverable | None:
    path = Path(path)
    kind = kind_of(path.suffix)
    return Deliverable(path.name, kind, path.suffix.lower(), path=path) if kind else None


def applice(title: str, entry: str, text: str) -> Deliverable:
    return Deliverable(title or entry, APPLICE, Path(entry).suffix.lower() or ".html", text=text)


def _no_reader(item: Deliverable) -> Unreadable:
    return Unreadable(msg("no reader for {suffix} files on this computer", suffix=item.suffix or item.name))


def _unreadable(item: Deliverable) -> Unreadable:
    return Unreadable(msg("{file} could not be read", file=item.name))


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #

def table_of(item: Deliverable) -> tuple[list[str], list[list[Any]]]:
    """(columns, rows) of a table file."""
    from engine.formats.tabular import TabularError, read_table

    if item.path is None or item.suffix not in TABLE_SUFFIXES:
        raise _no_reader(item)
    try:
        table = read_table(item.path)
    except (TabularError, OSError, ValueError) as exc:
        raise _unreadable(item) from exc
    return list(table.columns), [list(row) for row in table.rows]


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[€$£%]|\b(?:eur|euro|usd)\b", "", str(value or ""), flags=re.IGNORECASE).strip()
    return parse_number(text) if text else None


def _is_total_row(row: list[Any]) -> bool:
    return any(isinstance(cell, str) and TOTAL_LABEL.match(cell.strip(" *_:")) for cell in row)


def _table_total(item: Deliverable) -> float | None:
    """The value of the table's total row (its last number); None when it has no total row."""
    columns, rows = table_of(item)
    for row in reversed([columns, *rows]):
        if _is_total_row(row):
            numbers = [_number(cell) for cell in row if not (isinstance(cell, str) and TOTAL_LABEL.match(cell.strip()))]
            numbers = [value for value in numbers if value is not None]
            if not numbers:
                raise Unreadable(msg("{file}: the total is a formula with no saved value", file=item.name))
            return numbers[-1]
    return None


def _header_name(name: Any) -> str:
    text = re.sub(r"\(.*?\)|\[.*?\]", "", str(name or "")).replace("_", " ").replace("-", " ").lower()
    return " ".join(re.sub(r"[^\w. ]", " ", text).split())


def expected_total(path: Path) -> tuple[float, str]:
    """
    The total an INPUT table gives, computed here: quantity x price per row when it has both columns, else its one
    amount column, else its only numeric column; the total rows it may already hold are skipped. Returns (value, how)
    with `how` the sum written out ("2 x 10 + 3 x 5"); Unreadable when the table does not say what to add up.
    """
    item = deliverable(path) or Deliverable(Path(path).name, TABLE, Path(path).suffix.lower(), path=Path(path))
    columns, rows = table_of(item)
    rows = [row for row in rows if not _is_total_row(row)]
    names = [_header_name(name) for name in columns]
    quantity = next((i for i, name in enumerate(names) if name in QUANTITY), None)
    price = next((i for i, name in enumerate(names) if name in PRICE), None)
    if quantity is not None and price is not None:
        terms = [(_number(row[quantity]), _number(row[price])) for row in rows]
        terms = [(q, p) for q, p in terms if q is not None and p is not None]
        if terms:
            shown = " + ".join(f"{_short(q)} x {_short(p)}" for q, p in terms[:6]) + (" + ..." if len(terms) > 6 else "")
            return round(sum(q * p for q, p in terms), 6), shown
    numeric = [i for i in range(len(columns))
               if rows and all(_number(row[i]) is not None for row in rows if str(row[i]).strip())
               and any(str(row[i]).strip() for row in rows)]
    amount = next((i for i in numeric if names[i] in AMOUNT), None)
    column = amount if amount is not None else (numeric[0] if len(numeric) == 1 else None)
    if column is None:
        raise Unreadable(msg("{file}: the input table does not say which column to add up", file=item.name))
    values = [_number(row[column]) for row in rows if str(row[column]).strip()]
    values = [value for value in values if value is not None]
    shown = " + ".join(_short(value) for value in values[:8]) + (" + ..." if len(values) > 8 else "")
    return round(sum(values), 6), shown


def _short(value: float) -> str:
    return f"{value:.6g}" if value != int(value) else str(int(value))


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #

def text_of(item: Deliverable) -> str:
    """The text of a document (an AppliCE's own text; Markdown and plain text as written, the rest through the
    knowledge loaders); tables as their rows, one per line."""
    if item.text is not None:
        if item.suffix in (".html", ".htm", ".jsx", ".svg"):
            from engine.knowledge.loaders.documents.text import html_text

            return html_text(item.text[:MAX_TEXT_CHARS])
        return item.text[:MAX_TEXT_CHARS]
    if item.path is None:
        raise _no_reader(item)
    if item.kind == TABLE:
        columns, rows = table_of(item)
        return "\n".join(" | ".join(str(cell) for cell in row) for row in [columns, *rows])
    if item.suffix in PLAIN_TEXT:
        try:
            return item.path.read_text(encoding="utf-8", errors="replace")[:MAX_TEXT_CHARS]
        except OSError as exc:
            raise _unreadable(item) from exc
    from engine.knowledge.loaders.documents.registry import extractor_for, load_document_full

    if extractor_for(item.path) is None:
        raise _no_reader(item)
    try:
        document = load_document_full(item.path)
    except Exception as exc:                          # a damaged file, a loader's own error: never a pass
        raise _unreadable(item) from exc
    return "\n".join(section.text for section in document.sections)[:MAX_TEXT_CHARS]


def _line_total(line: str, match: re.Match) -> float | None:
    rest = line[match.end():]
    if "|" in line:                                  # a table row: its last number
        numbers = NUMBER_IN_TEXT.findall(rest)
        return parse_number(numbers[-1].strip()) if numbers else None
    labelled = re.search(r"[:=]", rest)
    numbers = NUMBER_IN_TEXT.findall(rest[labelled.end():] if labelled else rest)
    return parse_number(numbers[0].strip()) if numbers else None


def shown_total(item: Deliverable) -> float | None:
    """The total a result shows: its table's total row, or the last line of its text that names a total with a
    number (None: it shows none)."""
    if item.kind == TABLE:
        return _table_total(item)
    found = None
    for line in text_of(item).splitlines():
        match = TOTAL_LABEL.search(line)
        if match is not None:
            value = _line_total(line, match)
            found = value if value is not None else found
    return found


def heading_lines(item: Deliverable) -> list[str]:
    """The lines that look like headings or labels (lower case, without their marks): Markdown headings, short
    lines, "Label: text" starts, an HTML page's headings; a table's cells."""
    if item.kind == TABLE:
        columns, rows = table_of(item)
        return [str(cell).strip().lower() for row in [columns, *rows] for cell in row if str(cell).strip()]
    lines = []
    for raw in text_of(item).splitlines():
        clean = HEADING_PREFIX.sub("", raw).strip(" *_").lower()
        if clean and (raw.lstrip().startswith("#") or len(clean.split()) <= HEADING_WORDS or re.match(r"[^:]{1,40}:", clean)):
            lines.append(clean)
    if item.text is not None:
        lines += [" ".join(re.sub(r"<[^>]+>", " ", body).split()).lower() for _, body in HTML_HEADING.findall(item.text)]
    return lines


def _starts_with(line: str, word: str) -> bool:
    return bool(re.match(rf"{re.escape(word)}(?![\w])", line))


def has_part(item: Deliverable, key: str, others: list[Deliverable]) -> str:
    """Where a named part is ("" when it is not): a heading or label of the result that starts with one of its words
    (any language), a separate result named after it ("nota.md"), a table or a chart by what they are."""
    words = PARTS.get(key, (key.lower(),))
    named = next((other.name for other in others if other is not item
                  and any(word in other.name.lower() for word in words)), "")
    if named:
        return named
    if key == "table":
        return item.name if item.kind == TABLE or _has_table(item) else ""
    if key == "chart":
        picture = next((other.name for other in others if other.kind == IMAGE), "")
        return picture or (item.name if _has_chart(item) else "")
    return next((line[:60] for line in heading_lines(item) if any(_starts_with(line, word) for word in words)), "")


def _has_table(item: Deliverable) -> bool:
    text = text_of(item)
    return sum(1 for line in text.splitlines() if TABLE_LINE.match(line)) >= 2 or "<table" in (item.text or "").lower()


def _has_chart(item: Deliverable) -> bool:
    source = item.text if item.text is not None else ""
    if item.path is not None and item.suffix in PLAIN_TEXT | {".html", ".htm"}:
        source = text_of(item) if item.suffix in PLAIN_TEXT else item.path.read_text(encoding="utf-8", errors="replace")
    if any(mark in source.lower() for mark in CHART_MARKS):
        return True
    if item.path is not None and zipfile.is_zipfile(item.path):
        with zipfile.ZipFile(item.path) as archive:
            return any(name.startswith(CHART_ENTRIES) for name in archive.namelist())
    return False


# --------------------------------------------------------------------------- #
# Counts
# --------------------------------------------------------------------------- #

def _not_countable(item: Deliverable) -> Unreadable:
    return Unreadable(msg("{file}: this count cannot be read from this kind of file", file=item.name))


def _markdown_rows(text: str) -> tuple[int, int]:
    """(data rows, columns) of the Markdown tables of a text (header and separator lines and total rows left out)."""
    rows, columns, previous = 0, 0, False
    for line in text.splitlines():
        if not TABLE_LINE.match(line):
            previous = False
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not previous:
            columns, previous = max(columns, len(cells)), True     # the header of a table
            continue
        if SEPARATOR_LINE.match(line) or _is_total_row(cells):
            continue
        rows += 1
    return rows, columns


def count_of(item: Deliverable, unit: str) -> int:
    """rows / columns of a table (or of a document's Markdown tables), pages of a PDF, slides of a deck, sections
    (headings) of a document."""
    if unit in ("rows", "columns"):
        if item.kind == TABLE:
            columns, rows = table_of(item)
            return len([row for row in rows if not _is_total_row(row)]) if unit == "rows" else len(columns)
        if item.kind in (DOCUMENT, APPLICE):
            rows, columns = _markdown_rows(text_of(item))
            if rows or columns:
                return rows if unit == "rows" else columns
        raise _not_countable(item)
    if unit == "pages" and item.suffix == ".pdf" and item.path is not None:
        try:
            from pypdf import PdfReader
        except ImportError:
            raise _no_reader(item) from None
        try:
            return len(PdfReader(str(item.path)).pages)
        except Exception as exc:
            raise _unreadable(item) from exc
    if unit == "slides" and item.suffix == ".pptx" and item.path is not None:
        try:
            with zipfile.ZipFile(item.path) as archive:
                return sum(1 for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name))
        except (zipfile.BadZipFile, OSError) as exc:
            raise _unreadable(item) from exc
    if unit == "sections" and item.kind in (DOCUMENT, APPLICE):
        text = item.text if item.text is not None and item.suffix in (".md", ".markdown") else None
        text = text if text is not None else (text_of(item) if item.suffix in PLAIN_TEXT else None)
        if text is not None:
            levels = [len(match) for match in re.findall(r"^(#{1,6})\s", text, re.MULTILINE)]
            if levels:
                top = min(levels)
                return sum(1 for level in levels if level == top) if levels.count(top) > 1 else \
                    sum(1 for level in levels if level == top + 1)
        if item.text is not None:
            return len(re.findall(r"<h2\b", item.text, re.IGNORECASE)) or len(re.findall(r"<h1\b", item.text, re.I))
    raise _not_countable(item)


# --------------------------------------------------------------------------- #
# Media, 3D models, pictures
# --------------------------------------------------------------------------- #

def _ffprobe(path: Path, entries: str) -> list[str]:
    import shutil
    import subprocess

    program = shutil.which("ffprobe")
    if program is None:
        return []
    done = subprocess.run([program, "-v", "error", "-show_entries", entries, "-of", "csv=p=0", str(path)],
                          capture_output=True, text=True, timeout=FFPROBE_TIMEOUT_S)
    return [line.strip() for line in done.stdout.splitlines() if line.strip()] if done.returncode == 0 else []


def seconds_of(item: Deliverable) -> float:
    """The length of a sound or a video, from its own header, else ffprobe."""
    from engine.tools.framework.receipt_probes import media_seconds

    if item.path is None:
        raise _no_reader(item)
    try:
        value = media_seconds(item.path, FFPROBE_TIMEOUT_S)
        if value is None:
            found = _ffprobe(item.path, "format=duration")
            value = parse_number(found[-1]) if found else None
    except (OSError, ValueError) as exc:
        raise _unreadable(item) from exc
    if value is None:
        raise _no_reader(item)
    return float(value)


def size_mm(item: Deliverable) -> tuple[float, ...]:
    """The bounding box of a 3D model in millimetres, largest side first."""
    from engine.formats.mesh3d import read_model
    from engine.formats.mesh3d.mesh import model_bounds

    if item.path is None:
        raise _no_reader(item)
    try:
        model = read_model(item.path)
        bounds = model_bounds(model)
    except Exception as exc:                          # MeshError, a damaged file
        raise _unreadable(item) from exc
    if bounds is None:
        raise _unreadable(item)
    factor = UNIT_MM.get(str(model.units or "").lower())
    if factor is None:
        raise Unreadable(msg("{file} states no length unit", file=item.name))
    low, high = bounds
    return tuple(sorted((float(side) * factor for side in (high - low)), reverse=True))


def pixels_of(item: Deliverable) -> tuple[float, ...]:
    """Width and height in pixels of a picture or a video, largest first."""
    if item.path is None:
        raise _no_reader(item)
    if item.kind == VIDEO:
        found = _ffprobe(item.path, "stream=width,height")
        sizes = [parse_number(value) for value in (found[0].split(",") if found else [])]
        if len(sizes) != 2 or None in sizes:
            raise _no_reader(item)
        return tuple(sorted((float(value) for value in sizes if value is not None), reverse=True))
    if item.suffix == ".svg":
        head = item.path.read_text(encoding="utf-8", errors="replace")[:4000]
        sizes = [parse_number(value) for value in re.findall(r'\b(?:width|height)="([\d.]+)(?:px)?"', head)[:2]]
        if len(sizes) != 2 or None in sizes:
            raise _unreadable(item)
        return tuple(sorted((float(value) for value in sizes if value is not None), reverse=True))
    try:
        from PIL import Image
    except ImportError:
        raise _no_reader(item) from None
    try:
        with Image.open(item.path) as picture:
            return tuple(sorted((float(side) for side in picture.size), reverse=True))
    except Exception as exc:                          # not a picture Pillow reads
        raise _unreadable(item) from exc


__all__ = ["Deliverable", "Unreadable", "applice", "count_of", "deliverable", "expected_total", "has_part",
           "heading_lines", "kind_of", "pixels_of", "seconds_of", "shown_total", "size_mm", "table_of", "text_of"]
