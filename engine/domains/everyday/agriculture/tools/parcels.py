"""The AgriParcelsTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _result
from engine.core.service_views import SettingsView


class AgriParcelsTool(DomainTool):
    name = "agri_parcels"
    group = "science"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = (
        "Areas (m2, ha) and perimeters of the parcels in a geographic file: the polygons of GeoJSON, KML / KMZ or "
        "Shapefile, and GPX tracks or lines whose ends are within 15 m (a walked boundary, closed). WGS84 coordinates "
        "only (a projected file is refused: convert it with convert_geo_file). Computed by CarlEgid's code on the "
        "authalic sphere (about 0.1 % from the ellipsoid); the cadastral area is the legal one. Reads the file only."
    )
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = schemas.PARCELS_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError, fields
        from engine.formats.geodata.model import GeoError
        from engine.tools.formats.geodata import geo_settings, read_limited

        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        try:
            services: SettingsView = context.services
            data = await asyncio.to_thread(read_limited, path, geo_settings(services.settings))
            result = fields.parcels(data)
        except (AgricultureError, GeoError, OSError, ValueError) as exc:
            return ToolResult.failure(f"parcels not read: {exc}")
        notes = result.pop("notes")
        return _result("agri parcels", result, context, notes)
