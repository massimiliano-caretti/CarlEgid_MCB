"""
The spreadsheet kind's charts in .xlsx files (openpyxl, only when installed; sheet_xlsx_extras.write_sheet calls them):
real Excel charts over the sheet's own cells, so Excel, LibreOffice (and the .ods / .pdf made from the .xlsx) redraw
them from the data and keep them linked to it.

  write_charts(target, charts)   each chart of sheet.json as an openpyxl chart at its cell: bar (columns), barh
                                 (horizontal bars), line, pie, area, scatter; the series names from the range's first
                                 row, the categories from its first column, stacked when asked; the series in the page's
                                 own colours (theme.LIGHT_COLOURS s1..s8, a pie's slices one each), the legend below
                                 as in the page (none for one series), both axes shown (openpyxl 3.1 leaves them to
                                 the reader, and Excel then hides them)
  read_charts(target)            the same back as sheet.json charts (as far as openpyxl reads a file's charts)
  print_layout(target, sheet)    the printed page (the .pdf export goes through it, and a print from Excel or
                                 LibreOffice): fitted to the paper's width (as many pages down as it takes), landscape
                                 when the cells and charts are wider than a portrait page, on one page when it is
                                 little more than one, else a page break before a chart that would be cut in two; the
                                 frozen rows / columns repeated on every page (as Google Sheets prints them)
"""

from __future__ import annotations

from engine.assistant.artifacts.kinds.sheet_extras import parse_range, range_text
from engine.assistant.artifacts.kinds.theme import LIGHT_COLOURS

PIXELS_PER_CM = 37.8
EMU_PER_PIXEL = 9525
DEFAULT_W, ROW_H = 104, 26                       # the page's column width and row height (sheet_view.js)
PORTRAIT = (700, 900)                            # an A4 / Letter page's printable box at 96 dpi, portrait
LANDSCAPE = (920, 640)                           # and landscape
SQUEEZE = 1.25                                   # a sheet up to 1.25 pages tall is fitted on one page
SERIES = 8
PALETTE = tuple(LIGHT_COLOURS[f"s{n}"].lstrip("#").upper() for n in range(1, SERIES + 1))
KINDS = {"BarChart": "bar", "LineChart": "line", "PieChart": "pie", "AreaChart": "area", "ScatterChart": "scatter"}


def _colour(series, index: int, kind: str) -> None:
    colour = PALETTE[index % SERIES]
    props = series.graphicalProperties
    if kind in ("line", "scatter"):
        props.line.solidFill = colour
        props.line.width = 28575                                  # 2.25 pt, the page's 2 px line
        if kind == "scatter":
            props.line.noFill = True                              # points only, as the page draws them
            series.marker.symbol = "circle"
            series.marker.size = 6
            series.marker.graphicalProperties.solidFill = colour
            series.marker.graphicalProperties.line.solidFill = colour
        else:
            series.marker.symbol = "circle"
            series.marker.size = 5
            series.marker.graphicalProperties.solidFill = colour
            series.marker.graphicalProperties.line.solidFill = colour
            series.smooth = False
    else:
        props.solidFill = colour
        props.line.solidFill = "FFFFFF"


def _pie_slices(series, count: int) -> None:
    from openpyxl.chart.marker import DataPoint

    for index in range(min(count, 255)):
        point = DataPoint(idx=index)
        point.graphicalProperties.solidFill = PALETTE[index % SERIES]
        point.graphicalProperties.line.solidFill = "FFFFFF"
        series.dPt.append(point)


def _title(text: str):
    """A chart title at 12 pt bold (openpyxl's plain title is 18 pt, far larger than the page's)."""
    from openpyxl.chart.text import RichText, Text
    from openpyxl.chart.title import Title
    from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties, RegularTextRun

    style = CharacterProperties(sz=1200, b=True)
    run = RegularTextRun(rPr=style, t=text)
    return Title(tx=Text(rich=RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=style), r=[run])])), overlay=False)


