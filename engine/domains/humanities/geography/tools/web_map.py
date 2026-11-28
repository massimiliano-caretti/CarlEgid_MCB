"""The GeoWebMapTool tool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, path_list, resolve_target
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.geography.tool_schemas import (
    WEB_MAP_INPUT_SCHEMA,
)

from engine.domains.humanities.geography.tools.common import _declared, _free_name, _reproject, _result
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Interactive maps
# --------------------------------------------------------------------------- #

class GeoWebMapTool(DomainTool):
    name = "geo_web_map"
    group = "documents"
    path_scope = PATH_SCOPE_READ          # sources are only read: the page is a NEW file in the outputs folder
    path_arguments = ("path", "photos")
    description = (
        "Writes an interactive HTML map (Leaflet) as a NEW file in the chat's outputs folder (never overwriting) from "
        "a geographic file (path: GeoJSON, GPX, KML / KMZ, Shapefile, FIT, TCX), inline data (GeoJSON or the "
        "create_geo_file simple form) or photos (files or folders: their EXIF GPS positions, also saved as a "
        "GeoJSON). Projected files are converted to WGS84. color_by: a numeric attribute drawn as a choropleth "
        "(quantile classes). The page loads Leaflet from unpkg.com and, with background osm, the OpenStreetMap tiles "
        "when opened in a browser (declared before writing). Format conversion: convert_geo_file."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)
    input_schema = WEB_MAP_INPUT_SCHEMA

    def permission_summary(self, arguments: dict) -> str:
        return msg("Create an interactive map in the chat's outputs folder")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.geography import GeographyError

        tiles = str(arguments.get("background") or "osm").lower() != "none"
        # The page always loads Leaflet, and with a background the tiles: declared before the page is written
        refusal = await _declared(context, "osm_tiles", "the map page loads Leaflet" + (
            " and the OpenStreetMap tiles" if tiles else "") + " in the browser when it is opened")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            result, notes, files = await asyncio.to_thread(_web_map, arguments, tiles, self.path_base(context), context)
        except (GeographyError, OSError, ValueError) as exc:
            return ToolResult.failure(f"map not written: {exc}")
        return _result("geo web map", result, context, notes, files)


def _web_map(arguments: dict, tiles: bool, base: Path, context: ToolContext):
    from engine.formats.geodata.files import from_spec
    from engine.formats.geodata.geojson import to_geojson_dict
    from engine.formats.geodata.model import GeoError
    from engine.domains.humanities.geography import GeographyError, webmap
    from engine.tools.formats.geodata import geo_settings, read_limited

    services: SettingsView = context.services
    settings = geo_settings(services.settings)
    notes: list[str] = []
    outputs = context.workspace / "outputs"
    files: list[Path] = []
    title = str(arguments.get("title") or "Map")
    if arguments.get("photos"):
        sources: list[Path] = []
        for raw in path_list(arguments["photos"]):           # one folder given as a string: not its characters
            path = resolve_target(str(raw), base)
            if path.is_dir():
                sources += sorted(p for p in path.iterdir() if p.suffix.lower() in webmap.PHOTO_SUFFIXES)
            elif path.is_file():
                sources.append(path)
        collection, without = webmap.photo_features(sources)
        if without:
            notes.append(f"{len(without)} photos have no GPS position: " + ", ".join(without[:15]))
        if collection["features"]:
            geojson = _free_name(outputs, arguments.get("filename") or "photos", ".geojson")
            geojson.write_text(json.dumps(collection, ensure_ascii=False), encoding="utf-8")
            files.append(geojson)
        stem = arguments.get("filename") or "photos_map"
    else:
        try:
            if arguments.get("path"):
                source = resolve_target(str(arguments["path"]), base)
                data = read_limited(source, settings)
                stem = arguments.get("filename") or source.stem + "_map"
            elif arguments.get("data"):
                data = from_spec(arguments["data"], int(settings.max_points))
                stem = arguments.get("filename") or data.name or "map"
            else:
                raise GeographyError("give path, data or photos")
        except GeoError as exc:
            raise GeographyError(str(exc)) from exc
        if data.planar:
            notes += _reproject(data, context)
        collection = to_geojson_dict(data)
    target = _free_name(outputs, str(stem), ".html")
    info = webmap.write_map(collection, target, title, tiles, str(arguments.get("color_by") or ""),
                            int(arguments.get("classes") or 5), str(arguments.get("palette") or "YlOrRd"))
    files.insert(0, target)
    notes.append("open the .html file in a browser: it loads Leaflet (unpkg.com)" + (
        " and the OpenStreetMap tiles (© OpenStreetMap contributors) at that moment" if tiles else
        "; blank background (no tiles)"))
    return info, notes, files
