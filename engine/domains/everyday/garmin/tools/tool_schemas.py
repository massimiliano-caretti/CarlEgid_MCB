"""
The model-facing definitions of the Garmin tools (engine/domains/everyday/garmin/tools/*.py): descriptions, input
schemas, operation catalogues (engine/tools/framework/operations.py; the tools are FLAT: each view's / kind's /
action's arguments are first-level properties, the spec names the ones it needs) and annotations. Every statement
here is checked against the tools' code and the modules they call (analysis, report, store, connect, usb, live,
workouts, fit_writer).
"""

from __future__ import annotations

from engine.domains.everyday.garmin.fit_writer import SPORT_CODES
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

DATE = {"type": "string", "format": "date"}
OFFLINE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
OFFLINE_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
PERIOD_FORMS = "today, yesterday, this_week, last_week, this_month, last_month, 30d / 12w / 6m, 2026-09, " \
               "2026-09-01..2026-09-30, or one day YYYY-MM-DD"
METRICS = {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}],
           "description": "Daily metrics (a list, or names separated by commas), e.g. sleep_total_min, sleep_score, "
                          "resting_hr, hrv_last_night, stress_avg, body_battery_max, steps, weight, vo2max; omitted: "
                          "those first seven"}


def _object(properties: dict | None = None, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": dict(properties or {})}
    if required:
        schema["required"] = list(required)
    return schema


def _pick(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = ()) -> dict:
    return _object({name: properties[name] for name in names}, required)


def _period(fallback: str) -> dict:
    return {"type": "string", "default": fallback, "description": f"Period: {PERIOD_FORMS}"}


# --------------------------------------------------------------------------- garmin_daily / garmin_alerts
DAILY_DESCRIPTION = (
    "The user's Garmin data of one day from CarlEgid's local store (sleep, HRV, resting heart rate, Body Battery, "
    "stress, steps...) against their usual values (median of the days before), the activities around it and a "
    "summary of the last 7 days. Needs data imported first (garmin_import / garmin_connect_sync). Longer periods "
    "and comparisons: garmin_health. Offline, read-only; not a medical device.")
DAY_SCHEMA = _object({"day": {**DATE, "description": "Day, YYYY-MM-DD (omitted: today in the store's time zone)"}})
ALERTS_DESCRIPTION = (
    "Observations of the last 3 days against the user's own baseline from CarlEgid's local Garmin store: resting "
    "heart rate up, overnight HRV low (or rated low / poor by the watch), average stress high, short sleep, Body "
    "Battery well below the usual; nothing without 7 days of baseline. Observations, not a diagnosis. Offline, "
    "read-only.")

# --------------------------------------------------------------------------- garmin_connect_sync
CONNECT_SYNC_DESCRIPTION = (
    "ONLINE: logs in to the user's Garmin Connect account (uses the garminconnect library when installed; "
    "availability: see doctor) and reads daily values (stats, sleep, HRV, training readiness, VO2max, body "
    "composition) and optionally the activities of a date range into CarlEgid's local store (values already stored "
    "for the same day are replaced). Needs the user's OK for Garmin Connect; at most garmin.connect_max_days days "
    "per call. mfa_code only when a previous call said Garmin asked for a verification code. Offline sources (watch "
    "over USB, files, exports): garmin_import.")
CONNECT_SYNC_SCHEMA = _object({
    "days": {"type": "integer", "default": 7, "description": "The last N days up to today (ignored when start is "
                                                            "given; 0: 7; below 1: 1)"},
    "start": {**DATE, "description": "First day, YYYY-MM-DD (instead of days)"},
    "end": {**DATE, "description": "With start: last day, YYYY-MM-DD (omitted: today)"},
    "activities": {"type": "boolean", "default": True, "description": "Also read the activities"},
    "mfa_code": {"type": "string", "description": "The verification code Garmin sent to the user"},
})
CONNECT_SYNC_ANNOTATIONS = ToolAnnotations(read_only_hint=False, open_world_hint=True)

# --------------------------------------------------------------------------- garmin_correlate
CORRELATE_DESCRIPTION = (
    "Correlation computed by CarlEgid's code between two daily metrics of the local Garmin store: Pearson r and "
    "Spearman rho with p-values and n, optionally with b shifted by lag days. Besides the stored metrics: workday, "
    "calendar_hours (hours of the user's local CarlEgid calendar events), training_load (daily Banister TRIMP), "
    "training_minutes. Without b: a against every stored metric (+ workday, training_load, calendar_hours), the 12 "
    "strongest. Correlation is not causation. Offline, read-only.")
CORRELATE_SCHEMA = _object({
    "a": {"type": "string", "description": "First metric, e.g. sleep_total_min, resting_hr, hrv_last_night, "
                                           "stress_avg, steps"},
    "b": {"type": "string", "description": "Second metric (omitted: every metric)"},
    "period": _period("90d"),
    "lag": {"type": "integer", "default": 0, "description": "Days b is shifted: b of day d + lag against a of day d "
                                                            "(1 = the day after)"},
}, ("a",))

# --------------------------------------------------------------------------- garmin_export
ACTIVITY = {"type": "string", "description": "Activity id (act:..., as listed by garmin_training) or a date "
                                             "YYYY-MM-DD (its first activity)"}
EXPORT_PROPERTIES = {
    "kind": {"type": "string", "enum": ["daily_csv", "activities_csv", "chart", "report", "route"],
             "description": "What to write (each kind's arguments: find_tools 'garmin_export <kind>')"},
    "period": {"type": "string", "description": f"Period: {PERIOD_FORMS}; omitted: 30d (report: last_month)"},
    "metrics": METRICS,
    "activity": ACTIVITY,
    "formats": {"type": "array", "items": {"type": "string"}, "default": ["gpx"],
                "description": "route: file formats: gpx, kml, kmz, geojson, shp, tcx"},
}
EXPORT_OPERATIONS = {
    "daily_csv": OperationSpec("CSV of daily metrics, one row per day",
                               _object({"period": _period("30d"), "metrics": METRICS})),
    "activities_csv": OperationSpec("CSV of the activities of the period", _object({"period": _period("30d")})),
    "chart": OperationSpec("PNG trend chart of daily metrics", _object({"period": _period("30d"), "metrics": METRICS})),
    "report": OperationSpec("HTML report of the period against the period of the same length before it, with a "
                            "trend chart and the observations of garmin_alerts",
                            _object({"period": _period("last_month")})),
    "route": OperationSpec("An activity's GPS track as GPX / KML / GeoJSON (only activities imported from FIT / TCX "
                           "files with positions)", _pick(EXPORT_PROPERTIES, ("activity", "formats"), ("activity",))),
}
EXPORT_DESCRIPTION = (
    "Writes the user's Garmin data from CarlEgid's local store as NEW files in the chat's outputs folder: "
    "kind=daily_csv, activities_csv, chart (trend PNG), report (HTML report of a period, last month when omitted), "
    "route (an activity's track as GPX / KML / GeoJSON). Each kind's arguments: find_tools 'garmin_export <kind>'. "
    "To look at the numbers without a file: garmin_health / garmin_training. Offline; health data stays on this "
    "computer unless the user shares the files.")

# --------------------------------------------------------------------------- garmin_health
HEALTH_PROPERTIES = {
    "view": {"type": "string", "enum": ["dashboard", "day", "compare", "status"], "default": "dashboard",
             "description": "What to show (each view's arguments: find_tools 'garmin_health <view>')"},
    "period": _period("30d"),
    "period_b": {"type": "string", "default": "last_month",
                 "description": f"compare: the second period ({PERIOD_FORMS})"},
    "day": {**DATE, "description": "day: the day, YYYY-MM-DD (omitted: today)"},
    "metrics": METRICS,
    "chart": {"type": "boolean", "default": False,
              "description": "dashboard: also draw a trend PNG in the chat's outputs folder"},
}
HEALTH_OPERATIONS = {
    "dashboard": OperationSpec("Per metric over a period: n, mean, median, min, max, SD, weekly trend, first vs "
                               "second half", _pick(HEALTH_PROPERTIES, ("period", "metrics", "chart"))),
    "day": OperationSpec("One day against the user's usual values, with the activities around it",
                         _pick(HEALTH_PROPERTIES, ("day",))),
    "compare": OperationSpec("Means of two periods and their difference",
                             _pick(HEALTH_PROPERTIES, ("period", "period_b", "metrics"))),
    "status": OperationSpec("What is stored: sources, days, activities, metric names, profile"),
}
HEALTH_DESCRIPTION = (
    "The user's Garmin health values computed from CarlEgid's local store: view=dashboard (statistics of a period, "
    "optional trend chart PNG in the chat's outputs folder), day (one day against the usual values), compare (two "
    "periods), status (what is stored). Each view's arguments: find_tools 'garmin_health <view>'. Training and "
    "activities: garmin_training; correlations: garmin_correlate; files: garmin_export. Offline; not a medical "
    "device.")

# --------------------------------------------------------------------------- garmin_import
SOURCE_PATH = {"type": "string", "description": "File or folder to read (not used by usb)"}
IMPORT_OPERATIONS = {
    "usb": OperationSpec("The FIT / TCX files of the plugged-in watch(es) (mounted drives and the folders of the "
                         "setting garmin.usb_paths)"),
    "folder": OperationSpec("Every FIT / TCX file of a folder (a single file works too)",
                            _object({"path": SOURCE_PATH}, ("path",))),
    "file": OperationSpec("One FIT / TCX file (a folder works too)", _object({"path": SOURCE_PATH}, ("path",))),
    "gadgetbridge": OperationSpec("A Gadgetbridge database export (opened read-only)",
                                  _object({"path": SOURCE_PATH}, ("path",))),
    "connect_export": OperationSpec("Garmin Connect export JSON / CSV files, or a folder holding them",
                                    _object({"path": SOURCE_PATH}, ("path",))),
}
IMPORT_DESCRIPTION = (
    "Imports Garmin data into CarlEgid's local store, offline: source=usb (the plugged-in watch: a mounted drive, or "
    "an MTP mount listed in garmin.usb_paths), folder / file (FIT, TCX), gadgetbridge (its exported database), "
    "connect_export (Garmin Connect export JSON / CSV, file or folder). FIT / TCX files are copied into CarlEgid's "
    "data folder; the source files are never changed; a FIT / TCX file already imported is skipped. Online account "
    "sync: garmin_connect_sync.")
IMPORT_SCHEMA = _object({
    "source": {"type": "string", "enum": list(IMPORT_OPERATIONS),
               "description": "Where the data comes from (each source's arguments: find_tools 'garmin_import "
                              "<source>')"},
    "path": SOURCE_PATH,
}, ("source",))
IMPORT_ANNOTATIONS = ToolAnnotations(read_only_hint=False, open_world_hint=False)

# --------------------------------------------------------------------------- garmin_live
LIVE_PROPERTIES = {
    "action": {"type": "string", "enum": ["scan", "start", "status", "stop"], "default": "status",
               "description": "What to do (each action's arguments: find_tools 'garmin_live <action>')"},
    "channel": {"type": "string", "enum": ["ble", "ant"], "default": "ble",
                "description": "start: Bluetooth LE (needs device) or ANT+ (a USB stick)"},
    "device": {"type": "string", "description": "start, channel ble: the device address listed by action=scan"},
    "minutes": {"type": "number", "minimum": 0,
                "description": "start: session length, minutes (at most and, when omitted, the setting "
                               "garmin.live_max_minutes; 0: that setting)"},
    "announce_cues": {"type": "boolean", "default": False, "description": "start: show / speak the zone cues to the "
                                                                          "user"},
}
LIVE_OPERATIONS = {
    "scan": OperationSpec("8-second Bluetooth LE scan for heart-rate broadcasts"),
    "start": OperationSpec("Start a live session in the background (zones from the stored max / resting HR)",
                           _pick(LIVE_PROPERTIES, ("channel", "device", "minutes", "announce_cues"))),
    "status": OperationSpec("The running session's numbers"),
    "stop": OperationSpec("Stop the session and write its samples as a CSV in the chat's outputs folder"),
}
LIVE_DESCRIPTION = (
    "Live heart rate (and speed / cadence / power when broadcast) from the watch or a sensor: action=scan (Bluetooth "
    "LE devices), start (channel ble with a device address, uses bleak when installed; or ant, uses openant when "
    "installed; availability: see doctor), status, stop (writes a CSV in the chat's outputs folder). Zone cues "
    "reach Presence (the here-and-now note; shown / spoken to the user with announce_cues). Talks to local radio "
    "devices, not the internet.")
LIVE_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

# --------------------------------------------------------------------------- garmin_send_workout
SEND_DESCRIPTION = (
    "Sends a workout .fit written by garmin_workout to the watch: via=usb (copied into GARMIN/NewFiles of the one "
    "mounted watch, never replacing a file there; the watch installs it when unplugged) or via=connect (uploaded to "
    "Garmin Connect, online, with the user's OK for Garmin Connect; needs the .workout.json written next to the FIT; "
    "uses the garminconnect library when installed, availability: see doctor). The user confirms every call first.")
SEND_SCHEMA = _object({
    "file": {"type": "string", "description": "The workout .fit written by garmin_workout"},
    "via": {"type": "string", "enum": ["usb", "connect"], "description": "usb (the watch) or connect (Garmin Connect)"},
}, ("file", "via"))
SEND_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

# --------------------------------------------------------------------------- garmin_training
SPORT_FILTER = {"type": "string", "description": "Only activities of this sport, as stored (e.g. running, cycling)"}
TRAINING_PROPERTIES = {
    "view": {"type": "string", "enum": ["activities", "activity", "load", "zones", "records", "strength"],
             "default": "activities",
             "description": "What to show (each view's arguments: find_tools 'garmin_training <view>')"},
    "period": _period("30d"),
    "activity": ACTIVITY,
    "sport": SPORT_FILTER,
}
TRAINING_OPERATIONS = {
    "activities": OperationSpec("Activities of a period with duration, distance, average HR, TRIMP and totals",
                                _pick(TRAINING_PROPERTIES, ("period", "sport"))),
    "activity": OperationSpec("One activity: time in zones, Banister TRIMP, best efforts, strength sets, its file",
                              _pick(TRAINING_PROPERTIES, ("activity",), ("activity",))),
    "load": OperationSpec("Training load of today: acute (7-day) and chronic (42-day) EWMA of the daily TRIMP, their "
                          "balance, the 7:28 acute:chronic ratio"),
    "zones": OperationSpec("Heart-rate zones from the max / resting HR (setting garmin.zone_method)"),
    "records": OperationSpec("Best efforts per distance, longest distance and duration, most climb",
                             _pick(TRAINING_PROPERTIES, ("sport",))),
    "strength": OperationSpec("Strength sets of the period per exercise: sets, reps, volume, estimated 1RM (Epley)",
                              _pick(TRAINING_PROPERTIES, ("period",))),
}
TRAINING_DESCRIPTION = (
    "Training analysis computed by CarlEgid's code from the local Garmin store: view=activities, activity (zones, "
    "TRIMP, best efforts, strength sets), load (acute / chronic, ratio), zones, records, strength. Each view's "
    "arguments: find_tools 'garmin_training <view>'. Heart-rate limits come from the settings garmin.max_hr / "
    "resting_hr or the stored data. Health values (sleep, HRV...): garmin_health; new workouts: garmin_workout. "
    "Offline, read-only.")

# --------------------------------------------------------------------------- garmin_workout
RANGE = {"type": "array", "items": {"type": "number"}, "description": "[low, high]"}
TARGET_OBJECT = _object({
    "hr_zone": {"type": "integer", "description": "Heart-rate zone 1-5"},
    "power_zone": {"type": "integer", "description": "Power zone 1-7"},
    "hr": {**RANGE, "description": "Heart rate [low, high], bpm"},
    "power": {**RANGE, "description": "Power [low, high], W"},
    "cadence": {**RANGE, "description": "Cadence [low, high]"},
    "speed": {**RANGE, "description": "Speed [low, high], km/h"},
    "pace": {"type": "array", "items": {"type": "string"}, "description": "Pace ['m:ss', 'm:ss'] per km"},
})
TARGET = {"anyOf": [{"type": "string"}, TARGET_OBJECT],
          "description": "open, z3 (HR zone), 'hr 140-150' (bpm), 'pace 4:20-4:40' (min/km), 'speed 25-30' (km/h), "
                         "'power 200-250' (W), 'power z3', 'cadence 85-95'; omitted: open"}
STEP_PROPERTIES = {
    "type": {"type": "string",
             "enum": ["warmup", "active", "interval", "work", "recovery", "rest", "cooldown", "cool down"],
             "default": "active", "description": "Step type"},
    "duration": {"type": "string", "description": "90s, 10min, 1h, 1:30 (min:s), 400m, 2km, 1mi, 300kcal, 12 reps, "
                                                  "or lap (until the lap button; also when omitted)"},
    "target": TARGET,
    "exercise": {"type": "string", "description": "Strength: a FIT exercise category, e.g. squat, bench_press, "
                                                  "deadlift"},
    "weight_kg": {"type": "number", "minimum": 0, "maximum": 655, "description": "Strength: load, kg"},
    "name": {"type": "string", "description": "Step name"},
    "notes": {"type": "string", "description": "Step notes"},
}
STEP = _object(STEP_PROPERTIES)
STEP_OR_REPEAT = _object({
    **STEP_PROPERTIES,
    "repeat": {"type": "integer", "minimum": 1, "maximum": 99,
               "description": "A repeat block: how many times its steps run (blocks cannot be nested)"},
    "steps": {"type": "array", "items": STEP, "description": "The steps of a repeat block"},
})
STEP_OR_REPEAT["description"] = "A step, or a repeat block {repeat, steps}"
SPEC = _object({
    "name": {"type": "string", "description": "Workout name (first 39 characters kept)"},
    "sport": {"type": "string", "enum": list(SPORT_CODES), "default": "running", "description": "Sport"},
    "sub_sport": {"type": "string", "description": "FIT sub-sport, e.g. treadmill, trail, strength_training"},
    "steps": {"type": "array", "items": STEP_OR_REPEAT, "description": "The steps, at most 60 in all"},
}, ("steps",))
SPEC["description"] = "create: the workout"
WORKOUT_PROPERTIES = {
    "action": {"type": "string", "enum": ["create", "plan"], "default": "create",
               "description": "What to do (each action's arguments: find_tools 'garmin_workout <action>')"},
    "spec": SPEC,
    "goal": {"type": "string", "default": "base", "description": "plan: base, 5k, 10k, half or marathon (taper "
                                                                 "weeks before a race); another value plans base"},
    "weeks": {"type": "integer", "default": 8, "description": "plan: weeks (clamped to 1-30; 0: 8)"},
    "sessions_per_week": {"type": "integer", "default": 3,
                          "description": "plan: sessions per week (clamped to 2-7; 0: 3)"},
    "sport": {"type": "string", "default": "running", "description": "plan: sport of the sessions (also the filter "
                                                                     "of the recent activities)"},
    "start": {**DATE, "description": "plan: a day of the first week (plans start on its Monday; omitted: next "
                                     "Monday)"},
    "base_weekly_min": {"type": "number",
                        "description": "plan: current weekly minutes (0 or omitted: average of the last 4 weeks of "
                                       "that sport in the store; at least 60 is used)"},
    "fit_files": {"type": "boolean", "default": False, "description": "plan: also write the first week's workouts "
                                                                      "as FIT"},
}
WORKOUT_OPERATIONS = {
    "create": OperationSpec("Write one structured workout as a FIT file (+ .workout.json for Garmin Connect)",
                            _pick(WORKOUT_PROPERTIES, ("spec",), ("spec",))),
    "plan": OperationSpec("A periodised plan (+8% a week, every 4th week easier, taper) as CSV + .ics",
                          _pick(WORKOUT_PROPERTIES, ("goal", "weeks", "sessions_per_week", "sport", "start",
                                                     "base_weekly_min", "fit_files"))),
}
WORKOUT_DESCRIPTION = (
    "Coach for the Garmin watch, computed by CarlEgid's code: action=create writes a structured workout (steps with "
    "duration and target, repeat blocks) as a FIT file, read back and checked before saving, plus its "
    ".workout.json; action=plan computes a periodised plan from the user's recent volume as CSV + calendar .ics "
    "(optionally the first week as FIT files). Every file is NEW, in the chat's outputs folder. Each action's "
    "arguments: find_tools 'garmin_workout <action>'. To put a workout on the watch: garmin_send_workout. "
    "Offline.")
