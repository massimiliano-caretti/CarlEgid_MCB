"""
The parts of a spreadsheet's sheet besides its cells (sheet_model.py keeps the cells): checked and cleaned, anything
unknown or out of its limits dropped, a near miss (a lower-case range, an Italian chart type) repaired.

  freeze         rows kept in sight at the top (0..1000; true = 1); freezeCols the columns at the left (0..100)
  merges         ["A1:B2", ...] merged blocks (no overlap; the top-left cell holds the content)
  hiddenRows     [3, 4] row numbers; hiddenCols ["C"]; rowHeights {"5": 52} (pixels, 12..400)
  cf             conditional formats [{range, type, value, value2, text, n, color, fill, colors}] (type: gt lt ge le
                 eq ne between text top bottom scale bar); color / fill "#rrggbb"; colors 2 or 3 for a scale, 1 for a bar
  validation     [{range, type: list, values: [...] | source: "A1:A5" | "Lists!A1:A5", strict}] or {range, type:
                 checkbox}: a dropdown or a check box in each cell of the range
  charts         [{type: bar (vertical columns) barh (horizontal bars) line pie area scatter, range: "A1:C7", series
                 ["C"] optional (only these columns are drawn: names in A, values in C), (first row: series names,
                 first column: the categories), title, at: "E2" (the top-left cell), w, h (pixels), stacked}]
  filter         {range: "A1:D50", hide: {"B": ["value", ...]}}: the rows whose B value is listed are hidden

  clean_extras(sheet)   {key: cleaned value} of the keys present and valid
  CELL_STYLE            the cell keys of a style (sheet_model.clean_cell keeps them): c, bg, wrap, bd, i, u, note
  clean_style(cell)     {key: value} of a cell's valid style keys
"""

from __future__ import annotations

import re

MAX_RULES = 100
MAX_CHARTS = 20
MAX_MERGES = 2_000
MAX_HIDDEN = 20_000
MAX_NOTE = 2_000
MAX_LIST = 500
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
RANGE = re.compile(r"^([A-Z]{1,2})([1-9][0-9]{0,6})(?::([A-Z]{1,2})([1-9][0-9]{0,6}))?$")
SOURCE = re.compile(r"^(?:('(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_. ]*)!)?(\$?[A-Za-z]{1,2}\$?[0-9]{1,7}(?::\$?[A-Za-z]{1,2}\$?[0-9]{1,7})?)$")
CF_TYPES = ("gt", "lt", "ge", "le", "eq", "ne", "between", "text", "top", "bottom", "scale", "bar")
CF_SYNONYMS = {">": "gt", "<": "lt", ">=": "ge", "<=": "le", "=": "eq", "<>": "ne", "greater": "gt", "less": "lt",
               "equal": "eq", "contains": "text", "color_scale": "scale", "colorscale": "scale", "data_bar": "bar",
               "databar": "bar", "maggiore": "gt", "minore": "lt", "uguale": "eq", "tra": "between", "contiene": "text"}
CHART_TYPES = ("bar", "barh", "line", "pie", "area", "scatter")
CHART_SYNONYMS = {"column": "bar", "barre": "bar", "colonne": "bar", "istogramma": "bar", "hbar": "barh",
                  "horizontal": "barh", "horizontal_bar": "barh", "bar_horizontal": "barh", "orizzontale": "barh",
                  "barre orizzontali": "barh", "linee": "line",
                  "linea": "line", "torta": "pie", "aree": "area", "punti": "scatter", "dispersione": "scatter",
                  "xy": "scatter"}
SIDES = "trbl"
CELL_STYLE = ("c", "bg", "wrap", "bd", "i", "u", "note")


def _letters(index: int) -> str:
    name, index = "", index + 1
    while index > 0:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _col(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - 64)
    return index - 1


def parse_range(text) -> tuple[int, int, int, int] | None:
    """(r1, c1, r2, c2) from 0 of "A1" or "B2:C9" (ordered), None otherwise."""
    found = RANGE.match(str(text or "").strip().replace("$", "").upper())
    if not found:
        return None
    r1, c1 = int(found.group(2)) - 1, _col(found.group(1))
    r2, c2 = (int(found.group(4)) - 1, _col(found.group(3))) if found.group(3) else (r1, c1)
    if max(r1, r2) >= 100_000 or max(c1, c2) >= 702:
        return None
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def range_text(box: tuple[int, int, int, int]) -> str:
    r1, c1, r2, c2 = box
    start = f"{_letters(c1)}{r1 + 1}"
    return start if (r1, c1) == (r2, c2) else f"{start}:{_letters(c2)}{r2 + 1}"


