"""
Edit operations of a spreadsheet (sheet.json, kinds/sheet_model.py) addressed the way the turn note shows the sheet:
column letters over the columns, row numbers before the rows.

  view(book, limit)      the active sheet as "row 2: A2=Pane | B2=2" lines (a sheet over MAX_ADDRESSED_CELLS: a grid
                         "row | A | B | C"; formulas as =..., every sheet named), the first
                         and last rows of a long sheet
  apply(text, ops, cells)   {"sheet.json": the new book} or Problem
    cells          {"B3": "=SOMMA(B1:B2)", "C1": "Totale", "D2": 4.5, "E1": null}: set (null / "" clears); a value
                   is typed as in the grid (1,80 / 12 % / 2026-03-01 / =formula); applied AFTER the ops (a column
                   inserted by an op is then filled), addressed as the sheet is then
    set            at = "B3", text = the value (the same as one entry of cells)
    add_row        text = a CSV line (or several): rows after the last one
    insert_row     at = the row number the new row takes (formulas below follow), text = its CSV line (optional)
    delete_row     at = n, "4,6" or "4:6" (formulas that read a deleted cell become #REF!)
    insert_column  at = the letter the new column takes, text = its values top to bottom, one per line (optional)
    delete_column  at = a letter
    chart          type bar | line | pie | area | scatter, range "A1:B5" (first row: the names, first column: the
                   categories), series ["C"] = only these columns (optional), title, at = the top-left cell where it
                   floats (optional)
    format         at = a range, text = bold | currency | percent | number | date | text (dec = decimals)
  "sheet": "Name" on an op (or "Name!B3" in a cell) works on another sheet than the active one.
A formula given (or moved by a row / column op) loses its cached value: the page computes it again on open.
"""

from __future__ import annotations

import json
import re

from engine.assistant.artifacts.edits.common import Problem, label
from engine.assistant.artifacts.kinds import lenient, sheet_model as model
from engine.assistant.artifacts.kinds.sheet_extras import (CHART_SYNONYMS, CHART_TYPES, chart_series, parse_range,
                                                          range_text)

_REF = re.compile(r"(?<![A-Za-z0-9_.!$'\"])(\$?)([A-Z]{1,2})(\$?)([1-9][0-9]{0,6})(?![0-9(A-Za-z_])")
_STRING = re.compile(r'"(?:[^"]|"")*"')
FORMATS = {"currency": "currency", "euro": "currency", "valuta": "currency", "€": "currency", "percent": "percent",
           "percentuale": "percent", "%": "percent", "number": "number", "numero": "number", "date": "date",
           "data": "date", "text": "text", "testo": "text", "time": "time", "ora": "time"}
MAX_VIEW_ROWS = 80
MAX_ADDRESSED_CELLS = 400          # up to this many cells every one is shown with its address (A1=...)


# ----- the view --------------------------------------------------------------------------------------------------

def _shown(cell: dict | None) -> str:
    text = (cell or {}).get("f") or model.shown(cell)
    return " ".join(str(text).split()).replace("|", "/")


def view(book: dict, limit: int = 6000) -> str:
    sheets = book.get("sheets") or [{"name": model.DEFAULT_SHEET, "cells": {}}]
    active = book.get("active", 0) if 0 <= book.get("active", 0) < len(sheets) else 0
    sheet = sheets[active]
    table = model.grid(sheet)
    cols = max((len(row) for row in table), default=0)
    names = ", ".join(f'"{entry["name"]}"' + (" (shown)" if index == active else "") for index, entry in
                      enumerate(sheets))
    lines = [f"Sheets: {names}. Rows 1-{len(table)}, columns A-{model.col_name(max(cols - 1, 0))}."
             if table else f"Sheets: {names}. The sheet is empty."]
    # a small sheet names every cell (a 9B model counted the row-number column as A: "=C2*D2" for B2*C2, live
    # 2026-11-16); a big one is a grid under the column letters
    addressed = len(table) * cols <= MAX_ADDRESSED_CELLS
    if table and not addressed:
        lines.append("row | " + " | ".join(model.col_name(index) for index in range(cols)))
    rows = list(enumerate(table, 1))
    if len(rows) > MAX_VIEW_ROWS:
        rows = rows[:MAX_VIEW_ROWS - 5] + [(None, None)] + rows[-5:]
    used = sum(len(line) for line in lines)
    for at, row in rows:
        cells = (" | ".join(f"{model.cell_name(at - 1, index)}={_shown(cell)}" for index, cell in enumerate(row))
                 if at is not None and addressed else "")
        line = (f"... rows {MAX_VIEW_ROWS - 4}-{len(table) - 5} not shown (artifact_read) ..." if at is None else
                f"row {at}: {cells}" if addressed else f"{at} | " + " | ".join(_shown(cell) for cell in row))
        if used + len(line) > limit:
            lines.append("... the rest not shown (artifact_read) ...")
            break
        lines.append(line)
        used += len(line) + 1
    charts = sheet.get("charts") or []
    if charts:
        lines.append("Charts: " + "; ".join(f"{index}. {chart['type']} {chart['range']}"
                                            f"{' ' + repr(chart['title']) if chart.get('title') else ''}"
                                            for index, chart in enumerate(charts, 1)))
    return "\n".join(lines)


