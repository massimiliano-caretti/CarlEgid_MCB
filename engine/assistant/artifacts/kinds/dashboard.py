"""
The dashboard kind: data files (CSV / JSON) plus chart specs, drawn by CarlEgid's own SVG chart component.

  simple sources   data.csv with chart lines ("chart: line x=month y=revenue") or nothing (a chart is chosen), sloppy
                   CSV / JSON repaired (dashboard_hints.py); the cleaned files replace what they were read from
  dashboard.json   {"title", "description", "charts": [{"type": bar | line | area | scatter | pie | table | kpi,
                   "title", "data": "figures/sales.csv" | "collection": "sales" | "source": "<id of sources>",
                   "x": column, "y": column or [columns], "agg": sum | avg | count | min | max | last (rows grouped
                   by x; a KPI's value), "stacked": true (bar), "trend": true (scatter), "unit" (kpi),
                   "columns": [...] (table), "wide": true, "colors": ["#hex", ...] (its series, in order),
                   "x_title" / "y_title": the axis titles (bar, line, area, scatter)}],
                   "colors": [...]   the series colours of every chart without its own
                   "sources": [{"id", "connector", "operation", "args", "path"}]   connector READS (the `connectors`
                   capability, each allowed by the owner per artifact), "path" = the list inside the answer,
                   "filters": [{"type": date | category, "column", "label"}]   applied to every chart with that column,
                   "refresh": seconds (the auto-refresh preselected; 0 / none = off)}
  data files       every *.csv / *.json of the source other than dashboard.json
  render           {"index.html": the static dashboard (inline SVG, readable without script), the sources kept}
  colours          given colours are used only when they pass the chart checks (engine/assistant/artifacts/charts:
                   contrast on the light and the dark card, neighbours told apart with normal and colour-blind
                   vision, red / green never alone); else the theme's checked --s1..--s8 and a small note
  page script      assets/dashboard_draw.js + dashboard.js draw every chart again at its real width, apply the
                   filters, read a "collection" from the artifact's db (a 5 s poll while visible) and a "source"
                   through carlegid.connectors.call: the last answer is kept in the db (collection CACHE, one
                   document per source, written by the owner) so the page opens with it at once and then refreshes;
                   "Updated at hh:mm", Refresh, an auto-refresh choice (off by default). Without the bridge the
                   page stays as rendered.
  capabilities     needed_capabilities(files): a dashboard with sources declares connectors (their names) + db, one
                   with a collection db (merged on create and publish, never removed)
  data view        under the charts every data file as a table to sort (click a column) and filter (the search box)
                   by assets/dashboard_table.js; readable and printable without script (the first TABLE_ROWS rows)
  cross-filter     a bar, a slice or a point clicked (Enter on it) filters the other charts and the tables by its
                   category (assets/dashboard.js); a chip says by what and clears it
  card menu        every chart card's Download menu (assets/dashboard_card.js): the chart as PNG, its data as CSV
                   (assets/dashboard_card_save.js, loaded on the first use from _build/dashboard-save.<sha>.js)
  EXPORTS          html (the page), json (the spec), csv (the first data file)
  blank(title)     blanks.py: data.csv and a bar chart with a table
  editor           for the owner or an editor only (kinds/edit_kit.py, assets/dashboard_edit.js): the title, the
                   charts (type, title, data, columns, aggregate, axis titles, options), KPIs, filters and the data files' rows and
                   columns (a spreadsheet's cells pasted in), drawn again as you type; saved as dashboard.json and the
                   data files that changed (CSV / JSON as they were). The sources and the charts fed by a connector or
                   the db keep their data: only their layout is edited, and the panel says so. A blank dashboard
                   (blanks.py, untouched) opens with the editor.
"""

from __future__ import annotations

import csv
import io
import json
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, kind_code
from engine.assistant.artifacts.kinds.base import (Files, Kind, Source, asset, json_problems, kept_sources,
                                                   size_problems, text_export, text_of)
from engine.assistant.artifacts.kinds.dashboard_data import (DATA_SUFFIXES, check_spec, filters_of, read_rows,
                                                             sources_of)
from engine.assistant.artifacts.kinds.dashboard_hints import normalize
from engine.assistant.artifacts.kinds.dashboard_svg import axis_titles, cell, chart_figure, series_shape
from engine.assistant.artifacts.kinds.lenient import short
from engine.assistant.artifacts.kinds.page_text import NO_DOWNLOAD
from engine.assistant.artifacts.kinds.theme import json_island
from engine.assistant.artifacts.charts.check import NOTE
from engine.core.i18n import mark

