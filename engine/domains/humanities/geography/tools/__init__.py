"""
Tools of the Geography domain agent (engine/domains/humanities/geography/agent.py). Every number is COMPUTED by
engine/domains/humanities/geography (pure Python + numpy, offline) or fetched from a declared public source, never
by the model; each result names its method or source. geo_compute and geo_raster work offline; geo_weather
(Open-Meteo), geo_earthquakes (USGS), geo_indicators (World Bank) and geo_place (offline GeoNames, else Nominatim)
go online; geo_web_map writes an HTML map. Schemas and descriptions: tool_schemas.py.

Places default to the place shared with the Astronomy agent (engine.domains.science.astronomy.resolve_place): the
call's coordinates, the home place of Settings, or the approximate IP place, always said in the result.
"""

from __future__ import annotations

# Split by responsibility into: common, compute, earthquakes, indicators, place, raster, weather, web_map. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.storage.output_names": ("clean_stem", "free_file"),
    "engine.tools.framework.base": (
        "PATH_SCOPE_READ", "ToolContext", "ToolResult", "path_list", "resolve_target", "truncate",
    ),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.domains.humanities.geography.tool_schemas": (
        "COMPUTE_INPUT_SCHEMA", "COMPUTE_OPERATIONS", "EARTHQUAKES_INPUT_SCHEMA", "INDICATORS_INPUT_SCHEMA",
        "PLACE_INPUT_SCHEMA", "RASTER_INPUT_SCHEMA", "RASTER_OPERATIONS", "WEATHER_INPUT_SCHEMA", "WEATHER_MODES",
        "WEB_MAP_INPUT_SCHEMA", "compute_file",
    ),
    "engine.domains.humanities.geography.tools.common": (
        "RESULT_NOTE", "_agent", "_declared", "_free_name", "_point", "_reproject", "_require", "_result", "_settings",
    ),
    "engine.domains.humanities.geography.tools.compute": ("GeoComputeTool", "_compute", "_read_points"),
    "engine.domains.humanities.geography.tools.earthquakes": ("GeoEarthquakesTool",),
    "engine.domains.humanities.geography.tools.indicators": ("GeoIndicatorsTool",),
    "engine.domains.humanities.geography.tools.place": ("GeoPlaceTool",),
    "engine.domains.humanities.geography.tools.raster": ("GeoRasterTool", "_raster_job"),
    "engine.domains.humanities.geography.tools.weather": ("GeoWeatherTool",),
    "engine.domains.humanities.geography.tools.web_map": ("GeoWebMapTool", "_web_map"),
}, modules=("asyncio", "json"))
