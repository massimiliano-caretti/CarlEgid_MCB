"""The GarminAlertsTool tool."""

from __future__ import annotations

import asyncio
from datetime import date

from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE
from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.everyday.garmin.tools.common import (
    EMPTY_STORE,
    _GarminTool,
    _finish,
    _is_empty,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import ALERTS_DESCRIPTION, DAY_SCHEMA, OFFLINE_READ
from engine.core.service_views import SettingsView


class GarminAlertsTool(_GarminTool):
    name = "garmin_alerts"
    read_only = True
    description = ALERTS_DESCRIPTION
    input_schema = DAY_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.garmin import analysis

        services: SettingsView = context.services
        store = store_for(services.settings)
        self.mark(context)
        if _is_empty(store):
            return ToolResult(EMPTY_STORE)
        try:
            day = date.fromisoformat(str(arguments.get("day") or today_of(store).isoformat())[:10])
        except ValueError:
            return ToolResult.failure("day must be YYYY-MM-DD")
        found = await asyncio.to_thread(analysis.alerts, store, day)
        if not found:
            return ToolResult(f"{NOT_A_MEDICAL_DEVICE}\nNo observation for {day}: the last {analysis.ALERT_DAYS} days are "
                              f"within your usual range (or fewer than {analysis.BASELINE_MIN_DAYS} days of baseline).")
        lines = [NOT_A_MEDICAL_DEVICE, f"Observations up to {day}:"]
        for alert in found:
            numbers = ""
            if alert.get("values") and alert.get("baseline") is not None:
                numbers = (f" (recent {', '.join(f'{v:g}' for v in alert['values'])}; usual {alert['baseline']:.1f}"
                           + (f", margin {alert['margin']}" if alert.get("margin") else "") + ")")
            lines.append(f"- {alert['text']}{numbers}")
        lines.append(analysis.ALERT_FOOTER)
        return _finish(context, "\n".join(lines))
