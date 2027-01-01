"""
The spreadsheet kind: sheet.json (sheet_model.py) as an editable grid in the page, with formulas computed there by
CarlEgid's own engine (assets/formula.js: no eval), saved as a new version through the runtime bridge.

  sources     sheet.json, or the simple forms a small model writes (sheet_sources.py: sheet.csv, a Markdown table,
              sheets/<Name>.csv, CSV written into sheet.json, JSON with fences / comments / trailing commas, rows)
  render      {"index.html": the editor (a static table of the first sheet for a reader without script), sheet.json
              (the cleaned workbook; the simple files it was made from are removed: None), the editor's scripts,
              labels and style sheet as the kind's shared files (page_code(), kind_code.py: the same for every sheet)}
  validate    something readable as a workbook; short problems naming the file and line otherwise
  page        the editor of assets/sheet*.js (docs/ARTIFACTS.md: virtualized grid, formats, conditional formats
              (sheet_cf.js), validation, filter, notes, charts (sheet_chart*.js), freeze panes (sheet_freeze.js), find &
              replace) over the formula engine of assets/formula*.js, the
              names of other languages handed to it by sheet_formulas.alias_script()
  EXPORTS     xlsx (openpyxl: values, formulas in Excel's names, styles and the sheet's parts: charts, conditional
              formats, frozen panes, the printed page), ods and pdf (LibreOffice from that .xlsx, office.py: it
              computes the formulas and draws the charts; the .ods gets the frozen panes back, sheet_ods.py), csv (the active sheet, formulas as their last computed values), json (the workbook), html (the page)
  blank(title)  {"sheet.json": an empty Sheet1 with a header row frozen}
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, kind_code, office, sheet_model as model
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.office_icons import button, icon
from engine.assistant.artifacts.kinds.sheet_formulas import alias_script
from engine.assistant.artifacts.kinds.sheet_sources import read_book
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import localized, mark, msg

ENTRY = model.ENTRY
STATIC_ROWS, STATIC_COLS = 200, 30
ENGINE = ("formula.js", "formula_graph.js", "formula_functions.js", "formula_math.js", "formula_text.js",
          "formula_lookup.js", "formula_dates.js")
SCRIPTS = ("sheet_format.js", "sheet_ops.js", "office.js", "sheet_view.js", "sheet_actions.js", "sheet_panels.js",
           "sheet_filter.js", "sheet_sort.js", "sheet_keys.js", "sheet_freeze.js", "sheet_chart_draw.js", "sheet_chart.js",
           "sheet_tools.js", "sheet_names.js", "sheet_pivot.js", "sheet.js")
# the tools loaded on their first use (sheet_tools.js, edit_kit.on_demand): the conditional formatting editor and the
# chart panel, with their own labels and style sheet
TOOL_SCRIPTS = ("sheet_cf.js", "sheet_chart_panel.js")
TOOL_LABELS = (
    mark("Greater than"), mark("Less than"), mark("At least"), mark("At most"), mark("Equal to"), mark("Not equal to"),
    mark("Between"), mark("Text contains"), mark("Top N"), mark("Bottom N"), mark("Colour scale"), mark("Data bar"),
    mark("and"), mark("Value"), mark("Text"), mark("Fill"), mark("Add rule"), mark("Write a value"),
    mark("Format cells if"), mark("Style"), mark("Minimum"), mark("Midpoint"), mark("Maximum"), mark("Colour"),
    mark("Edit"), mark("Cancel"), mark("Update"), mark("Insert"), mark("Delete chart"), mark("Select at least two cells"),
    mark("Data range"), mark("Title"), mark("Stacked"), mark("Column chart"), mark("Bar chart"), mark("Line chart"),
    mark("Pie chart"), mark("Area chart"), mark("Scatter chart"), mark("Series"), mark("Charts on this sheet"),
)
# on a phone (under 600 px) the toolbar keeps these in its one row; the others move into its "More" menu
EVERYDAY = ("undo", "redo", "bold", "italic", "filter", "find", "more")
FORMATS = (("general", mark("General")), ("number", mark("Number")), ("percent", mark("Percent")),
           ("currency", mark("Currency")), ("date", mark("Date")), ("time", mark("Time")),
           ("datetime", mark("Date and time")), ("text", mark("Plain text")))
BORDERS = (("", mark("Borders")), ("all", mark("All borders")), ("outline", mark("Outside borders")),
           ("bottom", mark("Bottom border")), ("none", mark("No borders")))
LABELS = (
    mark("Bold"), mark("Align left"), mark("Align center"), mark("Align right"), mark("More decimals"),
    mark("Fewer decimals"), mark("Insert row"), mark("Delete rows"), mark("Insert column"), mark("Delete columns"),
    mark("Sort A to Z"), mark("Sort Z to A"), mark("Number format"), mark("Add sheet"),
    mark("Delete sheet"), mark("Cell"), mark("Edited in the spreadsheet"), mark("Drag to fill down"), mark("Sheet"),
    mark("Sum {sum} · Average {average} · Count {count}"), mark("Formula"), mark("Cell or range"),
    *(label for _, label in FORMATS), *(label for _, label in BORDERS),
    # the toolbar's other buttons
    mark("Italic"), mark("Underline"), mark("Text colour"), mark("Fill colour"), mark("No fill"), mark("Wrap text"),
    mark("Merge cells"), mark("Clear formatting"), mark("Hide rows"), mark("Hide columns"),
    mark("Show hidden rows and columns"), mark("Freeze up to the selection"), mark("Filter"), mark("Freeze"),
    mark("Conditional formatting"), mark("Data validation"), mark("Insert chart"), mark("Note"),
    mark("Find and replace"),
    # the panels (sheet_panels.js, sheet_filter.js), the charts (sheet_chart.js) and the tools' loader (sheet_tools.js)
    mark("Close"), mark("Delete"), mark("Not a range: {range}"), mark("Apply to range"),
    mark("Dropdown list"), mark("Checkbox"), mark("a, b, c or Lists!A1:A5"), mark("Items (comma separated) or a range"),
    mark("Reject other values"), mark("Add"), mark("Write the items"), mark("Kind"), mark("Choose from the list"),
    mark("Not in the list: {value}"), mark("Find"), mark("Replace with"), mark("Match case"), mark("Whole cell"),
    mark("Search in formulas"), mark("Find next"), mark("Replace"), mark("Replace all"), mark("No match"),
    mark("Replaced {count}"), mark("Save note"), mark("Delete note"), mark("Select a table with a header row"),
    mark("Search"), mark("(empty)"), mark("Apply"), mark("Select all"), mark("Clear"), mark("Chart"),
    mark("Arrow keys move the chart, Shift+arrow keys resize it, Enter edits it, Delete removes it"),
    mark("The editing tools did not load: try again"),
    # freeze panes (sheet_freeze.js)
    mark("No rows"), mark("1 row"), mark("2 rows"), mark("Up to row {row}"), mark("No columns"), mark("1 column"),
    mark("2 columns"), mark("Up to column {col}"), mark("Drag to freeze rows"), mark("Drag to freeze columns"),
    # sorting (sheet_sort.js)
    mark("Sort range"), mark("Sort by"), mark("Then by"), mark("Sort order"), mark("A to Z"), mark("Z to A"),
    mark("Data has a header row"), mark("(none)"), mark("Column {name}"), mark("Sort"), mark("Nothing to sort"),
    mark("Sorted {range}"),
    # the cell menu (sheet_keys.js)
    mark("Cell actions"), mark("Cut"), mark("Copy"), mark("Paste"), mark("Clear contents"), mark("Press Ctrl+V to paste"),
    mark("Press Ctrl+X to cut"), mark("Unfreeze panes"),
    # named ranges, the phone toolbar (sheet_names.js) and the pivot table (sheet_pivot.js)
    mark("Named ranges"), mark("Named range {name}: {range}"), mark("Not a valid name: {name}"),
    mark("No named ranges yet"), mark("Go to {name}"), mark("Delete {name}"), mark("Name"), mark("More tools"),
    mark("More"), mark("Pivot table"), mark("From {range}"), mark("Rows"), mark("Columns"), mark("Values"),
    mark("Summarize by"), mark("Sum"), mark("Count"), mark("Average"), mark("Create"), mark("Total"), mark("Pivot"),
    mark("Pivot table written to {sheet}"),
)


def book_of(source: Source) -> dict:
    """The workbook of a source (sheet_sources.read_book)."""
    return read_book(source)[0]


def _static_table(book: dict) -> str:
    sheet = book["sheets"][book.get("active", 0)]
    rows = model.grid(sheet)[:STATIC_ROWS]
    if not rows:
        return ""
    body = "".join("<tr>" + "".join(f"<td>{escape(model.shown(cell))}</td>" for cell in row[:STATIC_COLS]) + "</tr>"
                   for row in rows)
    return f'<table class="grid"><tbody>{body}</tbody></table>'


def _select(action: str, label: str, options) -> str:
    items = "".join(f'<option value="{value}" data-t="{escape(text)}">{escape(text)}</option>' for value, text in options)
    return (f'<select data-act="{action}" data-t-title="{escape(label)}" data-t-label="{escape(label)}" '
            f'title="{escape(label)}">{items}</select>')


def _swatch(action: str, label: str, icon_name: str, value: str) -> str:
    return (f'<label class="tool swatch" data-t-title="{escape(label)}" title="{escape(label)}">{icon(icon_name)}'
            f'<input type="color" data-act="{action}" value="{value}" data-t-label="{escape(label)}" '
            f'aria-label="{escape(label)}"></label>')


def _more(html: str) -> str:
    """The toolbar buttons that go into the "More" menu on a phone (data-more), the everyday ones left alone."""
    return re.sub(r'<button type="button" data-act="([\w-]+)"',
                   lambda m: m.group(0) + ("" if m.group(1) in EVERYDAY else " data-more"), html)


def _toolbar() -> str:
    groups = (
        button("undo", "Undo", "undo") + button("redo", "Redo", "redo"),
        button("bold", "Bold", "bold", pressed=False) + button("italic", "Italic", "italic", pressed=False)
        + button("underline", "Underline", "underline", pressed=False)
        + _swatch("color", "Text colour", "text-color", "#28251f") + _swatch("fill", "Fill colour", "fill", "#fffefb")
        + button("fill-none", "No fill"),
        button("align-left", "Align left", "align-left", pressed=False)
        + button("align-center", "Align center", "align-center", pressed=False)
        + button("align-right", "Align right", "align-right", pressed=False)
        + button("wrap", "Wrap text", "wrap", pressed=False) + button("merge", "Merge cells", "merge", pressed=False),
        _select("fmt", "Number format", FORMATS) + button("dec-less", "Fewer decimals", "decimals-less")
        + button("dec-more", "More decimals", "decimals-more") + _select("borders", "Borders", BORDERS)
        + button("clear-format", "Clear formatting", "clear-format"),
        button("row-insert", "Insert row", "row-insert") + button("row-delete", "Delete rows", "row-delete")
        + button("col-insert", "Insert column", "col-insert") + button("col-delete", "Delete columns", "col-delete")
        + button("hide-rows", "Hide rows", "hide-rows") + button("hide-cols", "Hide columns", "hide-cols")
        + button("unhide", "Show hidden rows and columns", "unhide"),
        button("sort-asc", "Sort A to Z", "sort-asc") + button("sort-desc", "Sort Z to A", "sort-desc")
        + button("sort-range", "Sort range", "sort-range")
        + button("filter", "Filter", "filter", pressed=False)
        + button("freeze", "Freeze", "freeze", extra=' aria-haspopup="menu" aria-expanded="false"'),
        button("cf", "Conditional formatting", "cf") + button("validation", "Data validation", "validation")
        + button("chart", "Insert chart", "chart") + button("note", "Note", "cell-note")
        + button("names", "Named ranges", "tag") + button("pivot", "Pivot table", "pivot")
        + button("find", "Find and replace", "search"),
        button("more", "More", "more", extra=' aria-haspopup="menu" aria-expanded="false" hidden'),
    )
    return ('<div class="office-bar" role="toolbar" aria-label="Spreadsheet">'
            + "".join(f'<span class="group">{_more(group)}</span>' for group in groups)
            + '<span class="spacer"></span><span class="office-status" aria-live="polite"></span>'
            + '<span class="office-dot"></span>' + button("save", "Save", primary=True) + "</div>")


@cache
def tools() -> tuple[str, bytes]:
    """(path, bytes) of the tools a page loads on their first use (sheet_tools.js): the conditional formatting editor
    and the chart panel, their labels and style sheet."""
    return edit_kit.on_demand("spreadsheet", "tools", TOOL_SCRIPTS, TOOL_LABELS, ("sheet_tools.css",))


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every spreadsheet page (kind_code.py): the formula engine and the editor's
    scripts with the labels in every language, its style sheet and the tools loaded on their first use; the same
    bytes for every page."""
    script = "\n".join([asset(ENGINE[0]), alias_script(), *(asset(name) for name in ENGINE[1:]),
                        *(asset(name) for name in SCRIPTS)])
    return kind_code.build("spreadsheet", script, asset("office.css") + asset("sheet.css"), LABELS, parts=(tools(),))


