"""
Tools of the "garmin" domain agent (engine/domains/everyday/garmin/agent.py; the logic is in engine/domains/everyday/garmin).

They exist only in the agent's runs, except garmin_daily, the simple read that stays in the main loop as a
keyword-only tool ("how did I sleep?", "my resting heart rate", "Body Battery"). Every number they return is computed
from the local store (engine/domains/everyday/garmin/store.py), never by the model.

  garmin_import        watch over USB / a folder or file of FIT-TCX / a Gadgetbridge database / a Garmin Connect
                       export -> the local store (OFFLINE)
  garmin_connect_sync  Garmin Connect (ONLINE, the user's OK first, garminconnect library when installed)
  garmin_health        dashboard, one day against the baseline, period comparison, what is stored (+ trend chart)
  garmin_training      activities, one activity (zones, TRIMP, best efforts, strength sets), load, zones, records,
                       strength volume
  garmin_correlate     correlations between daily metrics (calendar hours and workdays included)
  garmin_alerts        observations against the user's own baseline (never a diagnosis)
  garmin_export        CSV, charts, the monthly HTML report, an activity's route as GPX / KML / GeoJSON
  garmin_workout       a structured workout as a FIT file (+ its Connect JSON), or a periodised plan (CSV + .ics)
  garmin_send_workout  a workout to the watch: USB (GARMIN/NewFiles) or Garmin Connect — ALWAYS confirmed first
  garmin_live          live heart rate over Bluetooth LE / ANT+ (zone cues for listeners such as Presence)

Health data rule: every tool marks the chat as holding health data (engine/formats/health/privacy.py), so nothing derived
from it leaves this computer without an explicit approval with a health warning; the agent is owner-only.
"""

from __future__ import annotations

# Split by responsibility into: common, alerts, connect_sync, correlate, daily, export, health, import_tool, live,
# send_workout, training, workout. Every name of the old module stays importable from here: its imports, then its
# definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "datetime": ("date", "datetime", "time", "timedelta", "timezone"),
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.formats.health.privacy": ("NOT_A_MEDICAL_DEVICE", "mark_health_data"),
    "engine.tools.framework.base": (
        "PATH_SCOPE_READ", "Tool", "ToolContext", "ToolResult", "resolve_target", "truncate",
    ),
    "engine.tools.media.subtitles": ("unique_output",),
    "engine.domains.everyday.garmin.tools.common": (
        "EMPTY_STORE", "SOURCES_LINE", "_GarminTool", "_activities_around", "_agent", "_find_activity", "_finish",
        "_is_empty", "_limits", "_metrics", "_outputs", "_stored_line", "_stores", "_summary_lines", "day_text",
        "garmin_settings", "store_for", "today_of",
    ),
    "engine.domains.everyday.garmin.tools.alerts": ("GarminAlertsTool",),
    "engine.domains.everyday.garmin.tools.connect_sync": ("GarminConnectSyncTool",),
    "engine.domains.everyday.garmin.tools.correlate": ("GarminCorrelateTool", "calendar_hours"),
    "engine.domains.everyday.garmin.tools.daily": ("GarminDailyTool",),
    "engine.domains.everyday.garmin.tools.export": ("GarminExportTool",),
    "engine.domains.everyday.garmin.tools.health": ("GarminHealthTool", "_mean_text"),
    "engine.domains.everyday.garmin.tools.import_tool": ("GarminImportTool", "copies_dir"),
    "engine.domains.everyday.garmin.tools.live": ("GarminLiveTool",),
    "engine.domains.everyday.garmin.tools.send_workout": ("GarminSendWorkoutTool",),
    "engine.domains.everyday.garmin.tools.training": ("GarminTrainingTool",),
    "engine.domains.everyday.garmin.tools.workout": ("GarminWorkoutTool", "_ics"),
}, modules=("asyncio", "json", "re", "struct"))
