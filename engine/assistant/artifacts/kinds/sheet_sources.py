"""
What a spreadsheet artifact may be written in, read forgivingly (a small local model's output included) into the one
workbook the page edits (sheet_model's sheet.json).

  sheet.json            the workbook; also accepted: fenced, with comments or trailing commas, a bare sheet
                        {"cells": ...}, a list of sheets, a list of rows ([["a", 1], ...]) or of records
                        ([{"name": "a", "age": 1}]); CSV or a Markdown table written into it
  sheet.csv, sheet.md, sheet.txt, any other top-level .csv / .tsv     one sheet (CSV / TSV, ; or , or tab, decimal
                        commas, € and %, dates, "=..." formulas, a header row), or a Markdown table
  sheets/<Name>.csv     one sheet each, named after the file (in name order)

  read_book(source)     (workbook, folded, problems): `folded` are the simple files the workbook was made from (the
                        kind removes them from the version: sheet.json stays the one truth, and a simple file given
                        again later replaces it); problems are short and name the file and line
"""

from __future__ import annotations

from engine.assistant.artifacts.kinds import lenient, sheet_model as model
from engine.assistant.artifacts.kinds.base import Source, text_of

ENTRY = model.ENTRY
SIMPLE_NAMES = ("sheet.csv", "sheet.tsv", "sheet.md", "sheet.txt")
FOLDER = "sheets/"
TABLE_SUFFIXES = (".csv", ".tsv", ".md", ".txt")


def _name(path: str) -> str:
    return path.rsplit("/", 1)[-1].rsplit(".", 1)[0] or model.DEFAULT_SHEET


def simple_files(source: Source) -> list[str]:
    """The simple files of a source, in the order their sheets come."""
    folder = sorted(path for path in source if path.startswith(FOLDER) and path.lower().endswith(TABLE_SUFFIXES)
                    and path.count("/") == 1)
    named = [path for path in SIMPLE_NAMES if path in source]
    other = sorted(path for path in source if "/" not in path and path.lower().endswith((".csv", ".tsv"))
                   and path not in named)
    return named + other + folder


def book_from_value(value) -> dict | None:
    """A workbook from any of the JSON shapes a model writes; None when the shape is not a table at all."""
    if isinstance(value, dict) and isinstance(value.get("sheets"), (list, dict)):
        sheets = value["sheets"]
        if isinstance(sheets, dict):                        # {"Name": {"cells": ...}} or {"Name": [[...]]}
            sheets = [{"name": name, **(sheet if isinstance(sheet, dict) else {"rows": sheet})}
                      for name, sheet in sheets.items()]
        return model.load_value({**value, "sheets": [_sheet(sheet, index) for index, sheet in enumerate(sheets)]})
    if isinstance(value, dict) and ("cells" in value or "rows" in value):
        return model.load_value({"sheets": [_sheet(value, 0)]})
    if isinstance(value, list) and value and all(isinstance(item, dict) and ("cells" in item or "rows" in item)
                                                 for item in value):
        return model.load_value({"sheets": [_sheet(item, index) for index, item in enumerate(value)]})
    if isinstance(value, list):
        return model.load_value({"sheets": [_sheet({"rows": value}, 0)]})
    return None


def _sheet(sheet, index: int) -> dict:
    """A sheet as sheet_model reads it: "rows" (lists, or records with a header made of their keys) become cells."""
    if not isinstance(sheet, dict):
        return {}
    rows = sheet.get("rows")
    if "cells" in sheet or not isinstance(rows, list):
        return sheet
    if rows and all(isinstance(row, dict) for row in rows):
        header = list(dict.fromkeys(key for row in rows for key in row))
        rows = [header] + [[row.get(key, "") for key in header] for row in rows]
    table = [[_text(cell) for cell in row] if isinstance(row, list) else [_text(row)] for row in rows]
    made = model.sheet_from_rows(table, str(sheet.get("name") or f"Sheet{index + 1}"))
    return {**{key: value for key, value in sheet.items() if key != "rows"}, "cells": made["cells"],
            **({"freeze": 1} if made.get("freeze") else {})}


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def read_book(source: Source) -> tuple[dict, list[str], list[str]]:
    simple = simple_files(source)
    if simple:
        taken: set[str] = set()
        sheets = [model.sheet_from_text(text_of(source, path), _name(path), taken) for path in simple]
        return model.load_value({"sheets": sheets}), simple, []
    if ENTRY not in source:
        return model.load_value({}), [], [f"a spreadsheet needs {ENTRY} or sheet.csv (CSV; cells starting with = "
                                          "are formulas, e.g. =SUM(B2:B5))"]
    text = text_of(source, ENTRY)
    if not text.strip():
        return model.load_value({}), [], []
    if not lenient.looks_like_json(text):
        found, _ = lenient.rows(text)
        if found:
            return model.load_value({"sheets": [model.sheet_from_text(text, model.DEFAULT_SHEET)]}), [], []
    value, problems = lenient.loads(text, ENTRY)
    if problems:
        return model.load_value({}), [], problems
    book = book_from_value(value)
    if book is None:
        return model.load_value({}), [], [f'{ENTRY}: write {{"sheets": [{{"name": "Sheet1", "cells": {{"A1": {{"v": 1}}}}}}]}}'
                                          " or the sheet as CSV"]
    return book, [], []
