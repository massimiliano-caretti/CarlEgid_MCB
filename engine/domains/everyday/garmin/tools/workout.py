"""The GarminWorkoutTool tool."""

from __future__ import annotations

import asyncio
import json
import re
import struct
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.media.subtitles import unique_output

from engine.domains.everyday.garmin.tools.common import _GarminTool, _outputs, store_for, today_of
from engine.domains.everyday.garmin.tools.tool_schemas import (
    OFFLINE_WRITE, WORKOUT_DESCRIPTION, WORKOUT_OPERATIONS, WORKOUT_PROPERTIES)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Coach: workouts, plans, delivery to the watch
# --------------------------------------------------------------------------- #

def _ics(plan: dict) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//Garmin plan//EN"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for week in plan["weeks"]:
        for session in week["sessions"]:
            day = session["date"].replace("-", "")
            following = (date.fromisoformat(session["date"]) + timedelta(days=1)).isoformat().replace("-", "")
            lines += ["BEGIN:VEVENT", f"UID:carlegid-plan-{day}-{session['kind']}@carlegid", f"DTSTAMP:{stamp}",
                      f"DTSTART;VALUE=DATE:{day}", f"DTEND;VALUE=DATE:{following}",
                      f"SUMMARY:{session['workout']['name']} ({plan['sport']})",
                      f"DESCRIPTION:Week {week['week']}\\, {session['minutes']} min {session['kind']}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


class GarminWorkoutTool(_GarminTool):
    name = "garmin_workout"
    read_only = False
    description = WORKOUT_DESCRIPTION
    input_schema = {"type": "object", "properties": WORKOUT_PROPERTIES}
    operation_key = "action"
    operations = WORKOUT_OPERATIONS
    annotations = OFFLINE_WRITE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._run, arguments, context)

    def _write(self, spec: dict, outputs: Path) -> tuple[Path, list[str]]:
        from engine.domains.everyday.garmin.workouts import describe_steps, fit_steps, workout_fit

        from engine.domains.everyday.garmin.workouts import WorkoutError
        from engine.formats.geodata.fit import FitError, parse_fit

        data = workout_fit(spec)
        steps = fit_steps(spec.get("steps") or [])
        # read back with CarlEgid's own FIT reader before the file is written: the steps the watch will see
        try:
            fit = parse_fit(data)
        except FitError as exc:
            raise WorkoutError(f"the written workout does not read back: {exc}") from exc
        if not fit.crc_ok or len(fit.of("workout_step")) != len(steps):
            raise WorkoutError("the written workout does not read back with the same steps: not saved")
        stem = re.sub(r"[^\w-]+", "_", str(spec.get("name") or "workout"))[:40] or "workout"
        target = unique_output(outputs, f"workout_{stem}", ".fit")
        target.write_bytes(data)
        target.with_suffix(".workout.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
        return target, describe_steps(steps)

    def _run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.garmin import workouts

        outputs = _outputs(context)
        action = str(arguments.get("action") or "create")
        try:
            if action == "create":
                spec = arguments.get("spec")
                if not isinstance(spec, dict):
                    return ToolResult.failure("spec must be an object with name, sport and steps")
                target, lines = self._write(spec, outputs)
                return ToolResult("\n".join([f"Workout FIT written: {target} ({len(lines)} steps; read back with "
                                             "CarlEgid's FIT reader: same steps, CRC valid)"] + lines + [
                    "To put it on the watch: garmin_send_workout (USB or Garmin Connect, after the user's OK)."]),
                    files=[target])
            if action != "plan":
                return ToolResult.failure("action must be create or plan")
            services: SettingsView = context.services
            store = store_for(services.settings)
            self.mark(context)
            sport = str(arguments.get("sport") or "running")
            base = arguments.get("base_weekly_min")
            base_note = "given"
            if not base:
                today = today_of(store)
                from engine.domains.everyday.garmin.analysis import day_start

                recent = store.activities(day_start(today - timedelta(days=28), store), None, sport)
                base = sum(a.get("duration_s") or 0 for a in recent) / 60 / 4
                base_note = f"average of the last 4 weeks of {sport} ({len(recent)} activities)"
            start = date.fromisoformat(str(arguments.get("start"))[:10]) if arguments.get("start") else \
                today_of(store) + timedelta(days=7 - today_of(store).weekday())
            plan = workouts.plan(str(arguments.get("goal") or "base"), int(arguments.get("weeks") or 8),
                                 int(arguments.get("sessions_per_week") or 3), float(base), start, sport)
            stem = f"plan_{plan['goal']}_{plan['weeks'][0]['start']}"
            csv_path = unique_output(outputs, stem, ".csv")
            rows = ["week,date,kind,minutes,workout"] + [
                f"{w['week']},{s['date']},{s['kind']},{s['minutes']},\"{s['workout']['name']}\""
                for w in plan["weeks"] for s in w["sessions"]]
            csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
            ics_path = unique_output(outputs, stem, ".ics")
            ics_path.write_text(_ics(plan), encoding="utf-8")
            files = [csv_path, ics_path]
            lines = [f"Plan {plan['goal']} ({sport}), base {plan['base_weekly_min']} min/week ({base_note}); rules: "
                     f"{plan['rules']}."]
            lines += [f"- week {w['week']} from {w['start']}: {w['minutes']} min — " + ", ".join(
                f"{s['date'][5:]} {s['kind']} {s['minutes']}min" for s in w["sessions"]) for w in plan["weeks"]]
            if arguments.get("fit_files"):
                for session in plan["weeks"][0]["sessions"]:
                    target, _ = self._write(session["workout"], outputs)
                    files.append(target)
            lines.append("Written: " + ", ".join(str(f) for f in files))
            return ToolResult("\n".join(lines), files=files)
        except (workouts.WorkoutError, ValueError, ArithmeticError, struct.error) as exc:
            return ToolResult.failure(str(exc) if isinstance(exc, workouts.WorkoutError)
                                      else f"workout not written: {type(exc).__name__}: {exc}")
