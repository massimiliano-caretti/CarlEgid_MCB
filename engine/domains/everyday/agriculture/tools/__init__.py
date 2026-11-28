"""
Tools of the Agriculture & Garden domain agent (engine/domains/everyday/agriculture/agent.py). Every number is
COMPUTED by engine/domains/everyday/agriculture from cited tables and the user's data (FAO-56, the EU lists, the regional
fertilisation method...), never by the model; each result names its equation, table or source.

  agri_compute    (read-only) ET0 (FAO-56 daily / monthly / hourly, Hargreaves), crop coefficients and the Kc curve,
                  the soil water balance and irrigation volumes, degree days and the Winkler / Huglin / chill /
                  frost indices, downy-mildew and olive-fly rules, treatment doses and pre-harvest intervals, the
                  organic and quarantine lists, soil reports and the fertiliser plan, must / wine / oil maths, BBCH
                  stages, rotation, companions, germination
  agri_weather    (read-only, online: Open-Meteo, declared) the same computations on the weather of the place:
                  ET0 + irrigation with the rain forecast, season degree days, frost dates, chill, Winkler /
                  Huglin, disease rules, spraying windows
  agri_station    (read-only) a weather-station export (Ecowitt, Weather Underground, Davis WeatherLink, CSV) ->
                  daily table, ET0, degree days
  agri_identify   (read-only, offline) plant / disease identification with the user's ONNX classifier; quarantine
                  warnings
  agri_plantnet   Pl@ntNet identification: the photo leaves the computer (consent, the user's API key)
  agri_parcels    (read-only) parcel areas from GeoJSON / KML / GPX / Shapefile
  agri_sentinel   Sentinel-2 scenes over a parcel from the Copernicus catalogue (consent)
  agri_records    the registers (quaderno di campagna, seeds, hives, costs / yields): add, list, export, season
                  report, copper budget (CarlEgid's own CSV files; exports are new files)
  agri_garden     bed layouts to scale (SVG + DXF) and .ics calendars in the chat's outputs folder
Valves and irrigation controllers are driven only through Home Assistant's ha_control (always confirmed; refused in
unattended runs unless the owner wrote the rule), soil-moisture sensors read with ha_state / ha_history.
"""

from __future__ import annotations

# Split by responsibility into: common, compute, garden, identify, parcels, plant_net, records, sentinel, station,
# weather, catalog. Every name of the old module stays importable from here: its imports, then its definitions (re-
# exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "datetime": ("date", "timedelta"),
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.domains.everyday.agriculture": ("tool_schemas as schemas",),
    "engine.domains.everyday.agriculture.compute_specs": ("COMPUTE_OPERATIONS",),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult", "resolve_target", "truncate"),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.tools.framework.operations": ("operations_input_schema",),
    "engine.domains.everyday.agriculture.tools.common": (
        "RESULT_NOTE", "_agent", "_declared", "_fetch", "_free_name", "_geo", "_options", "_require", "_result",
        "_with_quarantine",
    ),
    "engine.domains.everyday.agriculture.tools.compute": ("AgriComputeTool", "_compute", "_num"),
    "engine.domains.everyday.agriculture.tools.garden": ("AgriGardenTool",),
    "engine.domains.everyday.agriculture.tools.identify": ("AgriIdentifyTool", "_model_paths", "SESSION_FACTORY"),
    "engine.domains.everyday.agriculture.tools.parcels": ("AgriParcelsTool",),
    "engine.domains.everyday.agriculture.tools.plant_net": ("AgriPlantNetTool",),
    "engine.domains.everyday.agriculture.tools.records": ("AgriRecordsTool",),
    "engine.domains.everyday.agriculture.tools.sentinel": ("AgriSentinelTool",),
    "engine.domains.everyday.agriculture.tools.station": ("AgriStationTool",),
    "engine.domains.everyday.agriculture.tools.weather": ("AgriWeatherTool", "_place"),
    "engine.domains.everyday.agriculture.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "os"))
