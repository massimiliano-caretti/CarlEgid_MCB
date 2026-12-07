"""
Helper run in the agent's Python environment (not in the engine).

Creates an Excel file (.xlsx) from a JSON specification:
{
  "sheets": [
    {"name": "Sales", "rows": [["Month", "Total"], ["January", 120]],
     "formulas": {"B14": "=SUM(B2:B13)"}, "chart": {"type": "bar", "title": "...", "data_col": 2}}
  ]
}
The first row of each sheet is the header (bold, frozen). The formulas carry their cached values (xlsx_values.py,
next to this file) so readers that do not recalculate see numbers; Excel and LibreOffice recalculate on open.

Usage:
    python spreadsheet_builder.py <spec.json> <output.xlsx>
"""

import json
import re
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

try:
    from xlsx_values import with_cached_values                    # run as a script: its folder is on sys.path
except ImportError:                                               # loaded from its path inside the engine (tests)
    from engine.sandbox.helpers.xlsx_values import with_cached_values

HEADER_FILL = PatternFill("solid", fgColor="DDE7F3")
CHART_TYPES = {"bar": BarChart, "line": LineChart, "pie": PieChart}
MAX_COLUMN_WIDTH = 60
MAX_SHEET_NAME = 31                                   # Excel's limit
FORBIDDEN_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")     # Excel refuses these in a sheet name


def sheet_title(name, index: int) -> str:
    """A title Excel accepts: forbidden characters replaced, at most 31 characters, never empty."""
    title = FORBIDDEN_SHEET_CHARS.sub("-", str(name or "")).strip().strip("'")[:MAX_SHEET_NAME]
    return title or f"Sheet{index + 1}"


def write_sheet(worksheet, spec: dict) -> None:
    rows = spec.get("rows") or []
    for row in rows:
        worksheet.append(row)
    if rows:
        for cell in worksheet[1]:
            cell.font = Font(bold=True)
            cell.fill = HEADER_FILL
            cell.alignment = Alignment(horizontal="center")
        worksheet.freeze_panes = "A2"
    for address, formula in (spec.get("formulas") or {}).items():
        worksheet[address] = formula
    autofit_columns(worksheet)
    if spec.get("chart") and len(rows) > 1:
        add_chart(worksheet, spec["chart"], len(rows))


def autofit_columns(worksheet) -> None:
    for column_cells in worksheet.columns:
        length = max(len(str(c.value)) if c.value is not None else 0 for c in column_cells)
        worksheet.column_dimensions[get_column_letter(column_cells[0].column)].width = min(length + 2, MAX_COLUMN_WIDTH)


def add_chart(worksheet, chart_spec: dict, row_count: int) -> None:
    chart = CHART_TYPES.get(chart_spec.get("type", "bar"), BarChart)()
    chart.title = chart_spec.get("title", "")
    data_col = int(chart_spec.get("data_col", 2))
    data = Reference(worksheet, min_col=data_col, min_row=1, max_row=row_count)
    labels = Reference(worksheet, min_col=1, min_row=2, max_row=row_count)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(labels)
    worksheet.add_chart(chart, f"{get_column_letter(worksheet.max_column + 2)}2")


def build(spec_path: str, output_path: str) -> None:
    spec = json.loads(open(spec_path, encoding="utf-8").read())
    workbook = Workbook()
    workbook.remove(workbook.active)
    for index, sheet_spec in enumerate(spec.get("sheets") or [{"name": "Sheet1", "rows": []}]):
        write_sheet(workbook.create_sheet(sheet_title(sheet_spec.get("name"), index)), sheet_spec)
    workbook.calculation.fullCalcOnLoad = True
    data, _filled, _skipped = with_cached_values(workbook)
    Path(output_path).write_bytes(data)


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2])
    print("ok")