def render_page(source: Source, title: str = "", standalone: bool = False) -> str:
    """The page; standalone: one self-contained file (the shared script and style sheet inlined)."""
    book = book_of(source)
    name = title.strip() or "Spreadsheet"
    later = "" if standalone else f' data-tools="{escape(tools()[0])}"'     # alone: the tools are inline below
    body = (f'<h1 class="visually-hidden">{escape(name)}</h1>{_toolbar()}'
            f'<main class="sheet"{later}>'
            '<div class="formula-bar"><input class="name-box" data-t-label="Cell or range" aria-label="Cell or range" '
            'spellcheck="false"><span class="fx" aria-hidden="true">fx</span>'
            '<input class="formula-input" data-t-label="Formula" aria-label="Formula" spellcheck="false"></div>'
            f'<div class="grid-wrap" tabindex="0">{_static_table(book)}</div>'
            '<div class="sheet-foot"><div class="sheet-tabs" role="tablist"></div>'
            + button("sheet-add", "Add sheet", "plus") + button("sheet-delete", "Delete sheet", "trash")
            + '<span class="sel-stats" aria-live="polite"></span></div></main>')
    data = json_island(json.dumps(book, ensure_ascii=False, separators=(",", ":")))
    code = page_code()
    html = kind_code.attach(page(name, body, "", "", data), code)
    if not standalone:
        return html
    late = re.sub(r"</(script)", r"<\\/\1", tools()[1].decode("utf-8"), flags=re.IGNORECASE)
    html = kind_code.inline(html, code)                        # the tools too: a file opened alone has no _vendor/
    at = html.rindex("</body>")
    return html[:at] + "<script>\n" + late + "</script>\n" + html[at:]


