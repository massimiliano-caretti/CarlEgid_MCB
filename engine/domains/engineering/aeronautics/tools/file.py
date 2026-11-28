"""The AeroFileTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any


from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.domains.engineering.aeronautics import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.aeronautics.tools.common import _errors, _read_text, _result, _settings, _track_points


def _read_file(path: Path, other: Path | None, args: dict, context: ToolContext) -> tuple[Any, list[str]]:
    from engine.domains.engineering.aeronautics import AeroError, airfoils, formats, logs, navigation, wings, windtunnel

    with path.open("rb") as handle:
        head = handle.read(8192)
    kind = str(args.get("kind") or formats.detect(path, head))
    notes = [f"file kind: {kind}"]
    if kind in ("ulog", "dataflash"):
        options = _settings(context)
        log = logs.read_log(path, int(options.max_log_rows), int(options.max_log_mb) * 1024 * 1024)
        if args.get("topic"):
            data = logs.table(log, str(args["topic"]), args.get("fields"), limit=2000)
            data["rows"] = data["rows"][:200]
            notes.append("rows shortened to 200 here: aero_write csv writes the whole table")
            return data, notes
        if args.get("parameters"):
            wanted = [str(p) for p in args["parameters"]]
            return {"parameters": {k: log.parameters.get(k) for k in wanted}}, notes
        return logs.summary(log), notes
    if kind == "tlog":
        raise AeroError("MAVLink .tlog logs need pymavlink: use run_python with pymavlink.mavutil if it is "
                        "installed, else ask the user to install it")
    if kind in ("vsp3", "cgns", "su2_mesh", "su2_cfg"):
        raise AeroError(f"{kind}: read it with its program (OpenVSP, SU2, cgnslib) through run_python / aero_run")
    text = _read_text(path)
    if kind == "airfoil":
        parsed = airfoils.read_dat(text)
        return {"name": parsed["name"], "format": parsed["format"], "points": len(parsed["coords"]),
                **airfoils.geometry(parsed["coords"])}, notes
    if kind == "xfoil_polar":
        data = airfoils.read_polar(text, args.get("linear_range_deg") or (-4.0, 6.0))
        data.pop("_columns", None)
        return data, notes
    if kind == "igc":
        data = navigation.read_igc(text)
        data.pop("_fixes", None)
        if other is not None:
            spaces = navigation.read_openair(_read_text(other))
            data["airspace_check"] = navigation.airspace_check(spaces["_spaces"], _track_points(path, kind, context))
        return data, notes
    if kind == "openair":
        data = navigation.read_openair(text)
        if other is not None:
            with other.open("rb") as handle:
                track_kind = formats.detect(other, handle.read(8192))
            data["airspace_check"] = navigation.airspace_check(data["_spaces"], _track_points(other, track_kind,
                                                                                              context))
        data.pop("_spaces", None)
        return data, notes
    if kind == "mission":
        mission = navigation.read_mission(text, path.name)
        return {**navigation.mission_stats(mission, args.get("speed", "10 m/s"), args.get("power"),
                                           args.get("battery_energy")),
                "items_list": mission["items"][:100]}, notes
    if kind == "avl":
        return formats.avl_summary(text), notes
    if kind == "avl_output":
        return wings.parse_avl(text), notes
    if kind == "jsbsim":
        return formats.jsbsim_summary(text), notes
    if kind == "metar":
        return [navigation.decode_metar(line) for line in text.splitlines() if line.strip()][:50], notes
    if kind == "taf":
        return navigation.decode_taf(text), notes
    if kind in ("csv", "polar_table") or path.suffix.lower() in (".csv", ".tsv", ".xlsx", ".xls"):
        from engine.domains.science.physics.experiment import read_columns

        columns = args.get("columns") or {}
        names = [columns.get(k) for k in ("alpha", "CL", "CD", "Cm") if columns.get(k)]
        if not names:
            raise AeroError("wind-tunnel table: give columns {alpha, CL, CD?, Cm?} with the column names")
        table = read_columns(path, names)
        keys = [k for k in ("alpha", "CL", "CD", "Cm") if columns.get(k)]
        series = {k: table["columns"][header] for k, header in zip(keys, table["header"])}
        result = windtunnel.analyse_polar(series["alpha"], series["CL"], series.get("CD"), series.get("Cm"),
                                          args.get("aspect_ratio"), args.get("naca"),
                                          args.get("linear_range_deg") or (-4.0, 6.0))
        return result, notes
    raise AeroError(f"{path.name}: not a recognised aeronautical file (give kind: airfoil, xfoil_polar, ulog, "
                    "dataflash, igc, openair, mission, avl, avl_output, jsbsim, metar, taf, csv)")


class AeroFileTool(DomainTool):
    name = "aero_file"
    group = "science"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "other_path")
    description = (
        "Reads an aeronautical file and reports the figures CarlEgid's code computes from it: airfoil .dat (Selig / "
        "Lednicer: thickness, camber), XFOIL polar (clmax, stall, lift slope, best L/D), PX4 .ulg / ArduPilot .bin "
        "flight log (summary: duration, errors, battery, height, speed, vibration, GPS track; or one topic's "
        "columns and statistics, or parameters), IGC track (duration, heights, climb rates, distances), OpenAir "
        "airspace, QGroundControl .plan / .waypoints (distance, time, energy), AVL .avl and its outputs, JSBSim "
        "XML, METAR / TAF text, CSV wind-tunnel table. other_path: the OpenAir file for a track (or the track for "
        "an OpenAir file): the airspaces the track enters. MAVLink .tlog, OpenVSP and SU2 files are not read here. "
        "Reads only; to write files use aero_write, to draw aero_plot.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The file to read"},
        "other_path": {"type": "string", "description": "OpenAir airspace file for a track, or a track (IGC / "
                                                        ".ulg / .bin) for an OpenAir file"},
        "args": tool_specs.FILE_ARGS},
        "required": ["path"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Aeronautics: read {path}", path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("give the file path")
        path = resolve_target(raw, self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        other = None
        if str(arguments.get("other_path") or "").strip():
            other = resolve_target(str(arguments["other_path"]).strip(), self.path_base(context))
            if not other.is_file():
                return ToolResult.failure(f"file not found: {other}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Aeronautics: reading {name}", name=path.name))
        try:
            data, notes = await asyncio.to_thread(_read_file, path, other, dict(args), context)
        except (*_errors(), OSError) as exc:
            return ToolResult.failure(f"not read: {exc}")
        return _result(f"aeronautics file {path.name}", data, [], notes=notes)
