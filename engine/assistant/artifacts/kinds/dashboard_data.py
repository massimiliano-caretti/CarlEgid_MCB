"""
The data of the dashboard kind: CSV / JSON files of the source as rows, and the chart specs checked.

  read_rows(text, path)     [{column: value}]: CSV (delimiter sniffed) or JSON (a list of objects, {"rows": [...]},
                            or {"columns": [...], "rows": [[...]]}); numbers parsed, everything else kept as text
  number(value)             the value as a float, or None
  check_spec(spec, files)   the problems of one chart spec (type, data file, columns)
  aggregate(rows, spec)     (rows, value columns) of a chart with "agg": the rows grouped by x, each value column
                            summed / averaged / counted... (dashboard_svg.py and assets/dashboard_draw.js agree);
                            a bar / line / area chart of more than 8 value columns keeps 7 and sums the rest into
                            "Other" (fold_series: colours are never cycled)
  kpi_value(rows, spec)     (value, previous value or None) of a KPI tile
  sources_of(spec)          the connector queries of the spec [{id, connector, operation, args, path}], checked
"""

from __future__ import annotations

import csv
import io
import json
import math
import re

CHART_TYPES = ("bar", "line", "area", "scatter", "pie", "table", "kpi")
AGGREGATES = ("sum", "avg", "count", "min", "max", "last")
FILTER_TYPES = ("date", "category")
MAX_SOURCES = 12
MAX_FILTERS = 6
SOURCE_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MAX_ROWS = 5000                 # a chart of more rows says so and shows the first ones
DATA_SUFFIXES = (".csv", ".json")
MAX_SERIES = 8                  # the theme's --s1..--s8 (kinds/theme.py SERIES)
OTHER = "Other"


def number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip().replace("−", "-")
        if not text:
            return None
        try:
            parsed = float(text.replace("_", ""))
        except ValueError:
            return None
        return parsed if math.isfinite(parsed) else None
    return None


def _typed(value):
    parsed = number(value) if isinstance(value, str) else None
    if parsed is None:
        return value
    whole = parsed.is_integer() and abs(parsed) < 2 ** 53 and not re.search(r"[.eE]", value)
    return int(parsed) if whole else parsed                     # "4200" stays 4200, never "4200.0"


def _from_json(value) -> list[dict]:
    if isinstance(value, dict) and isinstance(value.get("columns"), list) and isinstance(value.get("rows"), list):
        columns = [str(column) for column in value["columns"]]
        return [dict(zip(columns, row)) for row in value["rows"] if isinstance(row, list)]
    if isinstance(value, dict):
        value = value.get("rows", value.get("data", []))
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def read_rows(text: str, path: str) -> list[dict]:
    """Rows of a data file; [] when it cannot be read."""
    if path.lower().endswith(".json"):
        try:
            return _from_json(json.loads(text))[:MAX_ROWS]
        except ValueError:
            return []
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    rows = []
    for row in reader:
        if len(rows) >= MAX_ROWS:
            break
        rows.append({str(key).strip(): _typed(value) for key, value in row.items() if key is not None})
    return rows


def as_list(value) -> list[str]:
    if value is None or value == "":
        return []
    return [str(item) for item in value] if isinstance(value, list) else [str(value)]


def check_spec(spec, files: dict[str, list[dict]], index: int, sources: dict | None = None) -> list[str]:
    where = f"chart {index + 1}"
    if not isinstance(spec, dict):
        return [f"{where}: a chart is an object"]
    problems = []
    if spec.get("type") not in CHART_TYPES:
        problems.append(f"{where}: type must be one of {', '.join(CHART_TYPES)}")
    data, collection, source = spec.get("data"), spec.get("collection"), spec.get("source")
    if not data and not collection and not source:
        problems.append(f"{where}: give its data file (data), the artifact's db collection (collection) or a "
                        "connector query of sources (source)")
    if source and str(source) not in (sources or {}):
        problems.append(f"{where}: source {source} is not among the sources")
    if spec.get("agg") not in (None, "", *AGGREGATES):
        problems.append(f"{where}: agg must be one of {', '.join(AGGREGATES)}")
    if data and data not in files:
        problems.append(f"{where}: data file {data} is not among the files")
    rows = files.get(data, []) if data else []
    columns = set().union(*(row.keys() for row in rows)) if rows else set()
    if columns and spec.get("type") != "table":
        for column in [*as_list(spec.get("x")), *as_list(spec.get("y"))]:
            if column not in columns:
                problems.append(f"{where}: column {column} is not in {data}")
        if not as_list(spec.get("y")) and spec.get("agg") != "count":
            problems.append(f"{where}: name the value column(s) in y")
    return problems