def _make(kind: str):
    from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, ScatterChart

    if kind in ("bar", "barh"):
        made = BarChart()
        made.type = "bar" if kind == "barh" else "col"
        made.gapWidth = 60
        return made
    if kind == "scatter":
        made = ScatterChart()
        made.style = 13
        return made
    return {"line": LineChart, "pie": PieChart, "area": AreaChart}[kind]()


def write_charts(target, charts: list[dict]) -> None:
    from openpyxl.chart import Reference, Series

    for chart in charts:
        box = parse_range(chart["range"])
        if not box or box[3] <= box[1] or box[2] <= box[0]:
            continue
        r1, c1, r2, c2 = box
        kind = chart["type"]
        made = _make(kind)
        if chart.get("title"):
            made.title = _title(chart["title"])
        made.width, made.height = round(chart["w"] / PIXELS_PER_CM, 2), round(chart["h"] / PIXELS_PER_CM, 2)
        categories = Reference(target, min_col=c1 + 1, min_row=r1 + 2, max_row=r2 + 1)
        only = set(chart.get("series") or [])
        drawn = [col for col in range(c1 + 2, c2 + 2) if not only or range_text((0, col - 1, 0, col - 1))[:-1] in only]
        if kind == "pie":
            drawn = drawn[:1]                                     # a pie draws its first series, as the page does
        for col in drawn:
            values = Reference(target, min_col=col, min_row=r1 + 1, max_row=r2 + 1)
            if kind == "scatter":
                made.series.append(Series(values, categories, title_from_data=True))
            else:
                made.add_data(values, titles_from_data=True)
        if kind != "scatter":
            made.set_categories(categories)
        for index, series in enumerate(made.series):
            if kind == "pie":
                _pie_slices(series, r2 - r1)
            else:
                _colour(series, index, kind)
        if chart.get("stacked") and kind in ("bar", "barh", "area"):
            made.grouping = "stacked"
            if kind != "area":
                made.overlap = 100
        if kind == "pie":
            made.legend.position = "b"
        elif len(made.series) > 1:
            made.legend.position = "b"
        else:
            made.legend = None
        if kind != "pie":
            made.x_axis.delete = False
            made.y_axis.delete = False
        target.add_chart(made, chart.get("at") or range_text((r1, c2 + 2, r1, c2 + 2)))


def _ref(part) -> tuple[int, int, int, int] | None:
    ref = getattr(getattr(part, "numRef", None), "f", None) or getattr(getattr(part, "strRef", None), "f", None)
    return parse_range(ref.rpartition("!")[2]) if ref else None


def _value_columns(chart) -> set[int]:
    return {box[1] for box in (_ref(series.yVal if series.yVal is not None else series.val) for series in chart.series)
            if box}


def _refs(chart) -> list[tuple[int, int, int, int]]:
    boxes = []
    for series in chart.series:
        for part in (series.val, series.cat, series.xVal, series.yVal):
            ref = getattr(getattr(part, "numRef", None), "f", None) or getattr(getattr(part, "strRef", None), "f", None)
            if ref:
                box = parse_range(ref.rpartition("!")[2])
                if box:
                    boxes.append(box)
        title = getattr(getattr(series.tx, "strRef", None), "f", None) if series.tx is not None else None
        if title and parse_range(title.rpartition("!")[2]):
            boxes.append(parse_range(title.rpartition("!")[2]))
    return boxes