# ----- references that follow an inserted / deleted row or column ------------------------------------------------

def _shift_number(value: int, at: int, delta: int) -> int | None:
    """A 0-based row / column index after `delta` lines at `at` (None: deleted)."""
    if delta > 0:
        return value + delta if value >= at else value
    if at <= value < at - delta:
        return None
    return value + delta if value >= at - delta else value


def _shift_ref(match: re.Match, axis: str, at: int, delta: int) -> str:
    col, row = model.col_index(match.group(2)), int(match.group(4)) - 1
    value = row if axis == "row" else col
    moved = _shift_number(value, at, delta)
    if moved is None:
        return "#REF!"
    if axis == "row":
        row = moved
    else:
        col = moved
    return f"{match.group(1)}{model.col_name(col)}{match.group(3)}{row + 1}"


def _shift_range(text: str, axis: str, at: int, delta: int) -> str:
    """A1:B5 kept whole when a deleted line lies inside it (its far edge comes closer); $ signs kept."""
    first, _, last = text.partition(":")
    if not last:
        return _REF.sub(lambda m: _shift_ref(m, axis, at, delta), first)
    a, b = _REF.fullmatch(first), _REF.fullmatch(last)
    if a is None or b is None:
        return text
    pick = (lambda m: int(m.group(4)) - 1) if axis == "row" else (lambda m: model.col_index(m.group(2)))
    low, high = _shift_number(pick(a), at, delta), _shift_number(pick(b), at, delta)
    if delta < 0:
        if low is None and high is None:
            return "#REF!"
        low = at if low is None else low
        high = at - 1 if high is None else high
        if high < low:
            return "#REF!"

    def put(match: re.Match, value: int) -> str:
        if axis == "row":
            return f"{match.group(1)}{match.group(2)}{match.group(3)}{value + 1}"
        return f"{match.group(1)}{model.col_name(value)}{match.group(3)}{match.group(4)}"

    return f"{put(a, low)}:{put(b, high)}"


def shift_formula(formula: str, axis: str, at: int, delta: int) -> str:
    """The formula's own-sheet references after `delta` rows / columns inserted (> 0) or deleted (< 0) at `at`
    (0-based); text in quotes and other sheets' references untouched."""
    out, last = [], 0
    for quoted in _STRING.finditer(formula):
        out.append(_shift_part(formula[last:quoted.start()], axis, at, delta))
        out.append(quoted.group())
        last = quoted.end()
    out.append(_shift_part(formula[last:], axis, at, delta))
    return "".join(out)


_RANGE = re.compile(r"(?<![A-Za-z0-9_.!$'\"])(\$?[A-Z]{1,2}\$?[1-9][0-9]{0,6}):(\$?[A-Z]{1,2}\$?[1-9][0-9]{0,6})"
                    r"(?![0-9(A-Za-z_])")


def _shift_part(text: str, axis: str, at: int, delta: int) -> str:
    pieces, last = [], 0
    for found in _RANGE.finditer(text):
        pieces.append(_REF.sub(lambda m: _shift_ref(m, axis, at, delta), text[last:found.start()]))
        pieces.append(_shift_range(found.group(), axis, at, delta))
        last = found.end()
    pieces.append(_REF.sub(lambda m: _shift_ref(m, axis, at, delta), text[last:]))
    return "".join(pieces)


def _shift_sheet(sheet: dict, axis: str, at: int, delta: int) -> None:
    index = 0 if axis == "row" else 1
    cells = {}
    for address, cell in sheet.get("cells", {}).items():
        place = model.split_cell(address)
        if place is None:
            continue
        moved = _shift_number(place[index], at, delta)
        if moved is None:
            continue
        place = (moved, place[1]) if axis == "row" else (place[0], moved)
        if "f" in cell:
            formula = shift_formula(cell["f"], axis, at, delta)
            if formula != cell["f"]:
                cell = {key: value for key, value in cell.items() if key not in ("v", "sp", "sa")} | {"f": formula}
        cells[model.cell_name(*place)] = cell
    sheet["cells"] = cells
    for chart in sheet.get("charts") or []:
        chart["range"] = _shift_range(chart["range"], axis, at, delta)
        if chart.get("at"):
            chart["at"] = _shift_range(chart["at"], axis, at, delta).partition(":")[0]
    for key in ("cf", "validation"):
        for rule in sheet.get(key) or []:
            if isinstance(rule, dict) and rule.get("range"):
                rule["range"] = _shift_range(rule["range"], axis, at, delta)
    if sheet.get("merges"):
        sheet["merges"] = [_shift_range(item, axis, at, delta) for item in sheet["merges"]]


