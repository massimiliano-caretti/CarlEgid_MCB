"""The GarminExportTool tool."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.media.subtitles import unique_output

from engine.domains.everyday.garmin.tools.common import (
    EMPTY_STORE,
    _GarminTool,
    _find_activity,
    _is_empty,
    _limits,
    _metrics,
    _outputs,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import (
    EXPORT_DESCRIPTION, EXPORT_OPERATIONS, EXPORT_PROPERTIES, OFFLINE_WRITE)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #

class GarminExportTool(_GarminTool):
    name = "garmin_export"
    read_only = False
    description = EXPORT_DESCRIPTION
    input_schema = {"type": "object", "properties": EXPORT_PROPERTIES, "required": ["kind"]}
    operation_key = "kind"
    operations = EXPORT_OPERATIONS
    annotations = OFFLINE_WRITE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._run, arguments, context)

    def _run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.garmin import analysis, report

        services: SettingsView = context.services
        settings = services.settings
        store = store_for(settings)
        self.mark(context)
        if _is_empty(store):
            return ToolResult(EMPTY_STORE)
        kind = str(arguments.get("kind") or "")
        outputs = _outputs(context)
        today = today_of(store)
        try:
            if kind == "route":
                return self._route(store, arguments, context)
            first, last, label = analysis.parse_period(arguments.get("period") or ("last_month" if kind == "report"
                                                                                   else "30d"), today)
            metrics = _metrics(arguments, analysis.DASHBOARD_METRICS)
            if kind == "daily_csv":
                target = report.write_daily_csv(store, first, last, metrics,
                                                unique_output(outputs, f"garmin_daily_{first}_{last}", ".csv"))
            elif kind == "activities_csv":
                target = report.write_activities_csv(store, analysis.day_start(first, store),
                                                     analysis.day_start(last + timedelta(days=1), store),
                                                     unique_output(outputs, f"garmin_activities_{first}_{last}", ".csv"))
            elif kind == "chart":
                target = report.trend_chart(store, first, last, metrics,
                                            unique_output(outputs, f"garmin_trends_{first}_{last}", ".png"))
            elif kind == "report":
                chart = None
                try:
                    chart = report.trend_chart(store, first, last, list(analysis.DASHBOARD_METRICS),
                                               unique_output(outputs, f"garmin_report_{first}_chart", ".png"))
                except ValueError:
                    pass
                target = report.monthly_report(store, first, last,
                                               unique_output(outputs, f"garmin_report_{first}_{last}", ".html"), chart,
                                               _limits(store, settings, last), analysis.alerts(store, last))
            else:
                return ToolResult.failure("kind must be daily_csv, activities_csv, chart, report or route")
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"Written: {target} ({label}, {first}..{last})", files=[target])

    @staticmethod
    def _route(store, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.geodata.model import GeoError
        from engine.tools.formats.geodata import write_all

        activity = _find_activity(store, str(arguments.get("activity") or ""))
        if activity is None or not activity.get("file") or not Path(activity["file"]).exists():
            return ToolResult.failure("activity not found or without its FIT / TCX file (only activities imported "
                                      "from files have a route)")
        from engine.formats.geodata.files import read_geo

        try:
            data = read_geo(Path(activity["file"]))
        except (GeoError, OSError) as exc:
            return ToolResult.failure(f"route not read: {exc}")
        if not data.tracks:
            return ToolResult.failure("this activity has no GPS positions (indoor): no route")
        formats = [str(f) for f in arguments.get("formats") or ["gpx"]]
        files, notes, errors = write_all(data, formats, _outputs(context), f"garmin_route_{activity['id'][4:]}")
        text = "Written: " + ", ".join(str(f) for f in files) if files else "Nothing written"
        if notes:
            text += "\n" + "\n".join(notes)
        if errors:
            text += "\nErrors: " + "; ".join(errors)
        return ToolResult(text, ok=bool(files), files=files)
