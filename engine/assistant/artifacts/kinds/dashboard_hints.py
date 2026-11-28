"""
The dashboard's ("Data") simple sources, read forgivingly so a small local model gets a dashboard right:

  data.csv (any .csv)    CSV with , ; tab or | separators, decimal commas, € and %, fenced or not: rewritten as plain
                         CSV (comma separated, numbers with a dot) so the charts read it
  chart lines            "chart: line x=month y=revenue,cost title=Monthly revenue data=sales.csv", one per chart,
                         in dashboard.txt, in dashboard.json instead of JSON (with the CSV itself under them: it
                         becomes data.csv), or at the top of a CSV ("# chart: ...");
                         types bar line area stacked scatter pie table kpi (also barre, linee, aree, impilate,
                         torta, tabella, punti, istogramma, indicatore); options x y title data wide agg (sum avg
                         count min max last) source trend unit
  source lines           "source: tasks connector=todoist operation=list_tasks filter=today" (the other options are
                         the call's args; path= the list inside the answer) -> sources
  filter lines           "filter: date column=due" / "filter: category column=project" -> filters
  dashboard.json         JSON, also fenced, with comments or trailing commas, or a bare list of charts
  nothing but a CSV      a bar chart of its number columns by its first text column (a table when it has none)
Columns are matched without regard to case and spaces; a chart's missing data file is the only CSV there is.

  normalize(source)      (the source as the dashboard kind reads it, {path: new bytes or None (removed)}, problems)
"""

from __future__ import annotations

import csv
import io
import json
import re

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.base import Source, text_of

ENTRY = "dashboard.json"
HINTS = "dashboard.txt"
TYPES = {"bar": "bar", "bars": "bar", "barre": "bar", "istogramma": "bar", "column": "bar", "colonne": "bar",
         "line": "line", "lines": "line", "linea": "line", "linee": "line", "scatter": "scatter", "punti": "scatter",
         "pie": "pie", "torta": "pie", "table": "table", "tabella": "table", "area": "area", "aree": "area",
         "stacked": "stacked", "impilate": "stacked", "impilato": "stacked", "kpi": "kpi", "indicatore": "kpi",
         "trend": "scatter"}
AGG_WORDS = {"sum": "sum", "somma": "sum", "totale": "sum", "total": "sum", "avg": "avg", "media": "avg",
             "mean": "avg", "average": "avg", "count": "count", "conta": "count", "conteggio": "count", "min": "min",
             "max": "max", "last": "last", "ultimo": "last"}
_SOURCE = re.compile(r"^\s*#?\s*(?:source|fonte)\s*:\s*(.*)$", re.I)
_FILTER = re.compile(r"^\s*#?\s*(?:filter|filtro)\s*:\s*(.*)$", re.I)
SOURCE_KEYS = ("connector", "operation", "op", "path", "id", "name")
_HINT = re.compile(r"^\s*#?\s*(?:chart|grafico)\s*:\s*(.*)$", re.I)
_OPTION = re.compile(r"(\w+)\s*=\s*(\"[^\"]*\"|'[^']*'|.*?)(?=\s+\w+\s*=|$)")


def _clean_csv(text: str) -> tuple[str, list[str]]:
    """(plain CSV, the chart lines found at its top)."""
    body = lenient.strip_fences(text)
    hints, kept = [], []
    for line in body.splitlines():
        found = _HINT.match(line)
        if found and not kept:
            hints.append(found.group(1))
        elif line.strip():
            kept.append(line)
    table, separator = lenient.rows("\n".join(kept))
    comma = lenient.decimal_comma("\n".join(kept), separator)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for index, row in enumerate(table):
        if index == 0:
            writer.writerow(row)
            continue
        cells = []
        for cell in row:
            number = lenient.number(cell, comma)
            cells.append(f"{number[0]:.12g}" if number is not None else cell)
        writer.writerow(cells)
    return out.getvalue(), hints


