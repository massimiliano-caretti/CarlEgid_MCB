"""
The data of the spreadsheet kind: sheet.json checked and cleaned, cell addresses, CSV in and out.

  sheet.json   {"sheets": [{"name": "Sheet1", "cells": {"A1": {"v": 12} | {"f": "=SUM(A1:A3)", "v": cached},
                 "fmt": number | percent | currency | date | time | datetime | text, "dec": 0-10, "cur": an ISO
                 currency of a currency cell ("USD"; none: euro), "b": true,
                 "align": left | center | right, and the style of sheet_extras.CELL_STYLE: "c" / "bg" colours,
                 "wrap", "bd" (borders "trbl"), "i", "u", "note"}}, "colWidths": {"A": 120}, the rest of the sheet
                 in sheet_extras.py (freeze, merges, hidden rows / columns, conditional formats, validation,
                 charts, filter)}], "active": 0, "names": {"Sales": "Sheet1!$B$2:$B$9"}}
               names: the defined names (Excel's workbook names) a formula may use for a cell or a range
               v is a number, text or true / false; f a formula ("=..."), computed in the page (assets/formula.js),
               whose last computed value the page keeps in v (exports and the static view show it); a formula
               whose array spilled keeps its size in "sp" ([rows, cols]) and its values in "sa" (rows)
  load(source)            the cleaned workbook (sheets, cells and widths within the limits; anything else dropped)
  problems(value)         what is wrong with a sheet.json value ([] when it can be rendered)
  from_rows(rows, name)   a workbook from rows of text (CSV import): numbers typed, "=..." kept as formulas
  csv_text(book, index)   one sheet as CSV (formulas as their cached value)
"""

from __future__ import annotations

import csv
import io
import json
import math
import re

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.sheet_extras import clean_extras, clean_style

ENTRY = "sheet.json"
MAX_SHEETS = 50
MAX_ROWS = 100_000
MAX_COLS = 702                       # A..ZZ
MAX_CELLS = 250_000
MAX_TEXT = 32_767                    # Excel's limit of a cell
MAX_FORMULA = 8_192
MAX_NAME = 31
FORMATS = ("general", "number", "percent", "currency", "date", "time", "datetime", "text")
MAX_SPILL = 10_000
ALIGNS = ("left", "center", "right")
DEFAULT_SHEET = "Sheet1"
_CELL = re.compile(r"^([A-Z]{1,2})([1-9][0-9]{0,6})$")
_BAD_NAME = re.compile(r"[\\/?*\[\]:]")
MAX_NAMES = 500
# a defined name: a letter or _ first, then letters, digits, _ and .; never something read as a cell (A1, R1C1)
_DEFINED = re.compile(r"^[A-Za-z_\u00C0-\u024F][A-Za-z0-9_.\u00C0-\u024F]{0,254}$")
_LOOKS_LIKE_CELL = re.compile(r"^(?:[A-Za-z]{1,3}[0-9]{1,7}|[RrCc][0-9]*|[Rr][0-9]*[Cc][0-9]*|TRUE|FALSE)$", re.I)
_NAME_REF = re.compile(r"^(?:'(?:[^']|'')+'|[A-Za-z_\u00C0-\u024F][\w.\u00C0-\u024F]*)!\$?[A-Z]{1,3}\$?[0-9]{1,7}"
                       r"(?::\$?[A-Z]{1,3}\$?[0-9]{1,7})?$")


def col_index(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - 64)
    return index - 1


def col_name(index: int) -> str:
    name, index = "", index + 1
    while index > 0:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def split_cell(name: str) -> tuple[int, int] | None:
    """(row, col), both from 0, of an address like "B12"; None when it is not one within the limits."""
    found = _CELL.match(name)
    if not found:
        return None
    row, col = int(found.group(2)) - 1, col_index(found.group(1))
    return (row, col) if row < MAX_ROWS and col < MAX_COLS else None


def cell_name(row: int, col: int) -> str:
    return f"{col_name(col)}{row + 1}"