LABELS = (mark("Data"), mark("Filter rows"), mark("{shown} of {total} rows"), mark("Sort by this column"),
          mark("Source"), mark("Updated at {time}"), mark("Refresh"), mark("Refreshing…"), mark("Auto refresh"),
          mark("Off"), mark("Every minute"), mark("Every 5 minutes"), mark("Every 15 minutes"), mark("Every hour"),
          mark("From"), mark("To"), mark("All"), mark("Clear filters"), mark("No data yet"),
          mark("Could not refresh: {error}"), mark("Last saved data, from {time}"), mark("Other"), NOTE,
          mark("Filtered by {column}: {value}"), mark("Clear the selection"), mark("Download"), mark("Download as PNG"),
          mark("Download as CSV"), mark("The image could not be made"), NO_DOWNLOAD)

# the editor's labels (assets/dashboard_edit.js)
EDIT_LABELS = (
    mark("Description"), mark("Charts"), mark("Add a chart"), mark("Add a KPI"), mark("Chart type"), mark("Bars"),
    mark("Line"), mark("Area"), mark("Points"), mark("Pie"), mark("Table"), mark("Indicator (KPI)"),
    mark("Categories (x)"), mark("Labels"), mark("Values (y)"), mark("Value"), mark("Columns shown (none ticked: all)"),
    mark("Combine rows"), mark("Each row"), mark("Sum"), mark("Average"), mark("Count"), mark("Minimum"),
    mark("Maximum"), mark("Last value"), mark("Stacked"), mark("Trend line"), mark("Unit"), mark("Full width"),
    mark("Filters"), mark("Type"), mark("Add a filter"), mark("Date range"), mark("Category"), mark("Column"), mark("Label"),
    mark("Add a row"), mark("Add a column"), mark("Add a data table"), mark("Delete the row"),
    mark("Delete the column"), mark("Show more rows"), mark("Column {n}"), mark("Live source: {name}"),
    mark("This dashboard reads live data (a connector or the database): here you change its layout, the live data "
         "stay as they are."),
    mark("Paste cells copied from a spreadsheet into a cell: they fill the table from there."),
    mark("Choose the values of this chart"), mark("Each column needs its own name"), mark("Add at least one chart"),
    mark("Dashboard"), mark("X axis title"), mark("Y axis title"),
)
EDIT_SCRIPTS = ("dashboard_edit_grid.js", "dashboard_edit.js")
EDIT_STYLES = ("dashboard_edit.css",)
ENTRY = "dashboard.json"
CACHE = "_dashboard_cache"          # the db collection with the last answer of each source
MAX_CHARTS = 60
TABLE_ROWS = 2000