def _header(text: str) -> list[str]:
    first = text.split("\n", 1)[0]
    return next(csv.reader(io.StringIO(first)), []) if first else []


def _column(name: str, header: list[str]) -> str | None:
    key = "".join(str(name).lower().split())
    return next((column for column in header if "".join(column.lower().split()) == key), None)


def _numeric(text: str, column: str) -> bool:
    values = [row.get(column, "") for row in csv.DictReader(io.StringIO(text))]
    values = [value for value in values if value.strip()]
    return bool(values) and all(lenient.number(value) is not None for value in values)


def chart_of(line: str, data: dict[str, str]) -> dict | None:
    words = line.strip().split(None, 1)
    if not words:
        return None
    kind = TYPES.get(words[0].lower())
    rest = words[1] if len(words) > 1 else ""
    if kind is None:
        kind, rest = "bar", line
    options = {key.lower(): value.strip().strip("\"'") for key, value in _OPTION.findall(rest)}
    path = options.get("data") or options.get("file") or next(iter(data), "")
    if path not in data:
        path = next((name for name in data if name.rsplit("/", 1)[-1] == path), next(iter(data), ""))
    source = options.get("source") or options.get("fonte")
    chart: dict = {"type": "bar" if kind == "stacked" else kind}
    if kind == "stacked":
        chart["stacked"] = True
    if source:
        chart["source"] = source
    else:
        chart["data"] = path
    if words[0].lower() == "trend" or options.get("trend", "").lower() in ("1", "true", "yes", "si", "sì"):
        chart["trend"] = True
    if AGG_WORDS.get(options.get("agg", "").lower()):
        chart["agg"] = AGG_WORDS[options["agg"].lower()]
    if options.get("unit"):
        chart["unit"] = options["unit"]
    if options.get("title"):
        chart["title"] = options["title"]
    if source:                                          # columns of a connector's answer: as written
        if options.get("x"):
            chart["x"] = options["x"]
        ys = [name.strip() for name in re.split(r"[,;+]", options.get("y", "")) if name.strip()]
        if ys:
            chart["y"] = ys if len(ys) > 1 else ys[0]
        return chart
    header = _header(data.get(path, ""))
    x = _column(options.get("x", ""), header) or next((column for column in header
                                                       if not _numeric(data.get(path, ""), column)), None)
    ys = [found for name in re.split(r"[,;+]", options.get("y", "")) if (found := _column(name, header))]
    if not ys:
        ys = [column for column in header if column != x and _numeric(data.get(path, ""), column)][:3]
    if kind == "kpi":
        x = None
    if kind != "table":
        if x:
            chart["x"] = x
        chart["y"] = ys if len(ys) > 1 else (ys[0] if ys else "")
    if options.get("wide", "").lower() in ("1", "true", "yes", "si", "sì"):
        chart["wide"] = True
    return chart


def _options(line: str) -> dict[str, str]:
    return {key.lower(): value.strip().strip("\"'") for key, value in _OPTION.findall(line)}


def source_of(line: str) -> dict | None:
    """A "source:" line as a connector query (the first bare word is its id)."""
    first = line.strip().split(None, 1)
    options = _options(line)
    source_id = options.get("id") or options.get("name") or (first[0] if first and "=" not in first[0] else "")
    if not source_id or not options.get("connector") or not (options.get("operation") or options.get("op")):
        return None
    args = {key: value for key, value in options.items() if key not in SOURCE_KEYS}
    return {"id": source_id, "connector": options["connector"], "operation": options.get("operation") or options["op"],
            "args": args, **({"path": options["path"]} if options.get("path") else {})}


def filter_of(line: str) -> dict | None:
    first = line.strip().split(None, 1)
    kind = {"date": "date", "data": "date", "category": "category", "categoria": "category"}.get(
        first[0].lower() if first else "")
    column = _options(line).get("column") or _options(line).get("colonna")
    return {"type": kind, "column": column} if kind and column else None


