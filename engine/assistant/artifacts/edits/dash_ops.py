"""
Edit operations of a dashboard (dashboard.json + its CSV files, kinds/dashboard.py) in the chart-line form of its
simple source (kinds/dashboard_hints.py).

  view(files, limit)    "Chart 1: bar x=mese y=vendite title=Vendite mensili", then each data file as rows under
                        column letters ("row | A | B"; row 1 = the header)
  apply(files, ops, cells)   {path: new text} or Problem
    add       text = a chart line ("line x=mese y=costi title=Costi"; types bar line area stacked scatter pie table
              kpi, options agg= sum avg count min max last, unit=, wide=yes, data= the file)
    replace   at = the chart's number, text = its new chart line
    delete    at = the chart's number
    title     text = the dashboard's title  (op rename)
    add_row   text = CSV line(s) added at the end of the data file (data = which, the first by default)
    delete_row  at = a row number of the data file (row 1 is the header)
    set / cells   "B3": the value of a data cell (cells {"B3": 1500}; a new column: its header in row 1)
"""

from __future__ import annotations

import csv
import io
import json
import re

from engine.assistant.artifacts.edits.common import Problem, label, number, text_of
from engine.assistant.artifacts.kinds import dashboard_hints as hints, lenient, sheet_model

ENTRY = "dashboard.json"
_CHART_HEAD = re.compile(r"^\s*(?:chart|grafico)\s*\d*\s*:\s*", re.I)
MAX_VIEW_ROWS = 60


def data_paths(files: dict[str, str]) -> list[str]:
    return sorted(path for path in files if path.lower().endswith(".csv"))


def _rows(text: str) -> list[list[str]]:
    return [row for row in csv.reader(io.StringIO(text or "")) if row]


