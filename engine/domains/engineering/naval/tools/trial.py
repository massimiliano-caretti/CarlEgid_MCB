"""The NavalTrialTool tool."""

from __future__ import annotations

import asyncio


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.naval.tools.common import _errors, _input_path, _read_text, _result
from engine.core.service_views import SettingsView


def _agent():
    from engine.domains.engineering.naval.agent import AGENT

    return AGENT
N2K_SUFFIXES = (".n2k", ".can", ".candump", ".ydr", ".yd")


class NavalTrialTool(DomainTool):
    name = "naval_trial"
    group = "science"
    read_only = True
    path_scope = "file_read"
    description = (
        "Sea trial analysis of a log file, computed by CarlEgid's code: NMEA 0183 (.nmea / .log / .txt with RMC, "
        "VTG, RPM sentences, checksums checked) or a GPX track. Finds steady runs (course within tolerance_deg for "
        "at least min_seconds) and pairs reciprocal runs to cancel the current: speed through water, current, mean "
        "rpm. NMEA 2000 binary logs are refused: convert them to NMEA 0183 or GPX first. Reads the file only."
    )
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "NMEA 0183 log or GPX file"},
        "tolerance_deg": {"type": "number", "description": "Course tolerance of a run, degrees", "default": 15},
        "min_seconds": {"type": "number", "description": "Shortest run, seconds", "default": 60},
        "min_speed_kn": {"type": "number", "description": "Samples slower than this are ignored, knots",
                         "default": 1}},
        "required": ["path"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.domains.engineering.naval import trials

        try:
            path = _input_path(arguments, context)
            if path is None:
                return ToolResult.failure("path is required")
            suffix = path.suffix.lower()
            if suffix in N2K_SUFFIXES:
                services: SettingsView = context.services
                problem = dependencies.require(_agent(), ["canboat"], services.settings)
                if problem:
                    return ToolResult.failure(problem)
                return ToolResult.failure("NMEA 2000 logs are binary CAN frames: convert the log to NMEA 0183 or "
                                          "GPX (canboat's analyzer, or the chartplotter's export) and analyse that")
            await context.status(msg("Naval architecture: analysing the sea trial"))
            if suffix == ".gpx":
                parsed = await asyncio.to_thread(lambda: trials.from_gpx(path.read_bytes()))
            else:
                parsed = await asyncio.to_thread(lambda: trials.parse_nmea(_read_text(path)))
            data = await asyncio.to_thread(trials.runs, parsed["samples"],
                                           float(arguments.get("tolerance_deg") or 15),
                                           float(arguments.get("min_seconds") or 60),
                                           float(arguments.get("min_speed_kn") or 1))
        except _errors() as exc:
            return ToolResult.failure(f"not analysed: {exc}")
        data["file"] = path.name
        data["log"] = parsed["stats"]
        data["start"] = parsed["start"]
        return _result("sea trial", data, [])