def read_charts(target) -> list[dict]:
    found = []
    for chart in getattr(target, "_charts", ()):
        boxes, kind = _refs(chart), KINDS.get(type(chart).__name__)
        if not boxes or not kind:
            continue
        if kind == "bar" and getattr(chart, "type", "col") == "bar":
            kind = "barh"
        box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        size = getattr(chart.anchor, "ext", None)               # a one-cell anchor keeps the drawn size (EMU)
        w, h = ((round(size.cx / EMU_PER_PIXEL), round(size.cy / EMU_PER_PIXEL)) if size is not None and size.cx
                else (int(chart.width * PIXELS_PER_CM), int(chart.height * PIXELS_PER_CM)))
        item = {"type": kind, "range": range_text(box), "w": w, "h": h}
        start = getattr(getattr(chart.anchor, "_from", None), "col", None)
        if start is not None:
            item["at"] = range_text((chart.anchor._from.row, start, chart.anchor._from.row, start))
        title = chart.title
        texts = [run.t for paragraph in getattr(getattr(getattr(title, "tx", None), "rich", None), "p", []) or []
                 for run in (paragraph.r or [])] if title is not None and not isinstance(title, str) else [title or ""]
        if "".join(texts).strip():
            item["title"] = "".join(texts).strip()
        drawn = _value_columns(chart)
        if drawn and drawn != set(range(box[1] + 1, box[3] + 1)):
            item["series"] = [range_text((0, col, 0, col))[:-1] for col in sorted(drawn)]
        if getattr(chart, "grouping", None) == "stacked" and kind in ("bar", "barh", "area"):
            item["stacked"] = True
        found.append(item)
    return found


def _extent(sheet: dict) -> tuple[int, int]:
    """(width, height) in pixels of the cells in use and the charts, as the page lays them out."""
    rows = cols = 0
    for name in sheet.get("cells", {}):
        box = parse_range(name)
        if box:
            rows, cols = max(rows, box[0] + 1), max(cols, box[1] + 1)
    widths = sheet.get("colWidths", {})
    lefts = [0]
    for col in range(max(cols, 1) + 64):
        lefts.append(lefts[-1] + widths.get(range_text((0, col, 0, col))[:-1], DEFAULT_W))
    width, height = lefts[cols], rows * ROW_H
    for chart in sheet.get("charts", ()):
        at = parse_range(chart.get("at") or "") or (0, 0, 0, 0)
        width = max(width, lefts[min(at[1], len(lefts) - 1)] + chart["w"])
        height = max(height, at[0] * ROW_H + chart["h"])
    return width, height


def _chart_breaks(sheet: dict, usable: float) -> list[int]:
    """The rows a page should start at so that no chart is cut by a page's end (pages of `usable` pixels)."""
    starts, top = [], 0.0
    charts = sorted(((parse_range(chart.get("at") or "") or (0, 0, 0, 0))[0], chart["h"]) for chart in sheet.get("charts", ()))
    for row, height in charts:
        y = row * ROW_H
        while y >= top + usable:
            top += usable
        if y + height > top + usable and height < usable and row > 0 and (not starts or starts[-1] != row):
            starts.append(row)
            top = y
    return starts


def print_layout(target, sheet: dict) -> None:
    from openpyxl.worksheet.pagebreak import Break
    from openpyxl.worksheet.properties import PageSetupProperties

    width, height = _extent(sheet)
    landscape = width > PORTRAIT[0]
    page_w, page_h = LANDSCAPE if landscape else PORTRAIT
    scale = min(1.0, page_w / max(width, 1))
    if target.sheet_properties.pageSetUpPr is None:
        target.sheet_properties.pageSetUpPr = PageSetupProperties()
    target.sheet_properties.pageSetUpPr.fitToPage = True
    target.page_setup.fitToWidth = 1
    target.page_setup.orientation = "landscape" if landscape else "portrait"
    rows, cols = sheet.get("freeze", 0), sheet.get("freezeCols", 0)
    if height * scale <= page_h * SQUEEZE:
        target.page_setup.fitToHeight = 1
    else:
        target.page_setup.fitToHeight = 0
        for row in _chart_breaks(sheet, page_h / scale - rows * ROW_H):
            target.row_breaks.append(Break(id=row))
    if rows:
        target.print_title_rows = f"1:{rows}"
    if cols:
        target.print_title_cols = f"A:{range_text((0, cols - 1, 0, cols - 1))[:-1]}"
