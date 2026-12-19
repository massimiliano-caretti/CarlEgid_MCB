"""
Geographic files: create_geo_file, convert_geo_file, and the reading used by inspect_file / summarize_document /
attachments (engine/formats/geodata).

Reading (inspect_geo): GeoJSON, TopoJSON, WKT, GPX, KML / KMZ and ESRI Shapefiles (.shp with its .dbf / .shx / .prj)
are parsed by CarlEgid's own readers (convert_geo_file also reads a CSV / TSV with coordinate or WKT columns): features with their attributes, tracks and routes with length (haversine), elevation gain /
loss, duration and moving time, the bounding box, and a map preview PNG drawn in a plain equirectangular projection
(no map tiles are downloaded: the preview has no background map). Sport files (FIT, TCX: engine/formats/geodata/fit.py,
engine/formats/geodata/sport.py) add the activity summary (distance, time, pace or speed, heart rate, power, cadence, climb,
laps) and a charts PNG (elevation, heart rate, speed / pace, power, cadence); GPX tracks with elevation or sensor
values get the charts too.

Writing: create_geo_file builds a file from what the model gives (GeoJSON, or a simple form with waypoints / tracks /
lines / polygons in {"lat", "lon"}); convert_geo_file reads a file and writes it in other formats. Both write into the
chat's outputs folder (never overwriting an earlier file) and say what the target format cannot hold (GPX has no
polygons, a shapefile keeps no times...). Like create_document they only write into the chat's own folder (policy in
settings.yaml: tool_policies).

These tools are NOT core tools: engine/agents/tool_choice/tool_selector/ offers them only when the request names a geographic
format or a GPS track (several languages), never through the semantic extras, so the prompt of unrelated turns stays
byte-identical.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.core.service_views import SettingsView

NO_TILES_NOTE = "The map preview is CarlEgid's own drawing (plain projection, no background map: nothing downloaded)."


def geo_settings(settings):
    """The geo section of the settings (defaults when absent, e.g. in a test's settings object)."""
    from engine.core.settings import GeoSettings

    return getattr(settings, "geo", None) or GeoSettings()


def is_geo_input(path: Path, tables: bool = False) -> bool:
    """
    A file inspect_geo reads (geographic formats; sport files are added by engine/formats/geodata/sport.py);
    tables=True also takes a .csv / .tsv, read through its coordinate or WKT columns (convert_geo_file).
    """
    from engine.formats.geodata.files import TABLE_SUFFIXES, is_geo_file

    return is_geo_file(path) or (tables and Path(path).suffix.lower() in TABLE_SUFFIXES)


def read_limited(path: Path, settings):
    from engine.formats.geodata.files import read_geo

    return read_geo(path, max_bytes=max(1, int(settings.max_file_mb)) * 1024 * 1024, max_points=int(settings.max_points))


def _stem(text: str) -> str:
    return re.sub(r"[^\w\-]+", "_", text).strip("_")[:80] or "map"


def _preview(data, target: Path, settings, title: str = "") -> tuple[list[Path], str]:
    """
    The map PNG (when the data has coordinates) and, for activities and tracks with elevation / sensor values, the
    charts PNG next to it (<stem>_charts.png); returns (files, lines for the result).
    """
    from engine.formats.geodata.measure import bbox
    from engine.formats.geodata.render import map_preview
    from engine.formats.geodata.sport import activity_charts, has_series

    from engine.security.guards.user_files import render_preview

    files: list[Path] = []
    lines: list[str] = []
    charts = target.with_name(target.name.replace("_map.png", "_charts.png"))
    if bbox(data) is not None:
        try:
            # Rendered in a temporary folder, delivered only where it replaces nothing different (deletion guard)
            target = render_preview(target, lambda out: map_preview(data, out, int(settings.preview_px), title))
            files.append(target)
            lines.append(f"Map preview: {target}")
        except (OSError, ValueError, MemoryError) as exc:
            lines.append(f"(No map preview: {exc})")
    if has_series(data):
        try:
            charts = render_preview(charts, lambda out: activity_charts(data, out, int(settings.preview_px)))
            files.append(charts)
            lines.append(f"Charts: {charts}")
        except (OSError, ValueError, MemoryError) as exc:
            lines.append(f"(No charts: {exc})")
    return files, "\n".join(lines) or "(No map preview: no coordinates)"


async def inspect_geo(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + map preview of a geographic file (used by inspect_file and summarize_document)."""
    from engine.formats.geodata.files import describe
    from engine.formats.geodata.model import GeoError

    services: SettingsView = context.services
    settings = geo_settings(services.settings)
    try:
        data = await asyncio.to_thread(read_limited, path, settings)
    except (GeoError, OSError) as exc:
        return ToolResult.failure(f"geographic file not read: {exc}")
    text = describe(data, int(settings.max_listed), path.name)
    files: list[Path] = []
    if preview:
        outputs = context.workspace / "outputs"
        made, line = await asyncio.to_thread(_preview, data, outputs / f"{_stem(path.stem)}_map.png", settings)
        files += made
        text += f"\n{line}\n{NO_TILES_NOTE}" if any("_map" in f.name for f in made) else f"\n{line}"
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


def _formats(arguments: dict, default: str) -> list[str]:
    raw = arguments.get("formats", arguments.get("format"))
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,\s]+", raw) if part]
    return [str(item) for item in raw] if isinstance(raw, list) and raw else [default]


def write_all(data, formats: list[str], outputs: Path, stem: str) -> tuple[list[Path], list[str], list[str]]:
    """Writes data in every format; returns (files, notes, errors). Never overwrites an existing file."""
    from engine.formats.geodata.files import WRITE_FORMATS, free_stem, normalise_format, write_geo
    from engine.formats.geodata.model import GeoError

    files: list[Path] = []
    notes: list[str] = []
    errors: list[str] = []
    for name in formats:
        try:
            fmt = normalise_format(name)
            suffixes = (".shp", ".shx", ".dbf", ".prj", ".cpg") if fmt == "shp" else (WRITE_FORMATS[fmt],)
            written, format_notes = write_geo(data, fmt, outputs / free_stem(outputs, stem, suffixes))
        except (GeoError, OSError) as exc:
            errors.append(f"{name}: {exc}")
            continue
        files += written
        notes += [f"{fmt}: {note}" for note in format_notes]
    return files, notes, errors


def _formats_schema(omitted: str) -> dict:
    # No enum: write_all() reports an unknown format and writes the others (normalise_format: any case, aliases)
    return {"type": ["array", "string"], "items": {"type": "string"}, "default": [omitted],
            "description": "gpx, geojson, kml, kmz, shp, tcx (needs times); list or comma-separated"}


# GeoJSON, or the simple form engine/formats/geodata/files.py from_spec reads (its errors name the bad item); the
# waypoints / tracks / lines / polygons shapes are stated in the description, from_spec checks them
GEO_DATA = {
    "type": "object",
    "description": "GeoJSON (lon first) or {name, waypoints: [pt], tracks: [{name, points: [pt], kind?: route}], "
                   "lines, polygons: [{name, points}]}; pt = {lat, lon, ele?, time?} or [lat, lon, ele?]",
    "properties": {
        "type": {"type": "string", "description": "GeoJSON type"},
        "name": {"type": "string", "description": "Name"},
    },
}

# New files only, never replacing an earlier one; no map tiles or other network use
GEO_ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)


class CreateGeoFileTool(Tool):
    name = "create_geo_file"
    group = "documents"
    description = (
        "Creates a geographic file (GPX, GeoJSON, KML, KMZ, Shapefile, TCX) in the chat's outputs folder with a map "
        "preview PNG (offline, no background map); never replaces a file. Says what a format cannot hold. The result "
        "gives length, elevation gain and bbox. Simple form: LATITUDE first. Use only coordinates you know or were "
        "given: never invent places."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "data": GEO_DATA,
            "formats": _formats_schema("gpx"),
            "filename": {"type": "string", "description": "Name without extension"},
        },
        "required": ["data"],
    }
    annotations = GEO_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return f"create_geo_file: {arguments.get('filename') or 'map'} ({', '.join(_formats(arguments, 'gpx'))})"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.geodata.files import describe, from_spec
        from engine.formats.geodata.model import GeoError

        services: SettingsView = context.services
        settings = geo_settings(services.settings)
        try:
            data = await asyncio.to_thread(from_spec, arguments.get("data"), int(settings.max_points))
        except GeoError as exc:
            return ToolResult.failure(f"data not valid: {exc}")
        stem = _stem(str(arguments.get("filename") or data.name or "map"))
        if not data.name:
            data.name = stem
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        await context.status(msg("Writing the geographic file {name}", name=stem))
        files, notes, errors = await asyncio.to_thread(write_all, data, _formats(arguments, "gpx"), outputs, stem)
        if not files:
            return ToolResult.failure("nothing written:\n" + "\n".join(errors))
        made, line = await asyncio.to_thread(_preview, data, outputs / f"{stem}_map.png", settings)
        lines = [describe(data, int(settings.max_listed), stem), "Created:\n" + "\n".join(f"- {f}" for f in files + made)]
        lines += notes + [f"Not written: {e}" for e in errors]
        if any("_map" in f.name for f in made):
            lines.append(NO_TILES_NOTE)
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                          files=files + made)


class ConvertGeoFileTool(Tool):
    name = "convert_geo_file"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # the source is only read: the results go into the chat's outputs folder
    description = (
        "Converts a geographic, GPS or sport file (GPX, GeoJSON, KML, KMZ, Shapefile, FIT, TCX) to other formats. "
        "Writes NEW files in the chat's outputs folder (the source is not changed) with a map preview, charts for "
        "activities, and what each target format cannot hold. From coordinates: create_geo_file."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The source file"},
            "formats": _formats_schema("geojson"),
            "filename": {"type": "string", "description": "Name without extension"},
        },
        "required": ["path"],
    }
    annotations = GEO_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return f"convert_geo_file: {arguments.get('path')} -> {', '.join(_formats(arguments, '?'))}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.geodata.files import describe
        from engine.formats.geodata.model import GeoError

        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not is_geo_input(path, tables=True):
            return ToolResult.failure(f"not a geographic file this tool reads: {path.name}")
        services: SettingsView = context.services
        settings = geo_settings(services.settings)
        await context.status(msg("Converting {name}", name=path.name))
        try:
            data = await asyncio.to_thread(read_limited, path, settings)
        except (GeoError, OSError) as exc:
            return ToolResult.failure(f"geographic file not read: {exc}")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        stem = _stem(str(arguments.get("filename") or path.stem))
        files, notes, errors = await asyncio.to_thread(write_all, data, _formats(arguments, "geojson"), outputs, stem)
        if not files:
            return ToolResult.failure("nothing written:\n" + "\n".join(errors))
        made, _ = await asyncio.to_thread(_preview, data, outputs / f"{stem}_map.png", settings)
        lines = [describe(data, min(10, int(settings.max_listed)), path.name),
                 "Created:\n" + "\n".join(f"- {f}" for f in files + made)]
        lines += notes + [f"Not written: {e}" for e in errors]
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                          files=files + made)
