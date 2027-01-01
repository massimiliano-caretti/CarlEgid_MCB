"""The GarminSendWorkoutTool tool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target

from engine.domains.everyday.garmin.tools.common import _GarminTool, _agent, garmin_settings
from engine.domains.everyday.garmin.tools.tool_schemas import SEND_ANNOTATIONS, SEND_DESCRIPTION, SEND_SCHEMA
from engine.core.service_views import SettingsView


class GarminSendWorkoutTool(_GarminTool):
    name = "garmin_send_workout"
    read_only = False
    path_scope = PATH_SCOPE_READ
    path_arguments = ("file",)
    description = SEND_DESCRIPTION
    input_schema = SEND_SCHEMA
    annotations = SEND_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True                                         # it acts on the watch / the account: always the dialog

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        return "Garmin Connect (garmin.com)" if arguments.get("via") == "connect" else ""

    def permission_summary(self, arguments: dict) -> str:
        where = "Garmin Connect (online)" if arguments.get("via") == "connect" else "the watch over USB (GARMIN/NewFiles)"
        return msg("Send the workout {file} to {where}", file=Path(str(arguments.get("file") or "")).name, where=where)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.garmin import usb
        from engine.formats.geodata.fit import FitError, parse_fit

        services: SettingsView = context.services
        settings = services.settings
        path = resolve_target(str(arguments.get("file") or ""), context.code_root)
        if path.suffix.lower() != ".fit" or not path.is_file():
            return ToolResult.failure("file must be an existing workout .fit")
        try:
            fit = parse_fit(path.read_bytes())
        except (FitError, OSError) as exc:
            return ToolResult.failure(f"not a FIT file: {exc}")
        if not fit.of("workout_step"):
            return ToolResult.failure("this FIT file is not a workout (no workout steps)")
        if arguments.get("via") == "usb":
            watches = await asyncio.to_thread(usb.find_watches, list(garmin_settings(settings).usb_paths or []))
            if not watches:
                return ToolResult.failure("No Garmin watch mounted over USB (see garmin_import source=usb for how to "
                                          "mount MTP models).")
            if len(watches) > 1:
                return ToolResult.failure("More than one Garmin device mounted: " + "; ".join(w.label() for w in watches)
                                          + ". Unplug the others.")
            target = await asyncio.to_thread(usb.send_workout, path, watches[0])
            return ToolResult(f"Copied to {target}. The watch installs it when it is unplugged (Training > Workouts).")
        if arguments.get("via") != "connect":
            return ToolResult.failure("via must be usb or connect")
        from engine.domains.framework import dependencies, online
        from engine.domains.everyday.garmin.agent import CONNECT
        from engine.domains.everyday.garmin.connect import ConnectError, ConnectSession
        from engine.domains.everyday.garmin.workouts import WorkoutError, connect_workout

        problem = dependencies.require(_agent(), ["garminconnect"], settings)
        if problem:
            return ToolResult.failure(problem)
        sidecar = path.with_suffix(".workout.json")
        if not sidecar.is_file():
            return ToolResult.failure("the workout's .workout.json (written next to the FIT by garmin_workout) is "
                                      "missing: create the workout again with garmin_workout")
        try:
            workout = connect_workout(json.loads(sidecar.read_text(encoding="utf-8")))
        except (WorkoutError, ValueError) as exc:
            return ToolResult.failure(f"workout not converted: {exc}")
        refusal = await online.ensure_online(context, CONNECT, f"upload the workout {workout['workoutName']}")
        if refusal:
            return ToolResult.failure(refusal)
        session = ConnectSession(settings.paths.data_dir, getattr(self, "library", None))
        try:
            state = await asyncio.to_thread(session.login, "")
            if state == "needs_mfa":
                return ToolResult.failure("Garmin asked for a verification code: run garmin_connect_sync with the "
                                          "user's mfa_code first, then send again.")
            await asyncio.to_thread(session.upload_workout, workout)
        except ConnectError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"Workout {workout['workoutName']!r} uploaded to Garmin Connect; it reaches the watch at "
                          "its next sync (schedule it in the Connect app if needed).")
