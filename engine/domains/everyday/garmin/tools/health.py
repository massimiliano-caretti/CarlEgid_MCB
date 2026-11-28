"""The GarminHealthTool tool."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.media.subtitles import unique_output

from engine.domains.everyday.garmin.tools.common import (
    EMPTY_STORE,
    _GarminTool,
    _finish,
    _is_empty,
    _metrics,
    _outputs,
    _stored_line,
    _summary_lines,
    day_text,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import (
    HEALTH_DESCRIPTION, HEALTH_OPERATIONS, HEALTH_PROPERTIES, OFFLINE_WRITE)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Health
# --------------------------------------------------------------------------- #

def _mean_text(summary) -> str:
    return "-" if summary.mean is None else f"{summary.mean:.1f}"


class GarminHealthTool(_GarminTool):
    name = "garmin_health"
    read_only = True
    description = HEALTH_DESCRIPTION
    input_schema = {"type": "object", "properties": HEALTH_PROPERTIES}
    operation_key = "view"
    operations = HEALTH_OPERATIONS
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
        today = today_of(store)
        view = str(arguments.get("view") or "dashboard")
        header = [NOT_A_MEDICAL_DEVICE, _stored_line(store)]
        files: list[Path] = []
        try:
            if view == "status":
                metrics = store.metrics()
                return _finish(context, "\n".join(header + ["Daily metrics stored: " + ", ".join(
                    m for m in metrics if not m.startswith(("steps_", "distance_"))), "Profile: " +
                    json.dumps(store.get_meta("profile", {}) or {})]))
            if view == "day":
                day = date.fromisoformat(str(arguments.get("day") or today.isoformat())[:10])
                return _finish(context, "\n".join(header + [day_text(store, settings, day)]))
            first, last, label = analysis.parse_period(arguments.get("period") or "30d", today)
            metrics = _metrics(arguments, analysis.DASHBOARD_METRICS)
            if view == "compare":
                second = analysis.parse_period(arguments.get("period_b") or "last_month", today)
                lines = [f"{label} ({first}..{last}) vs {second[2]} ({second[0]}..{second[1]}):"]
                for row in analysis.compare(store, metrics, (first, last), (second[0], second[1])):
                    a, b = row["a"], row["b"]
                    if not a.n and not b.n:
                        lines.append(f"- {row['metric']}: no data in either period")
                        continue
                    change = (f", difference {row['change']:+.1f}" + (f" ({row['pct']:+.0f}%)" if row["pct"] is not None
                                                                     else "")) if row["change"] is not None else ""
                    lines.append(f"- {row['metric']}: {_mean_text(a)} (n={a.n}) vs {_mean_text(b)} (n={b.n}){change}")
                return _finish(context, "\n".join(header + lines))
            data = analysis.dashboard(store, first, last, tuple(metrics))
            lines = [f"Dashboard {label} ({first}..{last}):"] + _summary_lines(data["summaries"])
            if data["hrv_status_days"]:
                lines.append("HRV status nights: " + ", ".join(f"{k} {v}" for k, v in data["hrv_status_days"].items()))
            if arguments.get("chart"):
                target = unique_output(_outputs(context), f"garmin_trends_{first}_{last}", ".png")
                try:
                    files.append(report.trend_chart(store, first, last, metrics, target))
                    lines.append(f"Chart: {files[-1]}")
                except ValueError as exc:
                    lines.append(f"(No chart: {exc})")
            return _finish(context, "\n".join(header + lines), files)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
