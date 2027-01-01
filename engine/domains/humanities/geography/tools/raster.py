"""The GeoRasterTool tool."""

from __future__ import annotations

import asyncio

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.geography.tool_schemas import (
    RASTER_INPUT_SCHEMA, RASTER_OPERATIONS,
)

from engine.domains.humanities.geography.tools.common import _free_name, _point, _require, _result, _settings


# --------------------------------------------------------------------------- #
# geo_raster
# --------------------------------------------------------------------------- #

class GeoRasterTool(DomainTool):
    name = "geo_raster"
    group = "science"
    path_scope = PATH_SCOPE_READ          # rasters are only read: pictures go to the chat's outputs folder
    path_arguments = ("path", "red_path", "nir_path")
    OPERATIONS = tuple(RASTER_OPERATIONS)
    operations = RASTER_OPERATIONS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
    description = (
        "Analyses a DEM or single-band image offline (ESRI ASCII .asc, SRTM .hgt, GeoTIFF read by Pillow) with "
        "CarlEgid's code (numpy): info (extent, cell size, statistics); point {lat, lon}: bilinear value; profile "
        "{points: [[lat, lon], ...], samples}: elevation profile with gain / loss; slope (Horn); hillshade {azimuth, "
        "altitude}; elevation_map; watershed {lat, lon of the outlet, snap_cells, stream_threshold_cells}: catchment "
        "and streams (D8); ndvi with red_path + nir_path instead of path. Projected rasters: x / y in the raster's "
        "coordinates as well. Large grids are decimated to the configured cell budget (the result says so). The "
        "rasters are only read; pictures are NEW PNG files in the chat's outputs folder (never overwriting). "
        "Coordinates, distances, areas: geo_compute."
    )
    input_schema = RASTER_INPUT_SCHEMA

    def permission_summary(self, arguments: dict) -> str:
        return msg("Raster analysis {operation} of {path}", operation=str(arguments.get("operation") or ""),
                   path=str(arguments.get("path") or arguments.get("nir_path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.geography import GeographyError

        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        problem = _require(context, ["numpy"])
        if problem:
            return ToolResult.failure(problem)
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        base = self.path_base(context)
        keys = ("red_path", "nir_path") if operation == "ndvi" else ("path",)
        paths = {}
        for key in keys:
            raw = str(arguments.get(key) or "").strip()
            if not raw:
                return ToolResult.failure(f"{key} is needed for {operation}")
            paths[key] = resolve_target(raw, base)
            if not paths[key].is_file():
                return ToolResult.failure(f"file not found: {paths[key]}")
        await context.status(msg("Geography: raster {operation}", operation=operation.replace("_", " ")))
        try:
            result, notes, files = await asyncio.to_thread(_raster_job, operation, paths, args, context)
        except (GeographyError, OSError, KeyError, TypeError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"geo raster {operation}", result, context, notes, files)


def _raster_xy(grid, args: dict) -> tuple[float, float]:
    """(x, y) in the raster's coordinates: lon / lat, or for a projected raster x / y alone (they were read through
    _point, which refused a point without lat / lon and eastings / northings as angles) (review 2026-10-29)."""
    if not grid.geographic and args.get("x") is not None and args.get("y") is not None:
        return float(args["x"]), float(args["y"])
    lat, lon = _point(args)
    return (lon, lat) if grid.geographic else (float(args.get("x", lon)), float(args.get("y", lat)))


def _raster_job(operation: str, paths: dict, args: dict, context: ToolContext):
    from engine.domains.humanities.geography import raster as rasters
    from engine.security.guards.user_files import render_preview

    options = _settings(context)
    outputs = context.workspace / "outputs"
    limit = int(options.max_raster_cells)
    if operation == "ndvi":
        red, nir = (rasters.read_raster(paths[k], limit) for k in ("red_path", "nir_path"))
        index, summary = rasters.ndvi(red, nir)
        target = render_preview(_free_name(outputs, paths["nir_path"].stem + "_ndvi", ".png"),
                                lambda out: rasters.save_png(index, out, "ndvi"))
        return summary, red.notes + nir.notes, [target]
    if operation == "watershed":
        limit = min(limit, int(options.max_hydrology_cells))
    grid = rasters.read_raster(paths["path"], limit)
    notes = list(grid.notes) + ([f"coordinate system: {grid.crs}"] if grid.crs else [])
    stem = paths["path"].stem
    if operation == "info":
        return rasters.stats(grid), notes, []
    if operation == "point":
        x, y = _raster_xy(grid, args)
        value = rasters.value_at(grid, x, y)
        return {"value": None if value is None else round(value, 3), "x": x, "y": y,
                "inside": value is not None}, notes + ["bilinear interpolation between the 4 nearest cells"], []
    if operation == "profile":
        points = [(_point(p)[1], _point(p)[0]) for p in args.get("points") or []]
        result = rasters.profile(grid, points, int(args.get("samples") or 200))
        rows = result.pop("rows")
        target = _free_name(outputs, stem + "_profile", ".png")
        from engine.formats.geodata.render import line_charts
        target = render_preview(target, lambda out: line_charts(
            [("elevation (m)", [d / 1000 for d, _ in rows], [v for _, v in rows])], "distance (km)", out,
            title=f"Elevation profile — {stem}"))
        step = max(1, len(rows) // 40)
        result["table_km_m"] = [(round(d / 1000, 3), v) for d, v in rows[::step]]
        return result, notes, [target]
    if operation == "slope":
        summary = rasters.slope_summary(grid)
        slope, _ = rasters.slope_aspect(grid)
        target = render_preview(_free_name(outputs, stem + "_slope", ".png"),
                                lambda out: rasters.save_png(slope, out, "slope"))
        return summary, notes + ["map colours: green 0° .. red >= 45°"], [target]
    if operation == "hillshade":
        shade = rasters.hillshade(grid, float(args.get("azimuth", 315)), float(args.get("altitude", 45)))
        target = render_preview(_free_name(outputs, stem + "_hillshade", ".png"),
                                lambda out: rasters.save_png(shade, out, "hillshade"))
        return {"azimuth_deg": float(args.get("azimuth", 315)), "altitude_deg": float(args.get("altitude", 45))}, \
            notes + ["ESRI hillshade formula, Horn gradients"], [target]
    if operation == "elevation_map":
        target = render_preview(_free_name(outputs, stem + "_elevation", ".png"),
                                lambda out: rasters.save_png(grid.values, out, "elevation"))
        return rasters.stats(grid), notes, [target]
    if operation == "watershed":
        x, y = _raster_xy(grid, args)
        summary, arrays = rasters.watershed(grid, x, y, int(args.get("snap_cells", 3)),
                                            args.get("stream_threshold_cells"))
        arrays["hillshade"] = rasters.hillshade(grid)
        target = render_preview(_free_name(outputs, stem + "_watershed", ".png"),
                                lambda out: rasters.save_png(grid.values, out, "watershed", arrays))
        return summary, notes + ["map: catchment in orange, streams in blue over the hillshade"], [target]
    raise ValueError(operation)