def _csv(rows: list[list[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    width = max((len(row) for row in rows), default=0)
    for row in rows:
        writer.writerow(row + [""] * (width - len(row)))
    return out.getvalue()


def _spec(files: dict[str, str]) -> dict:
    try:
        value = json.loads(files.get(ENTRY) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {"charts": value} if isinstance(value, list) else {}


def chart_line(chart: dict, many_files: bool) -> str:
    kind = "stacked" if chart.get("stacked") and chart.get("type") == "bar" else chart.get("type", "bar")
    parts = [kind]
    if chart.get("x"):
        parts.append(f"x={chart['x']}")
    y = chart.get("y")
    if y:
        parts.append("y=" + (",".join(y) if isinstance(y, list) else str(y)))
    for key in ("agg", "unit"):
        if chart.get(key):
            parts.append(f"{key}={chart[key]}")
    if chart.get("trend"):
        parts.append("trend=yes")
    if chart.get("wide"):
        parts.append("wide=yes")
    if chart.get("source"):
        parts.append(f"source={chart['source']}")
    elif many_files and chart.get("data"):
        parts.append(f"data={chart['data']}")
    if chart.get("title"):
        parts.append(f"title={chart['title']}")
    return " ".join(parts)


def view(files: dict[str, str], limit: int = 6000) -> str:
    spec = _spec(files)
    paths = data_paths(files)
    charts = [chart for chart in spec.get("charts", []) if isinstance(chart, dict)]
    lines = [f"Title: {spec.get('title') or '(none)'}. {len(charts)} charts:"]
    lines += [f"Chart {at}: {chart_line(chart, len(paths) > 1)}" for at, chart in enumerate(charts, 1)]
    for path in paths:
        rows = _rows(files[path])
        width = max((len(row) for row in rows), default=0)
        lines.append(f"Data file {path} ({max(len(rows) - 1, 0)} rows under the header):")
        lines.append("row | " + " | ".join(sheet_model.col_name(index) for index in range(width)))
        shown = list(enumerate(rows, 1))
        if len(shown) > MAX_VIEW_ROWS:
            shown = shown[:MAX_VIEW_ROWS - 5] + [(None, None)] + shown[-5:]
        for at, row in shown:
            lines.append("... rows not shown ..." if at is None else f"{at} | " + " | ".join(row))
    out = "\n".join(lines)
    return out if len(out) <= limit else out[:limit] + "\n[...] (artifact_read for the rest)"


def _data_path(files: dict[str, str], item: dict, where: str) -> str:
    paths = data_paths(files)
    wanted = str(item.get("data") or item.get("file") or "").strip()
    if wanted:
        found = next((path for path in paths if path == wanted or path.rsplit("/", 1)[-1] == wanted), None)
        if found is None:
            raise Problem(f"{where}: there is no data file {wanted[:40]!r} ({', '.join(paths) or 'none'})")
        return found
    if not paths:
        raise Problem(f"{where}: the dashboard has no data file")
    return paths[0]


def _chart(text: str, files: dict[str, str], where: str) -> dict:
    line = _CHART_HEAD.sub("", text.strip().splitlines()[0] if text.strip() else "")
    data = {path: files[path] for path in data_paths(files)}
    chart = hints.chart_of(line, data) if line else None
    if not chart:
        raise Problem(f"{where}: write text like 'line x=mese y=costi title=Costi'")
    return chart


def _set(rows: list[list[str]], address: str, value, where: str) -> None:
    place = sheet_model.split_cell(str(address).replace("$", "").strip().upper())
    if place is None:
        raise Problem(f"{where}: {str(address)[:20]!r} is not a cell of the data (like B3; row 1 = the header)")
    row, col = place
    while len(rows) <= row:
        rows.append([])
    while len(rows[row]) <= col:
        rows[row].append("")
    text = "" if value is None else str(value).strip()
    found = lenient.number(text, None) if text else None
    if found is not None and not text.startswith("="):
        number_value = found[0]
        text = str(int(number_value)) if float(number_value).is_integer() else repr(float(number_value))
    rows[row][col] = text


def apply(files: dict[str, str], ops: list[dict], cells: dict | None = None) -> dict[str, str]:
    spec = _spec(files)
    charts = [chart for chart in spec.get("charts", []) if isinstance(chart, dict)]
    work = dict(files)
    tables = {path: _rows(work[path]) for path in data_paths(work)}
    touched: set[str] = set()
    slots: list[tuple[int | None, dict]] = list(enumerate(charts))
    for index, item in enumerate(ops, 1):
        where, name = label(index, item), item.get("op")
        if name in ("add", "chart") and not item.get("row"):
            work.update({path: _csv(rows) for path, rows in tables.items()})
            slots.append((None, _chart(text_of(item, "the chart line"), work, where)))
        elif name in ("replace", "delete", "set") and item.get("at") is not None and not re.search(
                r"[A-Za-z]", str(item.get("at")).replace("chart", "").replace("grafico", "")):
            n = number(item.get("at"))
            at = next((place for place, (orig, _) in enumerate(slots) if orig == (n or 0) - 1), None)
            if at is None:
                raise Problem(f"{where}: there is no chart {n} (the dashboard has {len(charts)})")
            if name == "delete":
                slots.pop(at)
            else:
                work.update({path: _csv(rows) for path, rows in tables.items()})
                slots[at] = (slots[at][0], _chart(text_of(item, "the chart line"), work, where))
        elif name == "set":
            path = _data_path(work, item, where)
            _set(tables[path], str(item.get("at")), item.get("text"), where)
            touched.add(path)
        elif name == "add_row" or (name == "add" and item.get("row")):
            path = _data_path(work, item, where)
            found, _ = lenient.rows(text_of(item, "the row as CSV"))
            for row in found:
                width = len(tables[path][0]) if tables[path] else len(row)
                tables[path].append([str(value).strip() for value in row][:max(width, len(row))])
            touched.add(path)
        elif name == "delete_row":
            path = _data_path(work, item, where)
            for n in sorted({number(part) for part in str(item.get("at")).replace(";", ",").split(",")} - {None},
                            reverse=True):
                if n <= 1 or n > len(tables[path]):
                    raise Problem(f"{where}: row {n} is not a data row (2-{len(tables[path])}; row 1 is the header)")
                tables[path].pop(n - 1)
            touched.add(path)
        elif name == "rename":
            spec["title"] = " ".join(text_of(item, "the title").split())[:200]
        else:
            raise Problem(f"{where}: a dashboard takes add (a chart line), replace, delete, rename, add_row, "
                          f"delete_row, set / cells")
    for name, value in (cells or {}).items():        # after the ops, as on a sheet
        path = _data_path(work, {}, f"cells {str(name)[:20]}")
        _set(tables[path], name, value, f"cells {str(name)[:20]}")
        touched.add(path)
    out = {path: _csv(tables[path]) for path in touched}
    spec["charts"] = [chart for _, chart in slots]
    if not spec["charts"]:
        raise Problem("a dashboard keeps at least one chart")
    out[ENTRY] = json.dumps(spec, ensure_ascii=False, indent=2)
    return out
