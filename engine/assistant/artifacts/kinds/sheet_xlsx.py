"""
The spreadsheet kind and .xlsx files, through openpyxl ONLY when it is already installed (never installed here).

  missing_openpyxl()        None, or the "not installed" message
  book_to_xlsx(book)        the .xlsx bytes: every sheet, values and formulas in Excel's names (sheet_formulas.py:
                            SOMMA -> SUM, _xlfn. prefixes; an array that spilled as an array formula over its size;
                            Excel and LibreOffice compute them on open; each also carries a cached value for readers
                            that do not compute: engine/sandbox/helpers/xlsx_values.py, else the page's last value
                            when it has one), number formats (dates, times in the reader's
                            locale: Excel's built-in formats), the styles, column widths and the sheet's parts
                            (sheet_xlsx_extras.py: merges, frozen panes, hidden rows / columns, conditional formats,
                            validation, charts, filter), the defined names (workbook names)
  xlsx_to_book(data)        the workbook (sheet_model's form) of an .xlsx: formulas kept with their cached values,
                            formats, styles and the sheet's parts read back; at most the sheet_model limits
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import logging
import math

from engine.assistant.artifacts.kinds import sheet_model as model
from engine.assistant.artifacts.kinds.sheet_formulas import from_excel, implied_format, to_excel
from engine.assistant.artifacts.kinds.sheet_xlsx_extras import read_sheet, read_style, write_sheet, write_style
from engine.sandbox.helpers.xlsx_values import with_cached_values

logger = logging.getLogger(__name__)

NOT_INSTALLED = ("openpyxl is not installed, so an .xlsx cannot be made or read. Install it into CarlEgid's Python "
                 "with `python -m pip install openpyxl` (CarlEgid never installs it by itself); the CSV export works "
                 "without it.")
NUMBER_FORMATS = {"number": "#,##0.{dec}", "percent": "0.{dec}%", "currency": "#,##0.{dec} €",
                  "date": "mm-dd-yy", "time": "h:mm", "datetime": "m/d/yy h:mm", "text": "@"}   # Excel's built-in 14, 20, 22
CURRENCY_MARKS = {"USD": '"$"#,##0.{dec}', "GBP": '"£"#,##0.{dec}', "JPY": '"¥"#,##0.{dec}'}
PIXELS_PER_CHAR = 7.0
EPOCH = dt.datetime(1899, 12, 30)


def missing_openpyxl() -> str | None:
    return None if importlib.util.find_spec("openpyxl") else NOT_INSTALLED


def number_format(cell: dict) -> str | None:
    kind = cell.get("fmt") or implied_format(cell.get("f"))
    if kind not in NUMBER_FORMATS:
        return None
    decimals = cell.get("dec", 0 if kind == "percent" else 2)
    pattern = NUMBER_FORMATS[kind]
    if kind == "currency" and cell.get("cur") and cell["cur"] != "EUR":
        pattern = CURRENCY_MARKS.get(cell["cur"], f'#,##0.{{dec}} [${cell["cur"]}]')
    return pattern.replace(".{dec}", "." + "0" * decimals if decimals else "")


def _formula(address: str, cell: dict):
    from openpyxl.worksheet.formula import ArrayFormula

    text = to_excel(cell["f"])
    size = cell.get("sp")
    if not size or size == [1, 1]:
        return text
    at = model.split_cell(address)
    return ArrayFormula(f"{address}:{model.cell_name(at[0] + size[0] - 1, at[1] + size[1] - 1)}", text)


def book_to_xlsx(book: dict) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    page_values: dict = {}
    for sheet in book["sheets"]:
        target = workbook.create_sheet(sheet["name"])
        for address, cell in sheet["cells"].items():
            place = target[address]
            if "f" in cell:
                place.value = _formula(address, cell)
                if "v" in cell and "sp" not in cell:
                    page_values[(target.title, address)] = cell["v"]
            elif cell.get("fmt") in ("date", "datetime") and isinstance(cell.get("v"), (int, float)):
                place.value = EPOCH + dt.timedelta(days=float(cell["v"]))
            else:
                place.value = cell.get("v")
            found = number_format(cell)
            if found:
                place.number_format = found
            write_style(place, cell)
        for letters, width in sheet.get("colWidths", {}).items():
            target.column_dimensions[letters].width = round(width / PIXELS_PER_CHAR, 1)
        write_sheet(target, sheet)
    if not workbook.sheetnames:
        workbook.create_sheet(model.DEFAULT_SHEET)
    _write_names(workbook, book.get("names") or {})
    workbook.active = min(book.get("active", 0), len(workbook.sheetnames) - 1)
    workbook.calculation.fullCalcOnLoad = True
    data, filled, skipped = with_cached_values(workbook, page_values)
    if skipped:
        logger.debug("xlsx export: %d formulas with a cached value, %d without", filled, skipped)
    return data


def _write_names(workbook, names: dict) -> None:
    from openpyxl.workbook.defined_name import DefinedName

    for name, ref in names.items():
        found = DefinedName(name, attr_text=ref)
        if hasattr(workbook.defined_names, "add"):              # openpyxl 3.1
            workbook.defined_names.add(found)
        else:
            workbook.defined_names.append(found)


def _read_names(workbook) -> dict:
    found = workbook.defined_names
    items = found.items() if hasattr(found, "items") else ((d.name, d) for d in getattr(found, "definedName", []))
    return {name: str(entry.attr_text or "") for name, entry in items if getattr(entry, "localSheetId", None) is None}


def _format_of(code: str) -> tuple[str | None, int | None]:
    text = str(code or "General")
    if text in ("General", "@"):
        return ("text" if text == "@" else None), None
    decimals = len(text.split(".")[1].rstrip("%€ $").split(";")[0]) if "." in text else 0
    decimals = min(decimals, 10)
    if "%" in text:
        return "percent", decimals
    if any(mark in text for mark in ("€", "$", "£", "[$")):
        return "currency", decimals
    low = text.lower()
    dated = any(mark in low for mark in ("yy", "dd", "mm/", "/mm", "mm-", "-mm", "d/", "/d"))
    if "h" in low and ":" in low:
        return ("datetime" if dated else "time"), None
    if dated:
        return "date", None
    if "0" in text:
        return "number", decimals
    return None, None


def _plain(value):
    if isinstance(value, dt.datetime):
        return round((value - EPOCH).total_seconds() / 86400, 6)
    if isinstance(value, dt.date):
        return (dt.datetime(value.year, value.month, value.day) - EPOCH).days
    if isinstance(value, dt.time):
        return round((value.hour * 3600 + value.minute * 60 + value.second) / 86400, 6)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def xlsx_to_book(data: bytes) -> dict:
    from openpyxl import load_workbook

    formulas = load_workbook(io.BytesIO(data), data_only=False, read_only=False)
    cached = load_workbook(io.BytesIO(data), data_only=True, read_only=False)
    sheets, count = [], 0
    for target in formulas.worksheets[:model.MAX_SHEETS]:
        values = cached[target.title]
        cells: dict = {}
        for row in target.iter_rows(max_row=min(target.max_row, model.MAX_ROWS),
                                    max_col=min(target.max_column, model.MAX_COLS)):
            for place in row:
                raw = place.value
                if hasattr(raw, "text") and hasattr(raw, "ref"):        # an array formula
                    raw = raw.text
                style = read_style(place)
                if (raw is None and not style) or count >= model.MAX_CELLS:
                    continue
                cell: dict = dict(style)
                if isinstance(raw, str) and raw.startswith("="):
                    cell["f"] = from_excel(raw)[:model.MAX_FORMULA]
                    found = _plain(values[place.coordinate].value)
                    if found is not None:
                        cell["v"] = found
                elif raw is not None:
                    cell["v"] = _plain(raw)
                kind, decimals = _format_of(place.number_format)
                if isinstance(raw, (dt.date, dt.datetime)) and kind not in ("date", "datetime"):
                    kind = "datetime" if isinstance(raw, dt.datetime) and (raw.hour or raw.minute) else "date"
                if kind:
                    cell["fmt"] = kind
                if decimals is not None and kind in ("number", "percent", "currency"):
                    cell["dec"] = decimals
                horizontal = place.alignment.horizontal if place.alignment is not None else None
                if horizontal in model.ALIGNS:
                    cell["align"] = horizontal
                clean = model.clean_cell(cell)
                if clean:
                    cells[place.coordinate] = clean
                    count += 1
        entry: dict = {"name": target.title, "cells": cells}
        widths = {letters: int(dimension.width * PIXELS_PER_CHAR)
                  for letters, dimension in target.column_dimensions.items()
                  if dimension.width and 24 <= dimension.width * PIXELS_PER_CHAR <= 1200}
        if widths:
            entry["colWidths"] = widths
        entry.update(read_sheet(target))
        sheets.append(entry)
    active = formulas.index(formulas.active) if formulas.active in formulas.worksheets else 0
    return model.load_value({"sheets": sheets, "active": active, "names": _read_names(formulas)})
