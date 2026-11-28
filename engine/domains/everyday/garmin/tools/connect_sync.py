"""The GarminConnectSyncTool tool."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.everyday.garmin.tools.common import (
    _GarminTool,
    _agent,
    _finish,
    _stored_line,
    garmin_settings,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import (
    CONNECT_SYNC_ANNOTATIONS, CONNECT_SYNC_DESCRIPTION, CONNECT_SYNC_SCHEMA)
from engine.core.service_views import SettingsView


class GarminConnectSyncTool(_GarminTool):
    name = "garmin_connect_sync"
    read_only = False
    description = CONNECT_SYNC_DESCRIPTION
    input_schema = CONNECT_SYNC_SCHEMA
    annotations = CONNECT_SYNC_ANNOTATIONS

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        return {**arguments, "mfa_code": "***"} if arguments.get("mfa_code") else None

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        return "Garmin Connect (garmin.com)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies, online
        from engine.domains.everyday.garmin.agent import CONNECT
        from engine.domains.everyday.garmin.connect import ConnectError, ConnectSession, sync

        services: SettingsView = context.services
        settings = services.settings
        problem = dependencies.require(_agent(), ["garminconnect"], settings)
        if problem:
            return ToolResult.failure(problem)
        store = store_for(settings)
        config = garmin_settings(settings)
        try:
            if arguments.get("start"):
                first = date.fromisoformat(str(arguments["start"])[:10])
                last = date.fromisoformat(str(arguments.get("end") or today_of(store).isoformat())[:10])
            else:
                last = today_of(store)
                first = last - timedelta(days=max(1, int(arguments.get("days") or 7)) - 1)
        except ValueError:
            return ToolResult.failure("start / end must be YYYY-MM-DD")
        if first > last:
            first, last = last, first
        if (last - first).days + 1 > int(config.connect_max_days):
            return ToolResult.failure(f"at most {config.connect_max_days} days per sync (garmin.connect_max_days)")
        refusal = await online.ensure_online(context, CONNECT, f"log in and read {first}..{last}")
        if refusal:
            return ToolResult.failure(refusal)
        self.mark(context)
        session = ConnectSession(settings.paths.data_dir, getattr(self, "library", None))
        try:
            state = await asyncio.to_thread(session.login, str(arguments.get("mfa_code") or ""))
        except ConnectError as exc:
            return ToolResult.failure(str(exc))
        if state == "needs_mfa":
            return ToolResult("Garmin asked for a verification code (multi-factor authentication). Ask the user for "
                              "the code Garmin just sent them, then call garmin_connect_sync again with mfa_code.")
        report = await asyncio.to_thread(sync, session, store, first, last, arguments.get("activities", True) is not False)
        text = (f"Garmin Connect {first}..{last}: {report['daily_values']} daily values, {report['activities']} "
                f"activities stored locally.")
        if report["problems"]:
            text += "\nNot read: " + "; ".join(report["problems"])
        return _finish(context, text + "\n" + _stored_line(store))