def render(source: Source, title: str = "") -> Files:
    book, folded, _ = read_book(source)
    files: dict = kept_sources(source)
    text = json.dumps(book, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        same = json.loads(text_of(source, ENTRY)) == book if ENTRY in source and not folded else False
    except ValueError:
        same = False
    if not same:
        files[ENTRY] = text                           # the cleaned workbook replaces what it was read from
    files.update({path: None for path in folded})
    files["index.html"] = render_page(source, title).encode("utf-8")
    files.update(kind_code.files(page_code()))
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read_book(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    name = localized(msg("Sheet"), language) + "1"            # as the page names the next ones: t("Sheet") + n
    return {ENTRY: json.dumps({"sheets": [{"name": name, "cells": {}, "freeze": 0}], "active": 0}, ensure_ascii=False)}


# ----- exports ---------------------------------------------------------------------------------------------------

def _name(title: str, extension: str) -> str:
    return f"{slug(title or 'spreadsheet')}.{extension}"


def _xlsx(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx
    return ExportResult(True, _name(title, "xlsx"), office.MEDIA_TYPES["xlsx"], book_to_xlsx(book_of(source)))


def _through_office(target: str):
    def run(source: Source, title: str) -> ExportResult:
        from engine.assistant.artifacts.kinds.sheet_ods import with_frozen_panes
        from engine.assistant.artifacts.kinds.sheet_xlsx import book_to_xlsx
        book = book_of(source)
        result = office.export(book_to_xlsx(book), ".xlsx", (target,), _name(title, target))
        if result.ok and target == "ods":                 # LibreOffice without a window writes no frozen panes
            result = replace(result, content=with_frozen_panes(result.content, book))
        return result
    return run


def _csv(source: Source, title: str) -> bytes:
    book = book_of(source)
    return model.csv_text(book, book.get("active", 0)).encode("utf-8")


def _missing_xlsx() -> str | None:
    from engine.assistant.artifacts.kinds.sheet_xlsx import missing_openpyxl
    return missing_openpyxl()


def _missing_office_xlsx() -> str | None:
    return _missing_xlsx() or office.missing_office()


EXPORTS = {
    "xlsx": Export("xlsx", office.MEDIA_TYPES["xlsx"], _xlsx, _missing_xlsx),
    "ods": Export("ods", office.MEDIA_TYPES["ods"], _through_office("ods"), _missing_office_xlsx),
    "pdf": Export("pdf", office.MEDIA_TYPES["pdf"], _through_office("pdf"), _missing_office_xlsx),
    "csv": text_export("csv", "text/csv; charset=utf-8",
                       _csv),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(book_of(source), ensure_ascii=False, indent=1).encode()),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title, standalone=True).encode("utf-8")),
}

KIND = Kind("spreadsheet", ENTRY, render, validate, EXPORTS,
            "sheets of cells and formulas (sheet.json or a .csv) edited in the page; xlsx, ods, pdf and csv exports",
            blank=blank)