def _spec(source: Source) -> dict:
    try:
        value = json.loads(text_of(source, ENTRY) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {"charts": value} if isinstance(value, list) else {}


def data_files(source: Source) -> dict[str, list[dict]]:
    return {path: read_rows(text_of(source, path), path) for path in source
            if path != ENTRY and path.lower().endswith(DATA_SUFFIXES)}


def charts_of(spec: dict) -> list[dict]:
    charts = spec.get("charts", [])
    return [chart for chart in charts if isinstance(chart, dict)][:MAX_CHARTS] if isinstance(charts, list) else []


def colours_of(entry: dict) -> list | None:
    """The colours a chart (or the whole dashboard) gives its series: "colors", "colours" or "palette"."""
    for key in ("colors", "colours", "palette"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            value = [part for part in value.replace(";", ",").split(",") if part.strip()]
        if isinstance(value, list) and value:
            return value
    return None


def checked_colours(spec: dict, chart: dict, rows: list[dict]) -> tuple[list[str] | None, str]:
    """(the chart's own colours when they pass the checks, else None; the note saying they were replaced)."""
    from engine.assistant.artifacts.charts.check import note_html, readable_palette

    given = colours_of(chart) or colours_of(spec)
    if not given or chart.get("type") in ("table", "kpi"):
        return None, ""
    count, ring = series_shape(chart, rows)
    decision = readable_palette(given, count, wrap=ring)
    return decision.colours, note_html(decision.reasons)


def data_tables(files: dict[str, list[dict]]) -> str:
    """Every data file as a table (columns from its rows), with the filter box the script uses."""
    sections = []
    for path, rows in files.items():
        if not rows:
            continue
        columns = list(dict.fromkeys(key for row in rows for key in row))
        numeric = {column for column in columns if all(isinstance(row.get(column), (int, float)) or row.get(column)
                                                       in (None, "") for row in rows)}
        head = "".join(f'<th scope="col"{" class=num" if column in numeric else ""} data-t-title="Sort by this column" '
                       f'title="Sort by this column">{escape(column)}</th>' for column in columns)
        body = "".join("<tr>" + "".join(
            f'<td{" class=num" if isinstance(row.get(column), (int, float)) else ""}>{escape(cell(row.get(column)))}</td>'
            for column in columns) + "</tr>" for row in rows[:TABLE_ROWS])
        sections.append(f'<section class="data-view" aria-label="{escape(path, quote=True)}" '
                        f'data-path="{escape(path, quote=True)}"><header>'
                        f'<h2><span data-t="Data">Data</span> · {escape(path)}</h2>'
                        f'<input type="search" class="data-filter" data-t-label="Filter rows" aria-label="Filter rows" '
                        f'placeholder="Filter rows…">'
                        f'<span class="data-count muted"></span></header><div class="table-wrap">'
                        f'<table class="data-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
                        "</div></section>")
    return "".join(sections)


def page_config(spec: dict, charts: list[dict], files: dict[str, list[dict]]) -> dict:
    """What the page script needs: the charts, the rows of the files they draw, the sources, filters, refresh."""
    keys = ("type", "title", "data", "collection", "source", "x", "y", "columns", "agg", "stacked", "trend", "unit",
            "wide")
    used = {str(chart.get("data")) for chart in charts if chart.get("data")}
    refresh = spec.get("refresh")

    def axes(chart: dict) -> dict:
        x_title, y_title = axis_titles(chart)
        return {key: value for key, value in (("x_title", x_title), ("y_title", y_title)) if value}
    return {"charts": [{"index": index, **{key: chart[key] for key in keys if key in chart}, **axes(chart)}
                       for index, chart in enumerate(charts)],
            "rows": {path: rows for path, rows in files.items() if path in used},
            "sources": list(sources_of(spec).values()), "filters": filters_of(spec), "cache": CACHE,
            "refresh": int(refresh) if isinstance(refresh, (int, float)) and refresh >= 60 else 0}


SAVE_SCRIPTS = ("image_export.js", "dashboard_card_save.js")


def render_dashboard(source: Source, title: str = "", marker: str = "", save_code: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports; `save_code` the file the card
    menu loads its PNG / CSV maker from (edit_kit.on_demand): without it (an export) that code is in the page."""
    source = normalize(source)[0]
    spec = _spec(source)
    files = data_files(source)
    charts = charts_of(spec)
    sources = sources_of(spec)
    name = title.strip() or str(spec.get("title") or "") or "Dashboard"
    figures = []
    for index, chart in enumerate(charts):
        rows = files.get(str(chart.get("data") or ""), [])
        colours, note = checked_colours(spec, chart, rows)
        figures.append((chart.get("type") == "kpi", chart_figure(chart, rows, index, sources, colours, note)))
    tiles = "".join(figure for kpi, figure in figures if kpi)
    grid = "".join(figure for kpi, figure in figures if not kpi)
    description = f'<p class="muted">{escape(str(spec["description"]))}</p>' if spec.get("description") else ""
    tables = data_tables(files)
    saved = f' data-save="{escape(save_code)}"' if save_code else ""
    body = (marker + f'<main class="dashboard"{saved}><header><h1>{escape(name)}</h1>{description}'
            f'<div class="dash-toolbar" hidden></div><p class="live-state muted" hidden></p></header>'
            + (f'<div class="kpis">{tiles}</div>' if tiles else "")
            + f'<div class="grid">{grid or ("" if tiles else "<p class=muted>No charts.</p>")}</div>{tables}</main>')
    island = json_island(json.dumps(page_config(spec, charts, files), ensure_ascii=False, separators=(",", ":")))
    own = "" if save_code else "\n".join(asset(name) for name in SAVE_SCRIPTS)      # an export: the PNG / CSV maker
    return kind_code.page(page_code(bool(tables)), name, body, island, script=own, standalone=not marker)


@cache
def page_code(tables: bool = False) -> kind_code.Code:
    """The page-independent part of a dashboard page (kind_code.py), with or without data tables: its scripts and
    labels, its style sheet, and the editor and the PNG / CSV maker it loads later; the same bytes for every such
    dashboard."""
    names = ("office.js", "dashboard_draw.js", "dashboard.js") + (("dashboard_table.js",) if tables else ()) + (
        "dashboard_view.js", "dashboard_card.js", edit_kit.BOOT)
    return kind_code.build("dashboard", "\n".join(asset(name) for name in names), asset("dashboard.css"), LABELS,
                           common=False, parts=(edit_kit.code("dashboard", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS),
                                                edit_kit.on_demand("dashboard", "save", SAVE_SCRIPTS)))


def shared_codes() -> tuple[kind_code.Code, ...]:
    """Both variants of page_code() (kind_code.shared_file)."""
    return page_code(False), page_code(True)


def needed_capabilities(files: Source) -> dict:
    """The capabilities a dashboard's source needs: connectors (the names its sources use) + db, or db for a chart
    on a collection; {} otherwise (a source that cannot be read needs nothing)."""
    try:
        spec = _spec(normalize(dict(files))[0])
    except Exception:                                   # noqa: BLE001 - a broken source is refused by validate
        return {}
    names = sorted({found["connector"] for found in sources_of(spec).values()})
    needed: dict = {"connectors": names, "db": True} if names else {}
    if any(chart.get("collection") for chart in charts_of(spec)):
        needed["db"] = True
    return needed


def _columns(text: str, path: str, rows: list[dict]) -> list[str]:
    """A data file's columns in order: a CSV's header (also with no rows under it), else the keys of its rows."""
    if path.lower().endswith(".csv"):
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        header = next(csv.reader(io.StringIO(text), dialect=dialect), [])
        if header:
            return [str(column).strip() for column in header]
    return list(dict.fromkeys(str(key) for row in rows for key in row))


def edit_tables(source: Source) -> dict[str, dict]:
    """The data files as the editor shows them: {path: {columns, rows (cells as text), json}}; a JSON file of nested
    values is left out (shown in the page, not edited)."""
    tables = {}
    for path, rows in data_files(source).items():
        if any(isinstance(value, (dict, list)) for row in rows for value in row.values()):
            continue
        columns = _columns(text_of(source, path), path, rows)
        tables[path] = {"columns": columns, "rows": [[cell(row.get(column)) for column in columns] for row in rows],
                        "json": path.lower().endswith(".json")}
    return tables


def _untouched_blank(spec: dict, tables: dict[str, dict]) -> bool:
    """True for the blank of blanks.py as it was made (its three sample rows A 3, B 5, C 2): the editor opens."""
    table = tables.get("data.csv")
    return (len(tables) == 1 and table is not None and len(charts_of(spec)) == 2 and not spec.get("sources")
            and table["rows"] == [["A", "3"], ["B", "5"], ["C", "2"]])


def render(source: Source, title: str = "") -> Files:
    work, changes, _ = normalize(source)
    files: dict = kept_sources(work)
    files.update(changes)                              # cleaned CSV / dashboard.json; folded dashboard.txt: None
    spec, tables = _spec(work), edit_tables(work)
    marker, built = edit_kit.editor("dashboard", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS, {
        "spec": spec, "tables": tables, "title": title.strip() or str(spec.get("title") or ""),
        "fresh": _untouched_blank(spec, tables)})
    files.update(built)
    save_path, _ = edit_kit.on_demand("dashboard", "save", SAVE_SCRIPTS)
    files.update(kind_code.files(page_code(any(data_files(work).values()))))      # tables: a data file with rows
    files["index.html"] = render_dashboard(work, title, marker, save_path).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    source, _, problems = normalize(source)
    if problems:
        return problems
    if ENTRY not in source:
        return [f"a dashboard needs {ENTRY} or data.csv (with a line like chart: bar x=month y=revenue)"]
    value, problems = json_problems(text_of(source, ENTRY), ENTRY)
    if problems:
        return problems
    spec = value if isinstance(value, dict) else {"charts": value}
    charts = spec.get("charts")
    if not isinstance(charts, list) or not charts:
        return [f"{ENTRY}: charts is a non-empty list"]
    files = data_files(source)
    sources = sources_of(spec)
    found = [problem for index, chart in enumerate(charts) for problem in check_spec(chart, files, index, sources)]
    if len(charts) > MAX_CHARTS:
        found.append(f"{len(charts)} charts: at most {MAX_CHARTS}")
    return size_problems(source) + short(found)


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_dashboard(source, title).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: text_of(normalize(source)[0], ENTRY).encode("utf-8")),
    "csv": text_export("csv", "text/csv; charset=utf-8", lambda source, title: _first_csv(normalize(source)[0])),
}


def _first_csv(source: Source) -> bytes:
    """The first data file (by path) as UTF-8 bytes: a stored version holds bytes, a fresh source text."""
    path = next((name for name in sorted(source) if name.lower().endswith(".csv")), None)
    return text_of(source, path).encode("utf-8") if path else b""

KIND = Kind("dashboard", ENTRY, render, validate, EXPORTS,
            "data files, chart specs and connector queries drawn as inline SVG charts, live from the artifact's db "
            "and the owner's connectors when available", needs=needed_capabilities)