def _value(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    return str(value)[:MAX_TEXT]


def clean_cell(cell) -> dict | None:
    if not isinstance(cell, dict):
        cell = {"v": cell}
    clean: dict = {}
    formula = cell.get("f")
    if isinstance(formula, str) and formula.strip():
        text = formula.strip()
        clean["f"] = (text if text.startswith("=") else "=" + text)[:MAX_FORMULA]
    value = _value(cell.get("v"))
    if value is not None and value != "":
        clean["v"] = value
    if cell.get("fmt") in FORMATS and cell["fmt"] != "general":
        clean["fmt"] = cell["fmt"]
    if isinstance(cell.get("dec"), int) and not isinstance(cell.get("dec"), bool) and 0 <= cell["dec"] <= 10:
        clean["dec"] = cell["dec"]
    if clean.get("fmt") == "currency" and isinstance(cell.get("cur"), str) and re.fullmatch(r"[A-Z]{3}", cell["cur"]):
        clean["cur"] = cell["cur"]
    if cell.get("b") is True:
        clean["b"] = True
    if cell.get("align") in ALIGNS:
        clean["align"] = cell["align"]
    clean.update(clean_style(cell))
    if "f" in clean:
        size, values = cell.get("sp"), cell.get("sa")
        if (isinstance(size, list) and len(size) == 2 and all(isinstance(n, int) and not isinstance(n, bool) and n > 0
                                                              for n in size) and size[0] * size[1] <= MAX_SPILL):
            clean["sp"] = size
            if isinstance(values, list) and len(values) == size[0] and all(
                    isinstance(row, list) and len(row) == size[1] for row in values):
                clean["sa"] = [[_value(item) for item in row] for row in values]
    return clean or None


def sheet_name(value, index: int, taken: set[str]) -> str:
    name = _BAD_NAME.sub("", str(value or "").strip())[:MAX_NAME] or f"Sheet{index + 1}"
    base, number = name, 2
    while name.lower() in taken:
        name = f"{base[:MAX_NAME - 4]} ({number})"
        number += 1
    taken.add(name.lower())
    return name


def defined_name(name) -> bool:
    """True for a name a sheet may define (Excel's rules: not a cell address, no spaces)."""
    text = str(name or "")
    return bool(_DEFINED.match(text)) and not _LOOKS_LIKE_CELL.match(text)


def clean_names(value) -> dict:
    """The defined names {Name: "Sheet!$A$1:$B$5"} that are well formed (a sheet-qualified cell or range)."""
    names: dict = {}
    taken: set[str] = set()
    for name, ref in (value.items() if isinstance(value, dict) else ()):
        text = str(ref or "").strip().lstrip("=")
        if len(names) < MAX_NAMES and defined_name(name) and name.lower() not in taken and _NAME_REF.match(text):
            names[str(name)] = text
            taken.add(name.lower())
    return names


def load_value(value) -> dict:
    """The cleaned workbook of a parsed sheet.json value (a bare list is the list of sheets)."""
    sheets_in = value.get("sheets") if isinstance(value, dict) else value
    sheets, taken, total = [], set(), 0
    for index, sheet in enumerate(sheets_in if isinstance(sheets_in, list) else []):
        if not isinstance(sheet, dict) or len(sheets) >= MAX_SHEETS:
            continue
        cells = {}
        for name, cell in (sheet.get("cells") or {}).items() if isinstance(sheet.get("cells"), dict) else ():
            address = str(name).upper()
            if total >= MAX_CELLS or split_cell(address) is None:
                continue
            clean = clean_cell(cell)
            if clean:
                cells[address] = clean
                total += 1
        widths = {}
        for letters, width in (sheet.get("colWidths") or {}).items() if isinstance(sheet.get("colWidths"), dict) else ():
            if re.match(r"^[A-Z]{1,2}$", str(letters)) and isinstance(width, (int, float)) and 24 <= width <= 1200:
                widths[str(letters)] = int(width)
        entry = {"name": sheet_name(sheet.get("name"), index, taken), "cells": cells}
        if widths:
            entry["colWidths"] = widths
        entry.update(clean_extras(sheet))
        sheets.append(entry)
    if not sheets:
        sheets = [{"name": DEFAULT_SHEET, "cells": {}}]
    active = value.get("active", 0) if isinstance(value, dict) else 0
    active = active if isinstance(active, int) and not isinstance(active, bool) and 0 <= active < len(sheets) else 0
    names = clean_names(value.get("names")) if isinstance(value, dict) else {}
    return {"sheets": sheets, "active": active, **({"names": names} if names else {})}


def load(text: str) -> dict:
    try:
        return load_value(json.loads(text or "{}"))
    except ValueError:
        return load_value({})


def problems(value) -> list[str]:
    sheets = value.get("sheets") if isinstance(value, dict) else value
    if not isinstance(sheets, list) or not sheets:
        return [f'{ENTRY}: "sheets" is a non-empty list of {{"name", "cells": {{"A1": {{"v": ...}}}}}}']
    found = []
    if len(sheets) > MAX_SHEETS:
        found.append(f"{len(sheets)} sheets: at most {MAX_SHEETS}")
    total = 0
    for index, sheet in enumerate(sheets):
        where = f"sheet {index + 1}"
        if not isinstance(sheet, dict):
            found.append(f"{where}: a sheet is an object")
            continue
        cells = sheet.get("cells", {})
        if not isinstance(cells, dict):
            found.append(f"{where}: cells is an object of addresses (A1, B2...)")
            continue
        total += len(cells)
        bad = [name for name in cells if split_cell(str(name).upper()) is None]
        if bad:
            found.append(f"{where}: not cell addresses (A1..ZZ{MAX_ROWS}): {', '.join(map(str, bad[:5]))}")
        formulas = [name for name, cell in cells.items() if isinstance(cell, dict) and "f" in cell
                    and not isinstance(cell["f"], str)]
        if formulas:
            found.append(f"{where}: a formula (f) is text starting with '=': {', '.join(formulas[:5])}")
    if total > MAX_CELLS:
        found.append(f"{total} cells: at most {MAX_CELLS}")
    return found[:20]


def _date(text: str) -> int | None:
    """The serial day (since 1899-12-30) of 2026-03-01 or 01/03/2026 (day first), None otherwise."""
    import datetime as dt

    iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    european = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", text)
    try:
        if iso:
            day = dt.date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        elif european:
            day = dt.date(int(european.group(3)), int(european.group(2)), int(european.group(1)))
        else:
            return None
    except ValueError:
        return None
    return (day - dt.date(1899, 12, 30)).days


def typed(text: str, decimal_comma: bool | None = None):
    """A cell typed in or read from CSV: a formula, a number (1.234,56 / 1,5 / € 12,50 / 12 % too), TRUE / FALSE,
    or the text."""
    value = str(text).strip()
    if not value:
        return None
    if value.startswith("=") and len(value) > 1:
        return {"f": value[:MAX_FORMULA]}
    upper = value.upper()
    if upper in ("TRUE", "FALSE", "VERO", "FALSO"):
        return {"v": upper in ("TRUE", "VERO")}
    date = _date(value)
    if date is not None:
        return {"v": date, "fmt": "date"}
    found = lenient.number(value, decimal_comma)
    if found is not None:
        number, kind = found
        cell = {"v": int(number) if number.is_integer() and abs(number) < 2 ** 53 and kind != "percent" else number}
        if kind:
            cell["fmt"] = kind
        return cell
    return {"v": value[:MAX_TEXT]}


def sheet_from_rows(rows, name: str, decimal_comma: bool | None = None, taken: set[str] | None = None) -> dict:
    """One sheet from rows of text; the first row is bold and frozen when it looks like a header."""
    cells, count = {}, 0
    for row_index, row in enumerate(rows):
        if row_index >= MAX_ROWS:
            break
        for col_index_, text in enumerate(row[:MAX_COLS]):
            cell = typed(str(text), decimal_comma)
            if cell and count < MAX_CELLS:
                cells[cell_name(row_index, col_index_)] = cell
                count += 1
    sheet = {"name": sheet_name(name, 0, taken if taken is not None else set()), "cells": cells}
    first = [cell for address, cell in cells.items() if split_cell(address)[0] == 0]
    if first and all(isinstance(cell.get("v"), str) for cell in first) and len(cells) > len(first):
        sheet["freeze"] = 1
        for address in list(cells):
            if split_cell(address)[0] == 0:
                cells[address]["b"] = True
    return sheet


def from_rows(rows, name: str = DEFAULT_SHEET) -> dict:
    """A one-sheet workbook from rows of text."""
    return {"sheets": [sheet_from_rows(rows, name)], "active": 0}


def sheet_from_text(text: str, name: str, taken: set[str] | None = None) -> dict:
    """One sheet from CSV / TSV (separator sniffed; a ; file writes decimals with a comma) or a Markdown table."""
    found, separator = lenient.rows(text)
    return sheet_from_rows(found, name, lenient.decimal_comma(text, separator), taken)


def from_csv(text: str, name: str = DEFAULT_SHEET) -> dict:
    return {"sheets": [sheet_from_text(text, name)], "active": 0}


def grid(sheet: dict) -> list[list]:
    """The sheet as rows of cells (None where empty), as large as its last used row and column."""
    places = [(split_cell(address), cell) for address, cell in sheet.get("cells", {}).items()]
    places = [(at, cell) for at, cell in places if at is not None]
    if not places:
        return []
    spilled = [((row + r, col + c), {"v": value})
               for (row, col), cell in places if isinstance(cell.get("sa"), list)
               for r, line in enumerate(cell["sa"]) for c, value in enumerate(line) if (r or c) and value is not None]
    taken = {at for at, _ in places}
    places += [(at, cell) for at, cell in spilled if at not in taken and at[0] < MAX_ROWS and at[1] < MAX_COLS]
    rows = max(at[0] for at, _ in places) + 1
    cols = max(at[1] for at, _ in places) + 1
    table: list[list] = [[None] * cols for _ in range(rows)]
    for (row, col), cell in places:
        table[row][col] = cell
    return table


def shown(cell: dict | None) -> str:
    """A cell's text in a CSV or the static view: its value (a formula's cached one), else the formula."""
    if not cell:
        return ""
    value = cell.get("v")
    if value is None:
        return cell.get("f", "")
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return f"{value:.12g}"
    return str(value)


def csv_text(book: dict, index: int = 0) -> str:
    sheets = book.get("sheets") or [{"cells": {}}]
    sheet = sheets[index if 0 <= index < len(sheets) else 0]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for row in grid(sheet):
        writer.writerow([shown(cell) for cell in row])
    return out.getvalue()