# ----- applying ----------------------------------------------------------------------------------------------------

def _sheet_of(book: dict, name, item_label: str) -> dict:
    sheets = book["sheets"]
    if name in (None, ""):
        return sheets[book.get("active", 0)]
    found = next((sheet for sheet in sheets if sheet["name"].lower() == str(name).strip().lower()), None)
    if found is None:
        raise Problem(f"{item_label}: there is no sheet {str(name)[:40]!r} (sheets: "
                      f"{', '.join(sheet['name'] for sheet in sheets)})")
    return found


def _set(sheet: dict, address: str, value, where: str) -> None:
    place = model.split_cell(address.replace("$", "").strip().upper())
    if place is None:
        raise Problem(f"{where}: {str(address)[:20]!r} is not a cell (write it like B3)")
    name = model.cell_name(*place)
    old = sheet["cells"].get(name) or {}
    style = {key: old[key] for key in old if key not in ("v", "f", "sp", "sa")}
    if value is None or (isinstance(value, str) and not value.strip()):
        if style:
            sheet["cells"][name] = style
        else:
            sheet["cells"].pop(name, None)
        return
    if isinstance(value, str) and re.fullmatch(r"=\s*-?\d+(?:[.,]\d+)?\s*", value):
        value = value.lstrip("= ")                    # "=1.80": a number written as a formula
    cell = model.typed(value if isinstance(value, str) else
                       ("TRUE" if value else "FALSE") if isinstance(value, bool) else str(value))
    if cell is None:
        sheet["cells"].pop(name, None)
        return
    if "fmt" in style and "fmt" in cell and cell["fmt"] != style["fmt"]:
        style.pop("fmt")
    sheet["cells"][name] = {**style, **cell}


def _rows(text) -> list[list[str]]:
    if text is None:
        return []
    if isinstance(text, list):
        return [[str(value) for value in row] if isinstance(row, list) else [str(row)] for row in text]
    found, _ = lenient.rows(str(text))
    return [row for row in found if any(str(value).strip() for value in row)]


def _last_row(sheet: dict) -> int:
    return max((place[0] for address in sheet["cells"] if (place := model.split_cell(address))), default=-1)


def _put_row(sheet: dict, row: int, values: list[str], where: str) -> None:
    for col, value in enumerate(values[:model.MAX_COLS]):
        _set(sheet, model.cell_name(row, col), value, where)


def _lines(value, item: dict, index: int, axis: str) -> list[int]:
    """0-based rows / columns of "4", "4,6", "4:6", "C", "C:D"."""
    if axis == "column" and isinstance(value, int) and not isinstance(value, bool) and value > 0:
        value = model.col_name(value - 1)              # a column given by its number (3 = C)
    text = str(value if value is not None else "").replace(" ", "").upper()
    found: set[int] = set()
    for part in filter(None, text.replace(";", ",").split(",")):
        first, _, last = part.partition(":")
        try:
            low = (int(re.sub(r"\D", "", first)) - 1) if axis == "row" else model.col_index(re.sub(r"[^A-Z]", "", first))
            high = low if not last else ((int(re.sub(r"\D", "", last)) - 1) if axis == "row"
                                         else model.col_index(re.sub(r"[^A-Z]", "", last)))
        except (ValueError, KeyError, IndexError):
            low = high = -1
        if low < 0 or high < low:
            raise Problem(f"{label(index, item)}: give at = a {'row number' if axis == 'row' else 'column letter'}")
        found.update(range(low, min(high, low + 10_000) + 1))
    if not found:
        raise Problem(f"{label(index, item)}: give at = a {'row number' if axis == 'row' else 'column letter'}")
    return sorted(found)


