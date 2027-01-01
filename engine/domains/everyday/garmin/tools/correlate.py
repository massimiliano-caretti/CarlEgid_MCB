"""The GarminCorrelateTool tool."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.everyday.garmin.tools.common import (
    EMPTY_STORE,
    _GarminTool,
    _finish,
    _is_empty,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import CORRELATE_DESCRIPTION, CORRELATE_SCHEMA, OFFLINE_READ
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Correlations and alerts
# --------------------------------------------------------------------------- #

def calendar_hours(context: ToolContext, store, first: date, last: date) -> dict[str, float]:
    """Hours of local calendar events per day (the user's CarlEgid calendar; CalDAV is not contacted)."""
    from engine.assistant.scheduler.schedule_rules import parse_local_datetime

    calendar = getattr(context.services, "calendar", None)
    if calendar is None:
        return {}
    hours = {(first + timedelta(days=i)).isoformat(): 0.0 for i in range((last - first).days + 1)}
    start = datetime.combine(first, time.min, tzinfo=store.zone)
    end = datetime.combine(last + timedelta(days=1), time.min, tzinfo=store.zone)
    for event in calendar.list_events(context.user_id, start, end):
        try:
            begin = parse_local_datetime(event["start_at"]).astimezone(store.zone)
            finish = parse_local_datetime(event["end_at"]).astimezone(store.zone)
        except Exception:
            continue
        day = begin.date()
        while day <= finish.date():
            if day.isoformat() in hours:
                low = max(begin, datetime.combine(day, time.min, tzinfo=store.zone))
                high = min(finish, datetime.combine(day + timedelta(days=1), time.min, tzinfo=store.zone))
                hours[day.isoformat()] += max((high - low).total_seconds(), 0) / 3600
            day += timedelta(days=1)
    return hours


class GarminCorrelateTool(_GarminTool):
    name = "garmin_correlate"
    read_only = True
    description = CORRELATE_DESCRIPTION
    input_schema = CORRELATE_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.garmin import analysis

        services: SettingsView = context.services
        settings = services.settings
        store = store_for(settings)
        self.mark(context)
        if _is_empty(store):
            return ToolResult(EMPTY_STORE)
        try:
            first, last, label = analysis.parse_period(arguments.get("period") or "90d", today_of(store))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        lag = int(arguments.get("lag") or 0)

        def get(metric: str) -> dict[str, float]:
            if metric == "calendar_hours":
                return calendar_hours(context, store, first, last + timedelta(days=max(lag, 0)))
            return analysis.series(store, metric, first, last + timedelta(days=max(lag, 0)))

        a = str(arguments["a"])
        candidates = [str(arguments["b"])] if arguments.get("b") else [
            m for m in store.metrics() + ["workday", "training_load", "calendar_hours"]
            if m != a and not m.startswith(("steps_", "distance_")) and m != "hrv_status"]
        left = await asyncio.to_thread(get, a)
        if not left:
            return ToolResult.failure(f"no values of {a} in {label}")
        results = []
        for metric in candidates:
            right = await asyncio.to_thread(get, metric)
            stats = analysis.correlate(left, right, lag)
            if stats["pearson"] is not None:
                results.append((metric, stats))
        if not results:
            return ToolResult(f"Not enough overlapping days to correlate {a} in {label}.")
        results.sort(key=lambda item: -abs(item[1]["pearson"]))
        lines = [f"Correlations of {a} ({label}{f', b shifted by {lag} day(s)' if lag else ''}); correlation is not "
                 "causation, and small n or p > 0.05 means it may be chance:"]
        for metric, stats in results[:12]:
            lines.append(f"- {metric}: Pearson r {stats['pearson']:+.2f} (p {stats['pearson_p']:.3f}), Spearman rho "
                         f"{stats['spearman']:+.2f} (p {stats['spearman_p']:.3f}), n={stats['n']}"
                         if stats["spearman"] is not None else
                         f"- {metric}: Pearson r {stats['pearson']:+.2f} (p {stats['pearson_p']:.3f}), n={stats['n']}")
        return _finish(context, "\n".join(lines))
