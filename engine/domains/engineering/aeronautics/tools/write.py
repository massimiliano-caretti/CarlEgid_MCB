"""The AeroWriteTool tool."""

from __future__ import annotations

import asyncio
import csv
import io
import re
from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.domains.engineering.aeronautics import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.storage import output_names
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.aeronautics.tools.common import _errors, _outputs, _result, _settings, _track_points


def _new_file(context: ToolContext, stem: str, suffix: str) -> Path:
    return output_names.unique_output(_outputs(context), stem, suffix, fallback="preview", limit=80)


# --------------------------------------------------------------------------- #
# aero_write
# --------------------------------------------------------------------------- #

WRITE_KINDS = ("airfoil_dat", "avl", "mission", "kml", "csv")


def _write(kind: str, args: dict, source: Path | None, context: ToolContext) -> tuple[list[Path], dict]:
    from engine.domains.engineering.aeronautics import AeroError, airfoils, formats, logs, navigation, wings

    stem = str(args.get("filename") or "").strip()
    if kind == "airfoil_dat":
        name, coords = airfoils.coordinates(args.get("airfoil"), args.get("naca"), int(args.get("points") or 81))
        fmt = str(args.get("format") or "selig").lower()
        target = _new_file(context, stem or re.sub(r"\W+", "_", name).strip("_").lower(), ".dat")
        target.write_text(airfoils.write_dat(name, coords, fmt), encoding="utf-8")
        return [target], {"airfoil": name, "format": fmt, "points": len(coords), **airfoils.geometry(coords)}
    if kind == "avl":
        text = wings.avl_input(str(args.get("name") or "aircraft"), args.get("sref"), args.get("cref"),
                               args.get("bref"), args.get("surfaces") or [], float(args.get("mach") or 0),
                               args.get("xref") or (0.0, 0.0, 0.0), float(args.get("cdp") or 0))
        target = _new_file(context, stem or "aircraft", ".avl")
        target.write_text(text, encoding="utf-8")
        return [target], formats.avl_summary(text)
    if kind == "mission":
        fmt = str(args.get("format") or "plan")
        text = navigation.write_mission(args.get("waypoints") or [], args.get("altitude", "50 m"), args.get("home"),
                                        fmt, bool(args.get("takeoff", True)), bool(args.get("return_to_launch", True)),
                                        args.get("speed"))
        target = _new_file(context, stem or "mission", ".waypoints" if fmt == "waypoints" else ".plan")
        target.write_text(text, encoding="utf-8")
        stats = navigation.mission_stats(navigation.read_mission(text), args.get("speed") or "10 m/s")
        return [target], stats
    if kind == "kml":
        from engine.formats.geodata.kml import write_kml
        from engine.formats.geodata.model import GeoData, Track, TrackPoint

        if source is None:
            raise AeroError("give path: the IGC / .ulg / .bin file")
        with source.open("rb") as handle:
            track_kind = formats.detect(source, handle.read(8192))
        points = _track_points(source, track_kind, context)
        if not points:
            raise AeroError("no GPS fixes in this file")
        track = Track(name=source.stem, segments=[[TrackPoint(lat=p["lat"], lon=p["lon"], ele=p["alt"])
                                                   for p in points]])
        target = _new_file(context, stem or source.stem + "_track", ".kml")
        target.write_bytes(write_kml(GeoData(source_format=track_kind, name=source.stem, tracks=[track])))
        return [target], {"points": len(points), "source": track_kind}
    if kind == "csv":
        if source is None:
            raise AeroError("give path: the .ulg / .bin log")
        options = _settings(context)
        log = logs.read_log(source, int(options.max_log_rows), int(options.max_log_mb) * 1024 * 1024)
        topic = str(args.get("topic") or "")
        if not topic:
            raise AeroError("give the log topic (aero_file lists them)")
        table = logs.table(log, topic, args.get("fields"))
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(table["columns"])
        writer.writerows(table["rows"])
        target = _new_file(context, stem or f"{source.stem}_{topic}", ".csv")
        target.write_text(buffer.getvalue(), encoding="utf-8")
        return [target], {"topic": topic, "columns": table["columns"], "rows": len(table["rows"]),
                          "decimated_every": table["decimated_every"]}
    raise AeroError(f"kind: one of {', '.join(WRITE_KINDS)}")


class AeroWriteTool(DomainTool):
    name = "aero_write"
    group = "documents"
    read_only = False                   # writes NEW files in the chat's outputs folder (never overwrites)
    description = (
        "Writes aeronautics files as new files in the chat's outputs folder (an existing name gets a numbered "
        "suffix, nothing is overwritten): airfoil_dat (coordinates of a NACA or given airfoil), avl (AVL geometry "
        "from surfaces and sections), mission (QGroundControl .plan or .waypoints), kml (the GPS track of the IGC / "
        ".ulg / .bin file given as path), csv (one topic of the .ulg / .bin log given as path). Each kind's "
        "arguments: find_tools 'aero_write <kind>'. Reading files: aero_file.")
    input_schema = {"type": "object", "properties": {
        "kind": {"type": "string", "enum": list(WRITE_KINDS), "description": "What to write"},
        "path": {"type": "string", "description": "The source file of kml / csv"},
        "args": {"type": "object", "description": "The kind's arguments (filename optional)"}}, "required": ["kind"]}
    operation_key = "kind"
    operations = tool_specs.WRITE_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
    path_scope = PATH_SCOPE_READ        # the source file is only read; the new file goes to the outputs folder
    path_arguments = ("path",)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Aeronautics: write a {kind} file in the chat's outputs folder", kind=str(arguments.get("kind") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        kind = str(arguments.get("kind") or "").strip().lower()
        if kind not in WRITE_KINDS:
            return ToolResult.failure(f"unknown kind {kind!r}: one of {', '.join(WRITE_KINDS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        source = None
        if str(arguments.get("path") or "").strip():
            source = resolve_target(str(arguments["path"]).strip(), self.path_base(context))
            if not source.is_file():
                return ToolResult.failure(f"file not found: {source}")
        try:
            files, data = await asyncio.to_thread(_write, kind, dict(args), source, context)
        except (*_errors(), OSError) as exc:
            return ToolResult.failure(f"not written: {exc}")
        return _result(f"aeronautics {kind} file", data, [], files)
