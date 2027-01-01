"""The GarminDailyTool tool."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE
from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.everyday.garmin.tools.common import (
    EMPTY_STORE,
    _GarminTool,
    _finish,
    _is_empty,
    _summary_lines,
    day_text,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import DAILY_DESCRIPTION, DAY_SCHEMA, OFFLINE_READ
from engine.core.service_views import SettingsView


class GarminDailyTool(_GarminTool):
    """Main-loop read (keyword-only): last night and today against the last 7 days."""
    name = "garmin_daily"
    read_only = True
    description = DAILY_DESCRIPTION
    input_schema = DAY_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._run, arguments, context)

    def _run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.garmin import analysis

        services: SettingsView = context.services
        settings = services.settings
        store = store_for(settings)
        self.mark(context)
        if _is_empty(store):
            return ToolResult(EMPTY_STORE)
        today = today_of(store)
        try:
            day = date.fromisoformat(str(arguments.get("day") or today.isoformat())[:10])
        except ValueError:
            return ToolResult.failure("day must be YYYY-MM-DD")
        week = analysis.dashboard(store, day - timedelta(days=6), day)
        lines = [NOT_A_MEDICAL_DEVICE, day_text(store, settings, day), f"Last 7 days ({day - timedelta(days=6)}..{day}):"]
        lines += _summary_lines(week["summaries"])
        return _finish(context, "\n".join(lines))