def _chart(sheet: dict, item: dict, where: str) -> None:
    kind = str(item.get("type") or item.get("chart_type") or item.get("text") or "bar").strip().lower()
    kind = CHART_SYNONYMS.get(kind, kind)
    box = parse_range(str(item.get("range") or item.get("data") or "").replace("$", "").upper())
    if kind not in CHART_TYPES:
        raise Problem(f"{where}: the chart types are {', '.join(CHART_TYPES)}")
    if box is None:
        raise Problem(f"{where}: give range = the cells it draws, like A1:B5 (first row: the names)")
    chart = {"type": kind, "range": range_text(box), "w": 480, "h": 300}
    series = chart_series(item.get("series"), box)
    if series:
        chart["series"] = series
    if item.get("title"):
        chart["title"] = str(item["title"])[:200]
    place = model.split_cell(str(item.get("at") or "").replace("$", "").upper()) if item.get("at") else None
    if place is None:
        cols = max((p[1] for a in sheet["cells"] if (p := model.split_cell(a))), default=0)
        place = (0, cols + 2)
    chart["at"] = model.cell_name(*place)
    sheet.setdefault("charts", []).append(chart)


def _format(sheet: dict, item: dict, where: str) -> None:
    box = parse_range(str(item.get("at") or "").replace("$", "").upper())
    if box is None:
        raise Problem(f"{where}: give at = a range like B2:B9")
    words = str(item.get("text") or "").lower().split()
    bold = any(word in ("bold", "grassetto") for word in words)
    fmt = next((FORMATS[word] for word in words if word in FORMATS), None)
    if not bold and fmt is None:
        raise Problem(f"{where}: text = bold, currency, percent, number, date or text")
    r1, c1, r2, c2 = box
    for row in range(r1, min(r2, r1 + 5000) + 1):
        for col in range(c1, c2 + 1):
            name = model.cell_name(row, col)
            cell = dict(sheet["cells"].get(name) or {})
            if bold:
                cell["b"] = True
            if fmt:
                cell["fmt"] = fmt
                if isinstance(item.get("dec"), int):
                    cell["dec"] = max(0, min(10, item["dec"]))
            sheet["cells"][name] = cell


def _cell_address(name: str) -> tuple[str | None, str]:
    sheet, _, address = str(name).rpartition("!")
    return (sheet.strip("'") or None), address


def apply(text: str, ops: list[dict], cells: dict | None = None) -> dict[str, str]:
    book = model.load(text)
    for index, item in enumerate(ops, 1):
        where = label(index, item)
        sheet = _sheet_of(book, item.get("sheet"), where)
        name = item.get("op")
        if name in ("set", "replace"):
            sheet_name, address = _cell_address(str(item.get("at") or ""))
            _set(_sheet_of(book, sheet_name, where) if sheet_name else sheet, address, item.get("text"), where)
        elif name in ("add_row", "add") and item.get("type") is None:
            start = _last_row(sheet) + 1
            rows = _rows(item.get("text"))
            if not rows:
                raise Problem(f"{where}: give text = the row as CSV (Caffè,4,2)")
            for offset, row in enumerate(rows):
                _put_row(sheet, start + offset, row, where)
        elif name == "insert_row":
            at = _lines(item.get("at"), item, index, "row")[0]
            rows = _rows(item.get("text")) or [[]]
            _shift_sheet(sheet, "row", at, len(rows))
            for offset, row in enumerate(rows):
                _put_row(sheet, at + offset, row, where)
        elif name == "delete_row":
            for row in reversed(_lines(item.get("at"), item, index, "row")):
                _shift_sheet(sheet, "row", row, -1)
        elif name == "insert_column":
            at = _lines(item.get("at"), item, index, "column")[0]
            _shift_sheet(sheet, "column", at, 1)
            values = str(item.get("text") or "").split("\n") if item.get("text") is not None else []
            if len(values) == 1 and "," in values[0] and "=" not in values[0]:
                values = values[0].split(",")
            for row, value in enumerate(values):
                _set(sheet, model.cell_name(row, at), value.strip(), where)
        elif name == "delete_column":
            for col in reversed(_lines(item.get("at"), item, index, "column")):
                _shift_sheet(sheet, "column", col, -1)
        elif name == "chart" or (name == "add" and item.get("type") is not None):
            _chart(sheet, item, where)
        elif name == "format":
            _format(sheet, item, where)
        elif name == "delete" and item.get("at") is not None:
            sheet_name, address = _cell_address(str(item.get("at")))
            if model.split_cell(address.replace("$", "").upper()) is None:
                raise Problem(f"{where}: for a row use delete_row, for a column delete_column")
            _set(sheet, address, None, where)
        else:
            raise Problem(f"{where}: a sheet takes cells, set, add_row, insert_row, delete_row, insert_column, "
                          f"delete_column, chart, format")
    for name, value in (cells or {}).items():        # after the row / column ops: a new column is then filled
        sheet_name, address = _cell_address(name)
        _set(_sheet_of(book, sheet_name, f"cells {str(name)[:20]}"), address, value, f"cells {str(name)[:20]}")
    return {model.ENTRY: json.dumps(model.load_value(book), ensure_ascii=False)}