def _clean_range(text) -> str | None:
    box = parse_range(text)
    return range_text(box) if box else None


def _color(value) -> str | None:
    return value.lower() if isinstance(value, str) and COLOR.match(value) else None


def _number_or_text(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    return str(value)[:200]


def clean_style(cell: dict) -> dict:
    style: dict = {}
    for key in ("c", "bg"):
        if _color(cell.get(key)):
            style[key] = _color(cell[key])
    for key in ("wrap", "i", "u"):
        if cell.get(key) is True:
            style[key] = True
    sides = cell.get("bd")
    if sides is True or sides == "all":
        sides = SIDES
    if isinstance(sides, str):
        kept = "".join(side for side in SIDES if side in sides.lower())
        if kept:
            style["bd"] = kept
    if isinstance(cell.get("note"), str) and cell["note"].strip():
        style["note"] = cell["note"].strip()[:MAX_NOTE]
    return style


def _rule(rule) -> dict | None:
    if not isinstance(rule, dict):
        return None
    kind = str(rule.get("type", "")).strip().lower()
    kind = CF_SYNONYMS.get(kind, kind)
    where = _clean_range(rule.get("range"))
    if kind not in CF_TYPES or not where:
        return None
    out: dict = {"range": where, "type": kind}
    if kind in ("gt", "lt", "ge", "le", "eq", "ne", "between"):
        value = _number_or_text(rule.get("value"))
        if value is None:
            return None
        out["value"] = value
        if kind == "between":
            other = _number_or_text(rule.get("value2"))
            if other is None:
                return None
            out["value2"] = other
    elif kind == "text":
        text = rule.get("text", rule.get("value"))
        if not isinstance(text, (str, int, float)) or isinstance(text, bool) or str(text) == "":
            return None
        out["text"] = str(text)[:200]
    elif kind in ("top", "bottom"):
        count = rule.get("n", 10)
        out["n"] = int(count) if isinstance(count, (int, float)) and not isinstance(count, bool) and 1 <= count <= 1000 else 10
    if kind == "scale":
        colors = [_color(value) for value in rule.get("colors", ())] if isinstance(rule.get("colors"), list) else []
        colors = [value for value in colors if value]
        out["colors"] = colors if len(colors) in (2, 3) else ["#f8d7c4", "#ae5630"]
    elif kind == "bar":
        out["color"] = _color(rule.get("color")) or "#d9825b"
    else:
        for key in ("color", "fill"):
            if _color(rule.get(key)):
                out[key] = _color(rule[key])
        if rule.get("b") is True:
            out["b"] = True
        if "color" not in out and "fill" not in out and "b" not in out:
            out["fill"] = "#fbe3d6"
    return out


def _validation(rule) -> dict | None:
    if not isinstance(rule, dict):
        return None
    kind = str(rule.get("type", "list")).strip().lower()
    kind = {"dropdown": "list", "elenco": "list", "casella": "checkbox", "check": "checkbox"}.get(kind, kind)
    where = _clean_range(rule.get("range"))
    if not where or kind not in ("list", "checkbox"):
        return None
    if kind == "checkbox":
        return {"range": where, "type": "checkbox"}
    out: dict = {"range": where, "type": "list"}
    values = rule.get("values")
    if isinstance(values, str):
        values = [part.strip() for part in re.split(r"[,;]", values)]
    if isinstance(values, list):
        kept = [str(value)[:200] for value in values if isinstance(value, (str, int, float)) and not isinstance(value, bool)
                and str(value).strip()]
        if kept:
            out["values"] = list(dict.fromkeys(kept))[:MAX_LIST]
    source = str(rule.get("source") or "").strip()
    if "values" not in out:
        found = SOURCE.match(source.lstrip("="))
        if not found:
            return None
        out["source"] = (found.group(1) + "!" if found.group(1) else "") + found.group(2).replace("$", "").upper()
    if rule.get("strict") is False:
        out["strict"] = False
    return out


def _chart(chart) -> dict | None:
    if not isinstance(chart, dict):
        return None
    kind = str(chart.get("type", "bar")).strip().lower()
    kind = CHART_SYNONYMS.get(kind, kind)
    where = _clean_range(chart.get("range"))
    if kind not in CHART_TYPES or not where:
        return None
    out: dict = {"type": kind, "range": where}
    if isinstance(chart.get("title"), str) and chart["title"].strip():
        out["title"] = chart["title"].strip()[:200]
    box = parse_range(chart.get("at"))
    if box:
        out["at"] = range_text(box[:2] * 2)
    for key, low, high, default in (("w", 160, 2000, 480), ("h", 120, 1400, 300)):
        value = chart.get(key)
        out[key] = int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high else default
    if chart.get("stacked") is True and kind in ("bar", "barh", "area"):
        out["stacked"] = True
    series = chart_series(chart.get("series"), parse_range(where))
    if series:
        out["series"] = series
    return out


def chart_series(value, box) -> list[str]:
    """The columns a chart draws when not every one of its range (letters after the range's first column, in order):
    a chart of names in A and values in C ranges A1:C9 with series ["C"]; [] = every column."""
    if not box or not isinstance(value, (list, str)):
        return []
    letters = value.split(",") if isinstance(value, str) else value
    wanted = {str(item).strip().upper() for item in letters if isinstance(item, str)}
    return [_letters(col) for col in range(box[1] + 1, box[3] + 1) if _letters(col) in wanted]


def _merges(values) -> list[str]:
    kept, taken = [], set()
    for text in values[:MAX_MERGES] if isinstance(values, list) else ():
        box = parse_range(text)
        if not box or box[:2] == box[2:]:
            continue
        cells = {(r, c) for r in range(box[0], box[2] + 1) for c in range(box[1], box[3] + 1)} if \
            (box[2] - box[0] + 1) * (box[3] - box[1] + 1) <= 10_000 else None
        if cells is None or cells & taken:
            continue
        taken |= cells
        kept.append(range_text(box))
    return kept


def _filter(value) -> dict | None:
    if not isinstance(value, dict) or not _clean_range(value.get("range")):
        return None
    out: dict = {"range": _clean_range(value["range"])}
    hide = value.get("hide")
    if isinstance(hide, dict):
        kept = {}
        for letters, values in hide.items():
            if re.match(r"^[A-Z]{1,2}$", str(letters)) and isinstance(values, list):
                listed = [str(item)[:200] for item in values[:MAX_LIST] if isinstance(item, (str, int, float))]
                if listed:
                    kept[str(letters)] = listed
        if kept:
            out["hide"] = kept
    return out


def clean_extras(sheet: dict) -> dict:
    out: dict = {}
    freeze = sheet.get("freeze")
    freeze = 1 if freeze is True else freeze
    if isinstance(freeze, int) and not isinstance(freeze, bool) and 0 < freeze <= 1000:
        out["freeze"] = freeze
    cols = sheet.get("freezeCols")
    if isinstance(cols, int) and not isinstance(cols, bool) and 0 < cols <= 100:
        out["freezeCols"] = cols
    merges = _merges(sheet.get("merges"))
    if merges:
        out["merges"] = merges
    rows = sheet.get("hiddenRows")
    if isinstance(rows, list):
        kept = sorted({row for row in rows[:MAX_HIDDEN] if isinstance(row, int) and not isinstance(row, bool)
                       and 1 <= row <= 100_000})
        if kept:
            out["hiddenRows"] = kept
    hidden = sheet.get("hiddenCols")
    if isinstance(hidden, list):
        kept_cols = sorted({str(col).upper() for col in hidden[:702] if re.match(r"^[A-Za-z]{1,2}$", str(col))},
                           key=lambda letters: (len(letters), letters))
        if kept_cols:
            out["hiddenCols"] = kept_cols
    heights = sheet.get("rowHeights")
    if isinstance(heights, dict):
        kept_heights = {str(int(row)): int(height) for row, height in list(heights.items())[:MAX_HIDDEN]
                        if str(row).isdigit() and 1 <= int(row) <= 100_000 and isinstance(height, (int, float))
                        and not isinstance(height, bool) and 12 <= height <= 400}
        if kept_heights:
            out["rowHeights"] = kept_heights
    for key, clean, limit in (("cf", _rule, MAX_RULES), ("validation", _validation, MAX_RULES),
                              ("charts", _chart, MAX_CHARTS)):
        values = sheet.get(key)
        if isinstance(values, dict):
            values = [values]
        kept_rules = [found for found in (clean(item) for item in (values or [])[:limit * 2]) if found][:limit] \
            if isinstance(values, list) else []
        if kept_rules:
            out[key] = kept_rules
    found_filter = _filter(sheet.get("filter"))
    if found_filter:
        out["filter"] = found_filter
    return out