def _reduce(values: list[float], how: str) -> float | None:
    if how == "count":
        return float(len(values))
    if not values:
        return None
    if how == "avg":
        return sum(values) / len(values)
    if how == "min":
        return min(values)
    if how == "max":
        return max(values)
    if how == "last":
        return values[-1]
    return sum(values)


def aggregate(rows: list[dict], spec: dict) -> tuple[list[dict], list[str]]:
    """(rows, value columns) of the chart: with "agg" the rows grouped by x (in the order first seen), each value
    column reduced (count needs no column: its value column is "count"); without agg the rows as given."""
    how, ys = spec.get("agg"), as_list(spec.get("y"))
    if how not in AGGREGATES or spec.get("type") in ("table", "scatter", "kpi"):
        return fold_series(rows, ys, spec.get("type"))
    x = str(spec.get("x") or "")
    ys = ys or ["count"]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(str(row.get(x, "")) if x else "", []).append(row)
    out = []
    for label, members in groups.items():
        made: dict = {x: label} if x else {}
        for column in ys:
            values = [value for row in members if (value := number(row.get(column))) is not None]
            made[column] = _reduce(values if how != "count" else [0.0] * len(members), how)
        out.append(made)
    return fold_series(out, ys, spec.get("type"))


def fold_series(rows: list[dict], ys: list[str], kind) -> tuple[list[dict], list[str]]:
    """A bar / line / area chart of more than MAX_SERIES value columns: the first 7 and "Other", the sum of the rest
    per row (None where none of them has a number); other charts and shorter lists unchanged."""
    if len(ys) <= MAX_SERIES or kind not in ("bar", "line", "area"):
        return rows, ys
    kept, rest = ys[:MAX_SERIES - 1], ys[MAX_SERIES - 1:]
    other = OTHER if OTHER not in kept else f"{OTHER} ({len(rest)})"
    out = []
    for row in rows:
        values = [value for column in rest if (value := number(row.get(column))) is not None]
        made = {key: value for key, value in row.items() if key not in rest}
        made[other] = sum(values) if values else None
        out.append(made)
    return out, [*kept, other]


def kpi_value(rows: list[dict], spec: dict) -> tuple[float | None, float | None]:
    """(the value, the one before it for a "last" KPI) of a KPI tile: agg (default sum, count without y) of y."""
    ys = as_list(spec.get("y"))
    how = spec.get("agg") if spec.get("agg") in AGGREGATES else ("sum" if ys else "count")
    if how == "count":
        return float(len(rows)), None
    values = [value for row in rows if (value := number(row.get(ys[0] if ys else ""))) is not None]
    previous = values[-2] if how == "last" and len(values) >= 2 else None
    return _reduce(values, how), previous


def sources_of(spec: dict) -> dict[str, dict]:
    """{id: {id, connector, operation, args, path}} of the spec's connector queries (bad entries left out)."""
    raw = spec.get("sources")
    if isinstance(raw, dict):
        raw = [{"id": key, **value} for key, value in raw.items() if isinstance(value, dict)]
    found: dict[str, dict] = {}
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict) or len(found) >= MAX_SOURCES:
            continue
        source_id = str(entry.get("id") or entry.get("name") or "").strip()
        connector = str(entry.get("connector") or "").strip().lower()
        operation = str(entry.get("operation") or entry.get("op") or "").strip()
        if not SOURCE_ID.match(source_id) or not connector or not operation:
            continue
        args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
        found[source_id] = {"id": source_id, "connector": connector[:40], "operation": operation[:80],
                            "args": args, "path": str(entry.get("path") or "")[:120]}
    return found


def filters_of(spec: dict) -> list[dict]:
    """[{type: date | category, column, label}] of the spec (bad entries left out)."""
    raw = spec.get("filters")
    out = []
    for entry in raw if isinstance(raw, list) else []:
        if isinstance(entry, dict) and entry.get("type") in FILTER_TYPES and str(entry.get("column") or "").strip():
            out.append({"type": entry["type"], "column": str(entry["column"]).strip()[:80],
                        "label": str(entry.get("label") or "")[:80]})
    return out[:MAX_FILTERS]
