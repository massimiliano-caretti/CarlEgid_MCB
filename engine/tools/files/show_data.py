"""
show_data: interactive data views in the panel beside the chat.

  table  a CSV / Excel / JSON file shown as a table the user can sort, filter and page
  chart  an interactive chart (bar, line, area, scatter, pie) built either from explicit
         values or from the columns of a file
The interface renders them (see interface/js/components/data_views.js); the data
of a table is served page by page by GET /api/files/{id}/table.
"""

from __future__ import annotations

from engine.coding.workspace.paths import resolve_code_path
from engine.core.ids import new_id
from engine.formats.tabular import TabularError, column_values, read_table
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.core.service_views import ConversationStorage

CHART_TYPES = ("bar", "line", "area", "scatter", "pie")
MAX_POINTS = {"bar": 60, "pie": 12, "line": 600, "area": 600, "scatter": 1500}
MAX_SERIES = 8


def _thin(values: list, limit: int) -> list:
    """Evenly spaced subset when there are more points than a chart can show."""
    if len(values) <= limit:
        return values
    step = len(values) / limit
    return [values[int(i * step)] for i in range(limit)]


def _numbers(values: list) -> list:
    return [v if isinstance(v, (int, float)) else None for v in values]


class ShowDataTool(Tool):
    name = "show_data"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    group = "presentation"
    description = (
        "Shows DATA interactively in the panel beside the chat: kind='table' a CSV/TSV/Excel/JSON file (path) to sort "
        "and filter; kind='chart' a chart from a file (path, x, y) or from labels and series (up to 8; long series "
        "thinned). For a chart inside a document make a matplotlib image instead."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["table", "chart"], "description": "View"},
            "title": {"type": "string", "description": "Title"},
            "path": {"type": "string", "description": "Data file"},
            "sheet": {"type": "string", "description": "Excel sheet"},
            "chart": {"type": "string", "default": "bar", "description": f"{', '.join(CHART_TYPES)}; others: bar"},
            "x": {"type": "string", "description": "Label column"},
            "y": {"type": "array", "items": {"type": "string"}, "description": "Value columns"},
            "labels": {"type": "array", "items": {"type": "string"}, "description": "Labels"},
            "series": {"type": "array", "description": "Series", "items": {
                "type": "object", "properties": {
                    "name": {"type": "string", "description": "Name"},
                    "values": {"type": "array", "items": {"type": ["number", "null"]}, "description": "Values"}}}},
            "x_label": {"type": "string", "description": "x axis title"},
            "y_label": {"type": "string", "description": "y axis title"},
        },
        "required": ["kind"],
    }
    operation_key = "kind"
    operations = {
        "table": OperationSpec("A data file as a sortable, filterable table", {
            "type": "object", "required": ["path"], "properties": {
                "path": input_schema["properties"]["path"], "sheet": input_schema["properties"]["sheet"],
                "title": input_schema["properties"]["title"]}}),
        "chart": OperationSpec("An interactive chart from a file (path, x, y) or from labels and series"),
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        kind = arguments.get("kind")
        title = str(arguments.get("title") or "").strip()
        table, path = None, None
        if arguments.get("path"):
            path = resolve_code_path(str(arguments["path"]), context)
            if not path.is_file():
                return ToolResult.failure(f"file not found: {path}")
            try:
                table = read_table(path, arguments.get("sheet"))
            except TabularError as exc:
                return ToolResult.failure(str(exc))
        if kind == "table":
            if table is None:
                return ToolResult.failure("a table needs the path of a data file")
            services: ConversationStorage = context.services
            info = services.files.register(context.conversation_id, path, origin="generated")
            preview = {"id": new_id(), "kind": "preview", "preview_kind": "table", "file": info, "sheet": table.sheet,
                       "name": title or path.name, "title": title or path.name}
            return ToolResult(f"Table shown to the user: {path.name}, {len(table.rows)} rows, columns: "
                              f"{', '.join(table.columns[:25])}.", preview=preview)
        if kind != "chart":
            return ToolResult.failure("kind must be 'table' or 'chart'")

        chart_type = arguments.get("chart") if arguments.get("chart") in CHART_TYPES else "bar"
        limit = MAX_POINTS[chart_type]
        try:
            if table is not None:
                y_columns = [str(c) for c in (arguments.get("y") or [])][:MAX_SERIES]
                if not y_columns:
                    return ToolResult.failure(f"give y = the numeric columns to plot. Columns: {', '.join(table.columns[:30])}")
                x_column = arguments.get("x")
                labels = column_values(table, str(x_column)) if x_column else list(range(1, len(table.rows) + 1))
                series = [{"name": column, "values": _thin(_numbers(column_values(table, column)), limit)} for column in y_columns]
                labels = _thin(labels, limit)
            else:
                labels = list(arguments.get("labels") or [])
                series = [{"name": str(s.get("name") or f"series {i + 1}"), "values": _thin(_numbers(list(s.get("values") or [])), limit)}
                          for i, s in enumerate(arguments.get("series") or []) if isinstance(s, dict)][:MAX_SERIES]
                labels = _thin(labels, limit) or list(range(1, max((len(s["values"]) for s in series), default=0) + 1))
        except TabularError as exc:
            return ToolResult.failure(str(exc))
        if not series or not any(v is not None for s in series for v in s["values"]):
            return ToolResult.failure("no numeric values to plot: check the column names or pass labels and series")
        title = title or (path.name if path else "Chart")
        preview = {"id": new_id(), "kind": "preview", "preview_kind": "chart", "name": title, "title": title,
                   "chart": {"type": chart_type, "labels": [str(label) for label in labels], "series": series,
                             "x_label": str(arguments.get("x_label") or arguments.get("x") or ""),
                             "y_label": str(arguments.get("y_label") or "")}}
        return ToolResult(f"Interactive {chart_type} chart shown to the user: \"{title}\" "
                          f"({len(series)} series, {len(labels)} points).", preview=preview)
