"""
Reading tabular files (CSV, TSV, Excel, JSON) for the interactive data views.

No heavy dependency: the csv module and openpyxl. A parsed table is kept in a
small cache keyed by file, modification time and sheet, so paging, sorting and
filtering from the interface do not re-read the file every time.
"""

from __future__ import annotations

import csv
import json
import math
import re
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.i18n import msg

MAX_ROWS = 100_000
MAX_COLUMNS = 200
CACHE_SIZE = 6
TEXT_SUFFIXES = {".csv", ".tsv", ".tab", ".txt"}
EXCEL_SUFFIXES = {".xlsx", ".xlsm"}
SUPPORTED_SUFFIXES = TEXT_SUFFIXES | EXCEL_SUFFIXES | {".json"}
MAX_SAFE_INTEGER = 2 ** 53 - 1        # largest integer a JavaScript number (the interface) holds exactly
INTEGER_TEXT = re.compile(r"^[+-]?\d+$")


class TabularError(ValueError):
    """The file cannot be read as a table (the text, created with msg(), is also shown to the user)."""


@dataclass
class Table:
    columns: list[str]
    rows: list[list[Any]]
    sheets: list[str] = field(default_factory=list)
    sheet: str | None = None
    truncated: bool = False


_cache: dict[tuple, Table] = {}
_cache_lock = threading.Lock()        # tables are read in worker threads (asyncio.to_thread): the eviction is not atomic


def _cell(value: Any) -> Any:
    """
    Numbers stay numbers (for sorting and charts); everything else becomes clean text. NaN/infinity stay text
    (they are not valid JSON) and so do integers beyond the exact range of a JavaScript number (long ids).
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return value if abs(value) <= MAX_SAFE_INTEGER else str(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    text = str(value).strip()
    if INTEGER_TEXT.match(text):
        number = int(text)                        # exact: float() would round a long id
        return number if abs(number) <= MAX_SAFE_INTEGER else text
    try:
        number = float(text)
    except ValueError:
        return text
    return number if math.isfinite(number) else text


def _header(raw: list[Any]) -> list[str]:
    names, seen = [], {}
    for index, value in enumerate(raw[:MAX_COLUMNS]):
        name = str(value).strip() if value not in (None, "") else f"column_{index + 1}"
        seen[name] = seen.get(name, 0) + 1
        names.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    return names


def _from_rows(raw_rows, sheets: list[str], sheet: str | None) -> Table:
    iterator = iter(raw_rows)
    header = next(iterator, None)
    if header is None:
        raise TabularError(msg("the file is empty"))
    columns = _header(list(header))
    rows, truncated = [], False
    for raw in iterator:
        values = list(raw)[:len(columns)]
        if not any(v not in (None, "") for v in values):
            continue
        if len(rows) >= MAX_ROWS:
            truncated = True
            break
        rows.append([_cell(v) for v in values] + [""] * (len(columns) - len(values)))
    return Table(columns, rows, sheets, sheet, truncated)


def read_table(path: Path, sheet: str | None = None) -> Table:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise TabularError(msg("unsupported file type: {suffix} (csv, tsv, xlsx, json)", suffix=suffix or path.name))
    key = (str(path), path.stat().st_mtime, sheet)
    with _cache_lock:
        cached = _cache.get(key)
    if cached is not None:
        return cached
    if suffix in EXCEL_SUFFIXES:
        from openpyxl import load_workbook

        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except (zipfile.BadZipFile, KeyError, OSError, ValueError, NotImplementedError) as exc:   # not a workbook
            raise TabularError(f"{path.name}: not a readable workbook ({exc})") from None
        try:
            names = workbook.sheetnames
            chosen = sheet if sheet in names else names[0]
            table = _from_rows(workbook[chosen].iter_rows(values_only=True), names, chosen)
        finally:
            workbook.close()
    elif suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except ValueError as exc:
            raise TabularError(msg("the JSON file is not a list of records")) from exc
        records = data if isinstance(data, list) else next((v for v in data.values() if isinstance(v, list)), None) if isinstance(data, dict) else None
        if not records or not all(isinstance(r, dict) for r in records[:50]):
            raise TabularError(msg("the JSON file is not a list of records"))
        columns = list(dict.fromkeys(key for record in records[:500] for key in record))
        table = _from_rows([columns, *([record.get(c) for c in columns] for record in records if isinstance(record, dict))], [], None)
    else:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        sample = text[:20000]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if suffix in (".tsv", ".tab") else csv.excel
        try:
            table = _from_rows(csv.reader(text.splitlines(), dialect), [], None)
        except csv.Error as exc:                 # a field over the csv limit, a NUL byte...
            raise TabularError(f"{path.name}: unreadable table ({exc})") from None
    with _cache_lock:
        if key not in _cache and len(_cache) >= CACHE_SIZE:
            _cache.pop(next(iter(_cache)))
        _cache[key] = table
    return table


def _sort_key(value: Any) -> tuple:
    # numbers first (in order), then text, empty cells last
    if value == "":
        return (2, 0, "")
    if isinstance(value, (int, float)):
        return (0, value, "")
    return (1, 0, str(value).lower())


def query_table(table: Table, offset: int = 0, limit: int = 100, sort: str | None = None, descending: bool = False,
                search: str = "") -> dict[str, Any]:
    """One page of rows after filtering (text contained in any cell) and sorting by a column."""
    rows = table.rows
    needle = search.strip().lower()
    if needle:
        rows = [row for row in rows if any(needle in str(cell).lower() for cell in row)]
    if sort in table.columns:
        index = table.columns.index(sort)
        rows = sorted(rows, key=lambda row: _sort_key(row[index]), reverse=descending)
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    return {"columns": table.columns, "rows": rows[offset:offset + limit], "total": len(rows), "all_rows": len(table.rows),
            "offset": offset, "sheets": table.sheets, "sheet": table.sheet, "truncated": table.truncated}


def column_values(table: Table, name: str) -> list[Any]:
    if name not in table.columns:
        raise TabularError(msg("column not found: {name}. Columns: {columns}",
                               name=name, columns=", ".join(table.columns[:30])))
    index = table.columns.index(name)
    return [row[index] for row in table.rows]
