"""
The spreadsheet kind's styles and sheet parts in .xlsx files (openpyxl, only when installed; sheet_xlsx.py calls these).

  write_style(place, cell)            font (bold, italic, underline, colour), fill, alignment and wrap, borders, the note
                                      as a comment
  read_style(place)                   the same back, as sheet.json cell keys
  write_sheet(target, sheet)          merges, hidden rows / columns, row heights, frozen rows and columns, conditional
                                      formats (cellIs, a SEARCH formula for "text", top10, colour scale, data bar),
                                      validation (a list, a range, a check box = the list TRUE,FALSE), charts (openpyxl's
                                      bar / line / pie / area / scatter at their cell), the filter (its hidden rows too)
  read_sheet(target)                  the same back (charts as far as openpyxl reads them)
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.kinds.sheet_extras import clean_extras, parse_range, range_text

THIN = "thin"
CF_OPERATORS = {"gt": "greaterThan", "lt": "lessThan", "ge": "greaterThanOrEqual", "le": "lessThanOrEqual",
                "eq": "equal", "ne": "notEqual", "between": "between"}
PIXELS_PER_CM = 37.8
POINTS_PER_PIXEL = 0.75
CHECKBOX_LIST = '"TRUE,FALSE"'
_SEARCH = re.compile(r'SEARCH\("((?:[^"]|"")*)"', re.IGNORECASE)


def _argb(color: str) -> str:
    return "FF" + color.lstrip("#").upper()


def _hex(color) -> str | None:
    value = getattr(color, "rgb", None)
    if isinstance(value, str) and re.fullmatch(r"[0-9A-Fa-f]{8}", value) and value.upper() != "00000000":
        return "#" + value[2:].lower()
    return None


def write_style(place, cell: dict) -> None:
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    if cell.get("b") or cell.get("i") or cell.get("u") or cell.get("c"):
        place.font = Font(bold=bool(cell.get("b")), italic=bool(cell.get("i")), underline="single" if cell.get("u") else None,
                          color=_argb(cell["c"]) if cell.get("c") else None)
    if cell.get("bg"):
        place.fill = PatternFill("solid", start_color=_argb(cell["bg"]), end_color=_argb(cell["bg"]))
    if cell.get("align") or cell.get("wrap"):
        place.alignment = Alignment(horizontal=cell.get("align"), wrap_text=bool(cell.get("wrap")) or None,
                                    vertical="top" if cell.get("wrap") else None)
    sides = cell.get("bd", "")
    if sides:
        line = Side(style=THIN, color="FF5A5348")
        place.border = Border(top=line if "t" in sides else None, right=line if "r" in sides else None,
                              bottom=line if "b" in sides else None, left=line if "l" in sides else None)
    if cell.get("note"):
        place.comment = Comment(cell["note"], "CarlEgid", width=240, height=110)


def read_style(place) -> dict:
    cell: dict = {}
    font = place.font
    if font is not None:
        if font.b:
            cell["b"] = True
        if font.i:
            cell["i"] = True
        if font.u:
            cell["u"] = True
        color = _hex(font.color) if font.color is not None else None
        if color and color != "#000000":
            cell["c"] = color
    fill = place.fill
    if fill is not None and fill.fill_type == "solid":
        color = _hex(fill.start_color) or _hex(fill.fgColor)
        if color:
            cell["bg"] = color
    if place.alignment is not None and place.alignment.wrap_text:
        cell["wrap"] = True
    border = place.border
    if border is not None:
        sides = "".join(side[0] for side in ("top", "right", "bottom", "left")
                        if getattr(border, side) is not None and getattr(border, side).style)
        if sides:
            cell["bd"] = sides
    if place.comment is not None and place.comment.text:
        cell["note"] = place.comment.text.strip()
    return cell


# ----- writing a sheet's parts -----------------------------------------------------------------------------------

def _quoted(value) -> str:
    return str(value) if isinstance(value, (int, float)) else '"' + str(value).replace('"', '""') + '"'


def _cf(target, rules: list[dict]) -> None:
    from openpyxl.formatting.rule import (CellIsRule, ColorScaleRule, DataBarRule, FormulaRule, Rule)
    from openpyxl.styles import Font, PatternFill
    from openpyxl.styles.differential import DifferentialStyle

    for rule in rules:
        kind, where = rule["type"], rule["range"]
        fill = PatternFill("solid", start_color=_argb(rule["fill"]), end_color=_argb(rule["fill"])) if rule.get("fill") else None
        font = Font(color=_argb(rule["color"]) if rule.get("color") else None, bold=True if rule.get("b") else None) \
            if rule.get("color") or rule.get("b") else None
        if kind in CF_OPERATORS:
            values = [_quoted(rule["value"])] + ([_quoted(rule["value2"])] if kind == "between" else [])
            made = CellIsRule(operator=CF_OPERATORS[kind], formula=values, fill=fill, font=font)
        elif kind == "text":
            top_left = where.split(":")[0]
            made = FormulaRule(formula=[f'NOT(ISERROR(SEARCH({_quoted(rule["text"])},{top_left})))'], fill=fill, font=font)
        elif kind in ("top", "bottom"):
            made = Rule(type="top10", rank=rule["n"], bottom=kind == "bottom" or None,
                        dxf=DifferentialStyle(fill=fill, font=font))
        elif kind == "scale":
            colors = [color.lstrip("#").upper() for color in rule["colors"]]
            if len(colors) == 3:
                made = ColorScaleRule(start_type="min", start_color=colors[0], mid_type="percentile", mid_value=50,
                                      mid_color=colors[1], end_type="max", end_color=colors[2])
            else:
                made = ColorScaleRule(start_type="min", start_color=colors[0], end_type="max", end_color=colors[1])
        else:
            made = DataBarRule(start_type="min", end_type="max", color=rule["color"].lstrip("#").upper())
        target.conditional_formatting.add(where, made)


def _validation(target, rules: list[dict]) -> None:
    from openpyxl.worksheet.datavalidation import DataValidation

    for rule in rules:
        if rule["type"] == "checkbox":
            formula = CHECKBOX_LIST
        elif rule.get("values"):
            formula = '"' + ",".join(value.replace('"', "") for value in rule["values"]) + '"'
            if len(formula) > 255:                         # Excel's limit of a literal list
                continue
        else:
            sheet, _, cells = rule["source"].rpartition("!")
            box = parse_range(cells)
            if not box:
                continue
            absolute = re.sub(r"([A-Z]+)(\d+)", r"$\1$\2", range_text(box))
            formula = (sheet + "!" if sheet else "") + absolute
        check = DataValidation(type="list", formula1=formula, allow_blank=True,
                               showErrorMessage=rule.get("strict", True))
        check.add(rule["range"])
        target.add_data_validation(check)


def _charts(target, charts: list[dict]) -> None:
    from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference, ScatterChart, Series

    makers = {"bar": BarChart, "line": LineChart, "pie": PieChart, "area": AreaChart, "scatter": ScatterChart}
    for chart in charts:
        box = parse_range(chart["range"])
        if not box or box[3] <= box[1] or box[2] <= box[0]:
            continue
        r1, c1, r2, c2 = box
        made = makers[chart["type"]]()
        if chart.get("title"):
            made.title = chart["title"]
        made.width, made.height = round(chart["w"] / PIXELS_PER_CM, 2), round(chart["h"] / PIXELS_PER_CM, 2)
        categories = Reference(target, min_col=c1 + 1, min_row=r1 + 2, max_row=r2 + 1)
        only = set(chart.get("series") or [])
        drawn = [col for col in range(c1 + 2, c2 + 2) if not only or range_text((0, col - 1, 0, col - 1))[:-1] in only]
        if chart["type"] == "scatter":
            for col in drawn:
                values = Reference(target, min_col=col, min_row=r1 + 1, max_row=r2 + 1)
                made.series.append(Series(values, categories, title_from_data=True))
        elif only:
            for col in drawn:
                made.add_data(Reference(target, min_col=col, min_row=r1 + 1, max_row=r2 + 1), titles_from_data=True)
        else:
            made.add_data(Reference(target, min_col=c1 + 2, min_row=r1 + 1, max_col=c2 + 1, max_row=r2 + 1),
                          titles_from_data=True)
            made.set_categories(categories)
            if chart.get("stacked"):
                made.grouping = "stacked"
                made.overlap = 100
        target.add_chart(made, chart.get("at") or range_text((r1, c2 + 2, r1, c2 + 2)))


def _filter(target, found: dict, sheet: dict) -> None:
    box = parse_range(found["range"])
    target.auto_filter.ref = found["range"]
    hidden = found.get("hide") or {}
    for letters, values in hidden.items():
        col = parse_range(letters + "1")[1]
        if not box[1] <= col <= box[3]:
            continue
        shown = set()
        for row in range(box[0] + 1, box[2] + 1):
            cell = sheet["cells"].get(f"{letters}{row + 1}") or {}
            value = "" if cell.get("v") is None else str(cell.get("v"))
            if value in values:
                target.row_dimensions[row + 1].hidden = True
            else:
                shown.add(value)
        target.auto_filter.add_filter_column(col - box[1], sorted(shown))


def write_sheet(target, sheet: dict) -> None:
    for merged in sheet.get("merges", ()):
        target.merge_cells(merged)
    for row in sheet.get("hiddenRows", ()):
        target.row_dimensions[row].hidden = True
    for letters in sheet.get("hiddenCols", ()):
        target.column_dimensions[letters].hidden = True
    for row, height in sheet.get("rowHeights", {}).items():
        target.row_dimensions[int(row)].height = round(height * POINTS_PER_PIXEL, 1)
    rows, cols = sheet.get("freeze", 0), sheet.get("freezeCols", 0)
    if rows or cols:
        target.freeze_panes = range_text((rows, cols, rows, cols))
    if sheet.get("cf"):
        _cf(target, sheet["cf"])
    if sheet.get("validation"):
        _validation(target, sheet["validation"])
    if sheet.get("charts"):
        _charts(target, sheet["charts"])
    if sheet.get("filter"):
        _filter(target, sheet["filter"], sheet)


# ----- reading them back -----------------------------------------------------------------------------------------

def _value_of(text: str):
    text = str(text)
    if text.startswith('"') and text.endswith('"'):
        return text[1:-1].replace('""', '"')
    try:
        number = float(text)
    except ValueError:
        return text
    return int(number) if number.is_integer() else number


def _rule_back(where: str, rule) -> dict | None:
    dxf = rule.dxf
    style: dict = {}
    if dxf is not None and dxf.fill is not None:
        color = _hex(dxf.fill.start_color) or _hex(dxf.fill.fgColor) or _hex(dxf.fill.bgColor)
        if color:
            style["fill"] = color
    if dxf is not None and dxf.font is not None:
        if _hex(dxf.font.color):
            style["color"] = _hex(dxf.font.color)
        if dxf.font.b:
            style["b"] = True
    reverse = {value: key for key, value in CF_OPERATORS.items()}
    if rule.type == "cellIs" and rule.operator in reverse and rule.formula:
        out = {"range": where, "type": reverse[rule.operator], "value": _value_of(rule.formula[0]), **style}
        if out["type"] == "between" and len(rule.formula) > 1:
            out["value2"] = _value_of(rule.formula[1])
        return out
    if rule.type in ("expression", "containsText"):
        found = _SEARCH.search(" ".join(rule.formula or ())) if rule.formula else None
        text = rule.text or (found.group(1).replace('""', '"') if found else None)
        return {"range": where, "type": "text", "text": text, **style} if text else None
    if rule.type == "top10":
        return {"range": where, "type": "bottom" if rule.bottom else "top", "n": rule.rank or 10, **style}
    if rule.type == "colorScale" and rule.colorScale is not None:
        return {"range": where, "type": "scale", "colors": [_hex(color) for color in rule.colorScale.color]}
    if rule.type == "dataBar" and rule.dataBar is not None:
        return {"range": where, "type": "bar", "color": _hex(rule.dataBar.color) or "#d9825b"}
    return None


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


def _charts_back(target) -> list[dict]:
    kinds = {"BarChart": "bar", "LineChart": "line", "PieChart": "pie", "AreaChart": "area", "ScatterChart": "scatter"}
    found = []
    for chart in getattr(target, "_charts", ()):
        boxes, kind = _refs(chart), kinds.get(type(chart).__name__)
        if not boxes or not kind:
            continue
        box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        item = {"type": kind, "range": range_text(box), "w": int(chart.width * PIXELS_PER_CM),
                "h": int(chart.height * PIXELS_PER_CM)}
        start = getattr(getattr(chart.anchor, "_from", None), "col", None)
        if start is not None:
            item["at"] = range_text((chart.anchor._from.row, start, chart.anchor._from.row, start))
        title = chart.title
        texts = [run.t for paragraph in getattr(getattr(getattr(title, "tx", None), "rich", None), "p", []) or []
                 for run in (paragraph.r or [])] if title is not None and not isinstance(title, str) else [title or ""]
        if "".join(texts).strip():
            item["title"] = "".join(texts).strip()
        found.append(item)
    return found


def read_sheet(target) -> dict:
    sheet: dict = {}
    merges = [str(merged) for merged in target.merged_cells.ranges]
    if merges:
        sheet["merges"] = merges
    sheet["hiddenRows"] = [row for row, dimension in target.row_dimensions.items() if dimension.hidden]
    sheet["hiddenCols"] = [letters for letters, dimension in target.column_dimensions.items() if dimension.hidden]
    sheet["rowHeights"] = {str(row): round(dimension.height / POINTS_PER_PIXEL) for row, dimension
                           in target.row_dimensions.items() if dimension.height and not dimension.hidden}
    if target.freeze_panes:
        box = parse_range(target.freeze_panes)
        if box:
            sheet["freeze"], sheet["freezeCols"] = box[0], box[1]
    rules = []
    for formatting in target.conditional_formatting:
        for where in str(formatting.sqref).split():
            rules.extend(found for found in (_rule_back(where, rule) for rule in formatting.rules) if found)
    sheet["cf"] = rules
    checks = []
    for check in target.data_validations.dataValidation:
        formula = str(check.formula1 or "")
        for where in str(check.sqref).split():
            if formula.upper() == CHECKBOX_LIST:
                checks.append({"range": where, "type": "checkbox"})
            elif formula.startswith('"'):
                checks.append({"range": where, "type": "list", "values": formula.strip('"').split(",")})
            elif formula:
                checks.append({"range": where, "type": "list", "source": formula.replace("$", "")})
    sheet["validation"] = checks
    sheet["charts"] = _charts_back(target)
    if target.auto_filter.ref:
        sheet["filter"] = {"range": target.auto_filter.ref}
    return clean_extras(sheet)