def _split_lines(hints: list[str]) -> tuple[list[str], list[dict], list[dict]]:
    charts, sources, filters = [], [], []
    for line in hints:
        if (found := _SOURCE.match(line)) and (made := source_of(found.group(1))):
            sources.append(made)
        elif (found := _FILTER.match(line)) and (made := filter_of(found.group(1))):
            filters.append(made)
        elif not _SOURCE.match(line) and not _FILTER.match(line):
            charts.append(line)
    return charts, sources, filters


def normalize(source: Source) -> tuple[dict, dict, list[str]]:
    work: dict = dict(source)
    changes: dict = {}
    hints: list[str] = []
    data: dict[str, str] = {}
    for path in sorted(source):
        if path.lower().endswith((".csv", ".tsv")):
            text, found = _clean_csv(text_of(source, path))
            hints += found
            target = path[:-4] + ".csv" if path.lower().endswith(".tsv") else path
            data[target] = text
            if target != path:
                changes[path] = None
                work.pop(path)
            if text != text_of(source, path):
                changes[target] = text.encode("utf-8")
                work[target] = text
    if HINTS in source:
        hints += [line for line in lenient.strip_fences(text_of(source, HINTS)).splitlines() if line.strip()]
        changes[HINTS] = None
        work.pop(HINTS)
    spec_text = text_of(source, ENTRY)
    if spec_text.strip() and not lenient.looks_like_json(spec_text):    # chart lines, and maybe the CSV itself
        lines = [line for line in lenient.strip_fences(spec_text).splitlines() if line.strip()]
        special = [line for line in lines if _HINT.match(line) or _SOURCE.match(line) or _FILTER.match(line)]
        hints += special
        table = [line for line in lines if line not in special]
        if len(table) >= 2 and "data.csv" not in data:
            data["data.csv"], _ = _clean_csv("\n".join(table))
            work["data.csv"] = changes["data.csv"] = data["data.csv"]
            changes["data.csv"] = data["data.csv"].encode("utf-8")
        elif table:
            hints += table
        spec_text = ""
    spec, problems = (lenient.loads(spec_text, ENTRY) if spec_text.strip() else ({}, []))
    if problems:
        return work, changes, problems
    spec = spec if isinstance(spec, dict) else {"charts": spec} if isinstance(spec, list) else {}
    charts = [chart for chart in spec.get("charts", []) if isinstance(chart, dict)] if isinstance(
        spec.get("charts"), list) else []
    hints, sources, filters = _split_lines(hints)
    charts += [chart for line in hints if (chart := chart_of(_HINT.sub(r"\1", line), data))]
    if sources:
        known = {entry.get("id") for entry in spec.get("sources", []) if isinstance(entry, dict)} if isinstance(
            spec.get("sources"), list) else set()
        spec["sources"] = [*(spec.get("sources") if isinstance(spec.get("sources"), list) else []),
                           *(entry for entry in sources if entry["id"] not in known)]
    if filters:
        spec["filters"] = [*(spec.get("filters") if isinstance(spec.get("filters"), list) else []), *filters]
    if not charts and data:
        charts = [chart_of("bar", data)]
        if not charts[0].get("y"):
            charts = [{"type": "table", "data": next(iter(data))}]
    for chart in charts:                                   # a missing or misspelt file / column, repaired
        if chart.get("source"):
            continue
        if chart.get("data") not in data and data and not chart.get("collection"):
            chart["data"] = next(iter(data))
        header = _header(data.get(chart.get("data"), ""))
        for key in ("x", "y"):
            value = chart.get(key)
            if isinstance(value, list):
                chart[key] = [_column(item, header) or item for item in value]
            elif isinstance(value, str) and value:
                chart[key] = _column(value, header) or value
    if charts or sources or filters:
        made = {**spec, "charts": charts}
        text = json.dumps(made, ensure_ascii=False, indent=2)
        try:
            same = json.loads(text_of(source, ENTRY)) == made
        except ValueError:
            same = False
        if not same:
            changes[ENTRY] = text.encode("utf-8")
            work[ENTRY] = text
    return work, changes, problems
