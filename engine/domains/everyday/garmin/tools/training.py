"""The GarminTrainingTool tool."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.everyday.garmin.tools.common import (
    EMPTY_STORE,
    _GarminTool,
    _find_activity,
    _finish,
    _is_empty,
    _limits,
    garmin_settings,
    store_for,
    today_of,
)
from engine.domains.everyday.garmin.tools.tool_schemas import (
    OFFLINE_READ, TRAINING_DESCRIPTION, TRAINING_OPERATIONS, TRAINING_PROPERTIES)
from engine.core.service_views import SettingsView


class GarminTrainingTool(_GarminTool):
    name = "garmin_training"
    read_only = True
    description = TRAINING_DESCRIPTION
    input_schema = {"type": "object", "properties": TRAINING_PROPERTIES}
    operation_key = "view"
    operations = TRAINING_OPERATIONS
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
        view = str(arguments.get("view") or "activities")
        limits = _limits(store, settings, today)
        method = garmin_settings(settings).zone_method
        zone_list = analysis.zones(limits, method)
        limits_line = (f"Max HR {limits['max_hr']:.0f} ({limits['max_source']}); resting HR "
                       + (f"{limits['rest_hr']:.0f} ({limits['rest_source']})" if limits.get("rest_hr") else "unknown")
                       if limits.get("max_hr") else "Max HR unknown: set garmin.max_hr or import activities / profile")
        try:
            if view == "zones":
                lines = [limits_line, f"Zones ({method}):"]
                lines += [f"- zone {z}: {low:.0f}-{high:.0f} bpm" for z, low, high in zone_list]
                return _finish(context, "\n".join(lines))
            if view == "load":
                status = analysis.load_status(store, today, limits)
                acwr = f"{status['acwr']:.2f}" if status["acwr"] else "n/a"
                return _finish(context, "\n".join([
                    limits_line, "Banister TRIMP load (computed from each activity's heart rate):",
                    f"- acute (7-day EWMA) {status['acute']:.1f}, chronic (42-day EWMA) {status['chronic']:.1f}, "
                    f"balance {status['balance']:+.1f}",
                    f"- last 7 days TRIMP {status['week_trimp']:.0f}, minutes {status['week_minutes']:.0f}; "
                    f"acute:chronic ratio (7:28) {acwr} (about 0.8-1.3 is the usual range in sport-science studies)"]))
            if view == "records":
                data = analysis.records(store, str(arguments.get("sport") or ""))
                lines = ["Personal records (computed from the stored activities):"]
                lines += [f"- {name}: {analysis.fmt_duration(seconds)} ({when})"
                          for name, (seconds, when) in data["best_efforts"].items()]
                for key, label, scale, unit in (("longest_distance", "longest distance", 1, "m"),
                                                ("longest_duration", "longest duration", None, ""),
                                                ("most_climb", "most climb", 1, "m")):
                    if data[key]:
                        value, when, sport = data[key]
                        shown = analysis.fmt_duration(value) if scale is None else f"{value / scale:.0f} {unit}"
                        lines.append(f"- {label}: {shown} ({sport}, {when})")
                return _finish(context, "\n".join(lines))
            first, last, label = analysis.parse_period(arguments.get("period") or "30d", today)
            if view == "strength":
                data = analysis.strength_summary(store, first, last)
                if not data:
                    return ToolResult(f"No strength sets stored for {label}.")
                lines = [f"Strength {label} (sets from the watch's FIT files; 1RM estimated with Epley):"]
                for name, entry in sorted(data.items(), key=lambda item: -item[1]["volume_kg"]):
                    lines.append(f"- {name}: {entry['sets']} sets, {entry['reps']} reps, volume {entry['volume_kg']:.0f} kg"
                                 + (f", heaviest {entry['heaviest_kg']:g} kg, est. 1RM {entry['best_1rm_kg']:g} kg"
                                    if entry["best_1rm_kg"] else ""))
                return _finish(context, "\n".join(lines))
            if view == "activity":
                activity = _find_activity(store, str(arguments.get("activity") or ""))
                if activity is None:
                    return ToolResult.failure("activity not found: give its id (act:...) or a date YYYY-MM-DD")
                return _finish(context, self._activity_text(store, activity, limits, zone_list, limits_line))
            items = store.activities(analysis.day_start(first, store), analysis.day_start(last + timedelta(days=1), store),
                                     str(arguments.get("sport") or ""))
            lines = [f"{len(items)} activities {label}:"]
            for activity in items[:200]:
                load = analysis.trimp(activity.get("hr_seconds") or {}, limits.get("rest_hr"), limits.get("max_hr"),
                                      limits.get("gender") or "")
                when = datetime.fromtimestamp(activity["start"], store.zone).strftime("%Y-%m-%d %H:%M")
                distance = f", {activity['distance_m']:.0f} m" if activity.get("distance_m") else ""
                lines.append(f"- {activity['id']} {when} {activity.get('sport') or '-'} "
                             f"{analysis.fmt_duration(activity.get('duration_s'))}{distance}"
                             + (f", avg HR {activity['avg_hr']:.0f}" if activity.get("avg_hr") else "")
                             + (f", TRIMP {load:.0f}" if load else ""))
            total = sum(a.get("duration_s") or 0 for a in items) / 3600
            lines.append(f"Total time {total:.1f} h, distance {sum(a.get('distance_m') or 0 for a in items):.0f} m")
            return _finish(context, "\n".join(lines))
        except ValueError as exc:
            return ToolResult.failure(str(exc))

    @staticmethod
    def _activity_text(store, activity, limits, zone_list, limits_line) -> str:
        from engine.domains.everyday.garmin import analysis

        when = datetime.fromtimestamp(activity["start"], store.zone).strftime("%Y-%m-%d %H:%M")
        lines = [f"{activity['id']} {when} {activity.get('sport') or '-'} {activity.get('name') or ''}".strip(),
                 f"- duration {analysis.fmt_duration(activity.get('duration_s'))}"
                 + (f", distance {activity['distance_m']:.0f} m" if activity.get("distance_m") else "")
                 + (f", avg / max HR {activity.get('avg_hr') or '-'} / {activity.get('max_hr') or '-'}")
                 + (f", climb {activity['ascent_m']:.0f} m" if activity.get("ascent_m") else "")
                 + (f", calories {activity['calories']:.0f}" if activity.get("calories") else "")]
        if activity.get("training_effect"):
            lines.append(f"- training effect (the watch's) aerobic {activity['training_effect']:.1f}"
                         + (f", anaerobic {activity['anaerobic_effect']:.1f}" if activity.get("anaerobic_effect") else ""))
        histogram = activity.get("hr_seconds") or {}
        if histogram and zone_list:
            seconds = analysis.time_in_zones(histogram, zone_list)
            total = sum(seconds.values()) or 1
            lines.append(limits_line)
            lines.append("- time in zones: " + ", ".join(
                f"{'below Z1' if z == 0 else f'Z{z}'} {analysis.fmt_duration(s)} ({s / total:.0%})"
                for z, s in seconds.items() if s))
            load = analysis.trimp(histogram, limits.get("rest_hr"), limits.get("max_hr"), limits.get("gender") or "")
            if load:
                lines.append(f"- Banister TRIMP {load:.0f}")
        for distance, seconds in (activity.get("best_efforts") or {}).items():
            label = analysis.RECORD_LABELS.get(distance, f"{distance} m")
            lines.append(f"- best {label}: {analysis.fmt_duration(seconds)}")
        sets = store.strength_sets([activity["id"]])
        if sets:
            lines.append("- strength sets: " + "; ".join(
                f"{s['exercise']} {s.get('reps') or '?'} x {s.get('weight_kg') or 0:g} kg" for s in sets[:40]))
        if activity.get("file"):
            lines.append(f"- FIT / TCX file: {activity['file']} (inspect_file draws the map and charts; "
                         "garmin_export kind=route writes GPX / KML / GeoJSON)")
        return "\n".join(lines)
