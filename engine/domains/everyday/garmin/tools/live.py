"""The GarminLiveTool tool."""

from __future__ import annotations

import json

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.media.subtitles import unique_output

from engine.domains.everyday.garmin.tools.common import (
    _GarminTool,
    _agent,
    _limits,
    _outputs,
    garmin_settings,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import (
    LIVE_ANNOTATIONS, LIVE_DESCRIPTION, LIVE_OPERATIONS, LIVE_PROPERTIES)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Live
# --------------------------------------------------------------------------- #

class GarminLiveTool(_GarminTool):
    name = "garmin_live"
    read_only = False
    description = LIVE_DESCRIPTION
    input_schema = {"type": "object", "properties": LIVE_PROPERTIES}
    operation_key = "action"
    operations = LIVE_OPERATIONS
    annotations = LIVE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.domains.everyday.garmin import analysis, live

        services: SettingsView = context.services
        settings = services.settings
        config = garmin_settings(settings)
        manager = live.manager_of(context.services)
        action = str(arguments.get("action") or "status")
        channel = str(arguments.get("channel") or "ble")
        module = getattr(self, "module", None)
        self.mark(context)
        if action in ("scan", "start"):
            problem = dependencies.require(_agent(), ["bleak" if channel == "ble" or action == "scan" else "openant"],
                                           settings)
            if problem:
                return ToolResult.failure(problem)
        if action == "scan":
            try:
                devices = await live.scan_ble(8.0, module)
            except Exception as exc:
                return ToolResult.failure(f"Bluetooth scan failed ({type(exc).__name__}: {exc}). Is Bluetooth on? On the "
                                          "watch turn on 'Broadcast Heart Rate'.")
            if not devices:
                return ToolResult("No heart-rate broadcast found. On the watch: Settings > Sensors / Wrist Heart Rate > "
                                  "Broadcast Heart Rate (or start an activity with broadcasting on).")
            return ToolResult("\n".join(f"- {d['name'] or '(no name)'} {d['address']}" for d in devices))
        if action == "start":
            if channel == "ble" and not arguments.get("device"):
                return ToolResult.failure("give the device address (action=scan lists them)")
            store = store_for(settings)
            limits = _limits(store, settings, today_of(store))
            session = live.LiveSession(analysis.zones(limits, config.zone_method), float(config.cue_hold_s),
                                       float(config.cue_interval_s))
            minutes = min(float(arguments.get("minutes") or config.live_max_minutes), float(config.live_max_minutes))
            from engine.domains.everyday.presence import workout

            workout.connect(context.services, bool(arguments.get("announce_cues")))     # Presence: note + cues
            try:
                await manager.start(channel, session, str(arguments.get("device") or ""), minutes, module)
            except RuntimeError as exc:
                return ToolResult.failure(str(exc))
            zones_text = (", ".join(f"Z{z} {low:.0f}-{high:.0f}" for z, low, high in session.zones) or
                          "no zones (max HR unknown): heart rate only")
            return ToolResult(f"Live session started ({channel}, at most {minutes:g} min). Zones: {zones_text}. "
                              "Ask for status any time; stop writes the CSV.")
        if action == "status":
            if manager.session is None:
                return ToolResult("No live session running." + (f" Last error: {manager.error}" if manager.error else ""))
            status = manager.session.status()
            return ToolResult(json.dumps(status, ensure_ascii=False) + (f"\nNote: {manager.error}" if manager.error else ""))
        if action == "stop":
            session = await manager.stop()
            if session is None:
                return ToolResult("No live session running.")
            status = session.status()
            files = []
            if session.samples:
                files.append(session.write_csv(unique_output(_outputs(context), "garmin_live", ".csv")))
            return ToolResult(f"Live session stopped: {status['samples']} samples, avg HR {status['avg_hr']}, max HR "
                              f"{status['max_hr']}, {len(session.cues)} cues." + (f" CSV: {files[0]}" if files else ""),
                              files=files)
        return ToolResult.failure("action must be scan, start, status or stop")
