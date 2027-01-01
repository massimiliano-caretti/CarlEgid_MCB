"""
Input schemas and operation catalogues of the Geography tools (tools.py): the real contract of each tool's run() and
of the functions it calls (docs/TOOL_MODEL.md "Writing descriptions and schemas"). Kept here so tools.py holds the
behaviour; every shape below mirrors what _compute() / _raster_job() / the online tools read.
"""

from __future__ import annotations

from engine.tools.framework.operations import OperationSpec, operations_input_schema

# --------------------------------------------------------------------------- #
# Shared pieces
# --------------------------------------------------------------------------- #

ANGLE = {"type": ["number", "string"],
         "description": "Decimal degrees or a DMS / DM text (44°30'15\"N, 44 30.25 N); S and W negative"}
POINT_KEYS = {
    "lat": {**ANGLE, "description": "Latitude: " + ANGLE["description"]},
    "lon": {**ANGLE, "description": "Longitude: " + ANGLE["description"]},
    "latitude": {**ANGLE, "description": "Same as lat"},
    "longitude": {**ANGLE, "description": "Same as lon"},
}
POINT = {"type": ["array", "object"], "minItems": 2, "items": ANGLE, "properties": POINT_KEYS,
         "description": "A point: [lat, lon] or {lat, lon}"}
POINTS = {"type": "array", "items": POINT, "description": "Points [[lat, lon], ...] or [{lat, lon}, ...]"}
EMPTY = {"type": "object", "properties": {}}


def _args(properties: dict, required: list[str] | None = None) -> dict:
    schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def _point_args(**extra) -> dict:
    """A point (lat / lon or latitude / longitude) plus the operation's other arguments."""
    return {**POINT_KEYS, **extra}


# --------------------------------------------------------------------------- #
# geo_compute
# --------------------------------------------------------------------------- #

METEO_QUANTITIES = ("dew_point", "relative_humidity", "heat_index", "wind_chill", "humidex", "sea_level_pressure",
                    "standard_atmosphere", "cloud_base", "beaufort", "potential_temperature")
MORAN_POINT = {**POINT, "minItems": 3, "properties": {
    **POINT_KEYS, "value": {"type": "number", "description": "The attribute measured at the point"}},
    "description": "[lat, lon, value] or {lat, lon, value}"}
MONTHLY = {"type": "array", "minItems": 12, "maxItems": 12, "items": {"type": "number"}}

COMPUTE_OPERATIONS = {
    "dms": OperationSpec(
        "Decimal degrees <-> degrees-minutes-seconds: one angle (value, axis) or a point (lat, lon)",
        _args(_point_args(
            value={**ANGLE, "description": "One angle to convert (instead of a point)"},
            axis={"type": "string", "default": "lat",
                  "description": "With value: lat or lon (a text starting with 'lon' means longitude)"}))),
    "utm": OperationSpec(
        "WGS84 point -> UTM (lat, lon, optional zone), or UTM -> lat / lon (zone, easting, northing, hemisphere)",
        _args(_point_args(
            zone={"type": "integer", "minimum": 1, "maximum": 60,
                  "description": "UTM zone: with easting / northing the inverse conversion; with lat / lon it forces "
                                 "the zone (computed from the point when absent)"},
            easting={"type": "number", "description": "Inverse: easting in metres"},
            northing={"type": "number", "description": "Inverse: northing in metres (needed with easting)"},
            hemisphere={"type": "string", "default": "N",
                        "description": "Inverse: N or S (NORTH / SOUTH, or a latitude band letter C..X)"}))),
    "mgrs": OperationSpec(
        "WGS84 point -> MGRS reference (lat, lon, precision_m), or an MGRS reference -> its south-west corner",
        _args(_point_args(
            mgrs={"type": "string", "description": "An MGRS reference to convert, e.g. '32T PP 12345 67890'"},
            precision_m={"type": "integer", "enum": [1, 10, 100, 1000, 10000], "default": 1,
                         "description": "Precision of the reference produced, metres"}))),
    "distance": OperationSpec(
        "Ellipsoidal (Vincenty, WGS84) distances and initial bearings along points, leg by leg, with the total",
        _args({"points": {**POINTS, "minItems": 2, "description": "Two points or more, [[lat, lon], ...]"},
               "from": {**POINT, "description": "Start point (instead of points)"},
               "to": {**POINT, "description": "End point (instead of points)"}})),
    "destination": OperationSpec(
        "The point reached from lat / lon along a geodesic with an initial azimuth and a distance (Vincenty)",
        _args(_point_args(
            azimuth_deg={"type": "number", "description": "Initial azimuth, degrees clockwise from north"},
            distance_m={"type": "number", "description": "Distance, metres"}), ["azimuth_deg", "distance_m"])),
    "area": OperationSpec(
        "Geodesic area (km², ha) and perimeter of a polygon with optional holes, or of the polygons of the file in "
        "the top-level path",
        _args({"polygon": {**POINTS, "minItems": 3, "description": "Outer ring, 3 vertices or more [[lat, lon], ...]"},
               "holes": {"type": "array", "items": POINTS, "description": "Inner rings, each [[lat, lon], ...]"}})),
    "timezone": OperationSpec(
        "IANA time zone of a point with its UTC offset and local time now (timezonefinder, offline)",
        _args(_point_args())),
    "koppen": OperationSpec(
        "Köppen-Geiger climate class (Peel et al. 2007) from 12 monthly mean temperatures and precipitations",
        _args({"temperature_c": {**MONTHLY, "description": "Monthly mean temperatures January..December, °C"},
               "precipitation_mm": {**MONTHLY, "description": "Monthly precipitation January..December, mm"},
               "latitude": {"type": "number", "description": "Degrees, north + (sets the summer half-year; when "
                                                            "absent, the warmer half-year decides)"},
               "cold_threshold_c": {"type": "number", "default": 0,
                                    "description": "Coldest-month boundary temperate / continental, °C (0 or -3)"}},
              ["temperature_c", "precipitation_mm"])),
    "meteo": OperationSpec(
        "A meteorological calculation with its formula named; the quantity decides the inputs needed",
        _args({"quantity": {"type": "string", "enum": list(METEO_QUANTITIES),
                            "description": "dew_point, heat_index: temperature_c + relative_humidity; "
                                           "relative_humidity, humidex, cloud_base: temperature_c + dew_point_c; "
                                           "wind_chill: temperature_c + wind_kmh; sea_level_pressure: "
                                           "station_pressure_hpa + elevation_m + temperature_c; standard_atmosphere: "
                                           "altitude_m; beaufort: wind_ms; potential_temperature: temperature_c + "
                                           "pressure_hpa"},
               "temperature_c": {"type": "number", "description": "Air temperature, °C"},
               "relative_humidity": {"type": "number", "minimum": 0, "maximum": 100,
                                     "description": "Relative humidity, %"},
               "dew_point_c": {"type": "number", "description": "Dew point, °C"},
               "wind_kmh": {"type": "number", "description": "Wind speed, km/h"},
               "wind_ms": {"type": "number", "description": "Wind speed at 10 m, m/s"},
               "station_pressure_hpa": {"type": "number", "description": "Station pressure, hPa"},
               "elevation_m": {"type": "number", "description": "Station elevation, metres"},
               "altitude_m": {"type": "number", "minimum": -500, "maximum": 11000,
                              "description": "Altitude in the standard troposphere, metres"},
               "pressure_hpa": {"type": "number", "description": "Pressure, hPa"}}, ["quantity"])),
    "seismic": OperationSpec(
        "Energy, TNT equivalent and seismic moment of a magnitude (optionally compared to another), or Mw of a "
        "seismic moment",
        _args({"magnitude": {"type": "number", "description": "Magnitude (treated as Mw for the moment)"},
               "compare_to": {"type": "number", "description": "A second magnitude: amplitude and energy ratios"},
               "moment_nm": {"type": "number", "exclusiveMinimum": 0,
                             "description": "Seismic moment, N·m (instead of magnitude): gives Mw"}})),
    "geologic_time": OperationSpec(
        "The eon / era / period / epoch of an age (ICS chart), or the bounds of a named unit",
        _args({"age_ma": {"type": "number", "minimum": 0, "maximum": 4567,
                          "description": "Age in millions of years before present"},
               "unit": {"type": "string",
                        "description": "A unit name in English or Italian, e.g. Jurassic (instead of age_ma)"}})),
    "morans_i": OperationSpec(
        "Global Moran's I of a value over points (inline, or the attribute of the file in the top-level path) with "
        "z-score and permutation p-value",
        _args({"points": {"type": "array", "minItems": 4, "items": MORAN_POINT,
                          "description": "Four points or more with their value"},
               "attribute": {"type": "string", "description": "With path: the numeric attribute of the features"},
               "k": {"type": "integer", "default": 8,
                     "description": "Nearest neighbours of the weights (clamped to 1 .. points - 1; ignored with band_km)"},
               "band_km": {"type": "number", "minimum": 0,
                           "description": "Distance-band weights: neighbours within this distance, km"},
               "permutations": {"type": "integer", "default": 999,
                                "description": "Random permutations for the pseudo p-value (clamped to 0-9999; 0 = none)"}})),
}
COMPUTE_INPUT_SCHEMA = operations_input_schema(COMPUTE_OPERATIONS, tool_name="geo_compute", extra={
    "path": {"type": "string",
             "description": "A geographic file (GeoJSON, GPX, KML / KMZ, Shapefile...) for area or morans_i"}})


def compute_file(arguments: dict) -> str:
    """geo_compute's file: the top-level path, else a path a model put inside args (same permission check)."""
    nested = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
    for raw in (arguments.get("path"), nested.get("path")):
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


COMPUTE_INPUT_SCHEMA["properties"]["args"]["description"] = (
    "The operation's arguments, as listed in the description (full shape: find_tools 'geo_compute <operation>')")

# --------------------------------------------------------------------------- #
# geo_raster
# --------------------------------------------------------------------------- #

PROJECTED_XY = {
    "x": {"type": "number", "description": "Projected rasters: x in the raster's coordinates (lon if absent)"},
    "y": {"type": "number", "description": "Projected rasters: y in the raster's coordinates (lat if absent)"},
}
RASTER_OPERATIONS = {
    "info": OperationSpec("Extent, cell size, coordinate system and statistics of the raster in path", EMPTY),
    "point": OperationSpec("The value at a point (bilinear interpolation)", _args(_point_args(**PROJECTED_XY))),
    "profile": OperationSpec(
        "Elevation profile along a polyline with gain / loss and a chart picture",
        _args({"points": {**POINTS, "minItems": 2, "description": "The polyline, two points or more [[lat, lon], ...]"},
               "samples": {"type": "integer", "default": 200,
                           "description": "Samples along the line (clamped to 2-5000)"}})),
    "slope": OperationSpec("Slope / aspect statistics (Horn 1981) and a slope map picture", EMPTY),
    "hillshade": OperationSpec(
        "Shaded relief picture (ESRI formula)",
        _args({"azimuth": {"type": "number", "default": 315,
                           "description": "Light direction, degrees clockwise from north"},
               "altitude": {"type": "number", "default": 45, "description": "Light elevation above the horizon, degrees"}})),
    "elevation_map": OperationSpec("Coloured elevation picture with the raster statistics", EMPTY),
    "watershed": OperationSpec(
        "Catchment upstream of an outlet point, its streams and a map picture (D8 flow, depressions filled)",
        _args(_point_args(
            **PROJECTED_XY,
            snap_cells={"type": "integer", "minimum": 0, "default": 3,
                        "description": "The outlet moves to the largest flow accumulation within this many cells"},
            stream_threshold_cells={"type": "integer",
                                    "description": "Upstream cells that make a stream (1% of the grid, at least 10, "
                                                   "when absent)"}))),
    "ndvi": OperationSpec("NDVI from the red_path and nir_path bands, with statistics and a picture", EMPTY),
}
RASTER_INPUT_SCHEMA = operations_input_schema(RASTER_OPERATIONS, tool_name="geo_raster", extra={
    "path": {"type": "string", "description": "The DEM / raster (.asc, .hgt, .tif / .tiff); every operation but ndvi"},
    "red_path": {"type": "string", "description": "ndvi: the red band raster (e.g. Sentinel-2 B04)"},
    "nir_path": {"type": "string", "description": "ndvi: the near-infrared band raster (e.g. Sentinel-2 B08)"}})
RASTER_INPUT_SCHEMA["properties"]["args"]["description"] = (
    "The operation's arguments, as listed in the description (full shape: find_tools 'geo_raster <operation>')")

# --------------------------------------------------------------------------- #
# Online tools
# --------------------------------------------------------------------------- #

WEATHER_MODES = ("forecast", "current", "hourly", "history", "normals")
WEATHER_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": list(WEATHER_MODES), "default": "forecast",
                 "description": "forecast (daily), current, hourly (first 48 hours), history (past days, ERA5) or "
                                "normals (monthly climate normals with the Köppen class)"},
        "days": {"type": "integer",
                 "description": "forecast / current / hourly: forecast days (3, or 1 for current, when absent; clamped to 1-16)"},
        "start": {"type": "string", "format": "date", "description": "history: first day, YYYY-MM-DD"},
        "end": {"type": "string", "format": "date", "description": "history: last day, YYYY-MM-DD (start if absent)"},
        "start_year": {"type": "integer", "minimum": 1940,
                       "description": "normals: first year (end_year - 9 if absent; at most 30 years)"},
        "end_year": {"type": "integer", "minimum": 1940, "description": "normals: last year (last year if absent)"},
        "latitude": {"type": "number", "minimum": -90, "maximum": 90,
                     "description": "Degrees, north +. Without latitude and longitude: the home place of Settings, "
                                    "else the approximate place of this computer's IP"},
        "longitude": {"type": "number", "minimum": -180, "maximum": 360, "description": "Degrees, east +"},
        "place_name": {"type": "string",
                       "description": "A label for the place in the result (not looked up: coordinates via geo_place)"},
    },
    "required": [],
}

EARTHQUAKES_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "latitude": {"type": "number", "description": "Centre of the search circle, degrees north +"},
        "longitude": {"type": "number", "description": "Centre of the search circle, degrees east +"},
        "radius_km": {"type": "number", "default": 300,
                      "description": "Radius of the circle around latitude / longitude, km (capped at 20001.6; 0 = 300)"},
        "bbox": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "number"},
                 "description": "Box [west, south, east, north] in degrees (used when latitude / longitude are absent)"},
        "starttime": {"type": "string", "description": "Period start, ISO 8601 date or date-time (UTC)"},
        "endtime": {"type": "string", "description": "Period end, ISO 8601 date or date-time (UTC); now if absent"},
        "days": {"type": "integer", "default": 30,
                 "description": "Without starttime: the last N days (clamped to 1-36500)"},
        "min_magnitude": {"type": "number", "description": "Smallest magnitude listed"},
        "max_magnitude": {"type": "number", "description": "Largest magnitude listed"},
        "order": {"type": "string", "enum": ["time", "time-asc", "magnitude", "magnitude-asc"], "default": "time",
                  "description": "Sort order of the events"},
        "limit": {"type": "integer", "default": 100,
                  "description": "Most events listed (clamped to 1-500)"},
    },
    "required": [],
}

PLACE_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "A place name to search (else latitude / longitude: reverse search)"},
        "country": {"type": "string", "description": "Restrict the name search to a country: ISO 3166-1 alpha-2 code, "
                                                     "e.g. IT"},
        "latitude": {"type": "number", "description": "Reverse search: degrees north +"},
        "longitude": {"type": "number", "description": "Reverse search: degrees east +"},
        "source": {"type": "string", "enum": ["auto", "offline", "online"], "default": "auto",
                   "description": "auto: the GeoNames file when installed and it finds something, else Nominatim; "
                                  "offline: the GeoNames file only; online: Nominatim only"},
        "limit": {"type": "integer", "default": 5, "description": "Most places listed (clamped to 1-20)"},
    },
    "required": [],
}

INDICATORS_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "countries": {"type": "string",
                      "description": "Country codes separated by ';' or ',' (ISO3 such as 'ITA;FRA'), or 'all'"},
        "indicator": {"type": "string",
                      "description": "World Bank indicator code: SP.POP.TOTL population, EN.POP.DNST density, "
                                     "NY.GDP.PCAP.CD GDP per head, SP.DYN.LE00.IN life expectancy, SP.URB.TOTL.IN.ZS "
                                     "urban share, SM.POP.NETM net migration..."},
        "start_year": {"type": "integer", "description": "First year (alone: that year only); every year if both absent"},
        "end_year": {"type": "integer", "description": "Last year (alone: that year only)"},
    },
    "required": ["countries", "indicator"],
}

# --------------------------------------------------------------------------- #
# geo_web_map
# --------------------------------------------------------------------------- #

MAP_POINT = {"type": ["object", "array"], "items": {"type": ["number", "string"]}, "additionalProperties": {},
             "description": "{lat, lon, ele?, name?, other attributes} or [lat, lon, ele?, time?]"}
MAP_SHAPE = {"type": ["object", "array"], "items": {"type": ["object", "array"], "additionalProperties": {}},
             "additionalProperties": {}, "description": "{name?, points: [point, ...]} or a plain list of points"}
FEATURE = {"type": "object", "additionalProperties": {}, "description": "A GeoJSON Feature {type, geometry, properties}"}
WEB_MAP_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "A geographic file: GeoJSON, GPX, KML / KMZ, Shapefile, FIT, TCX"},
        "data": {
            "type": ["object", "array"], "items": FEATURE,
            "description": "Inline data (instead of path): GeoJSON (a list = its features) or the create_geo_file "
                           "simple form {name, waypoints, tracks, lines, polygons}",
            "properties": {
                "type": {"type": "string", "description": "GeoJSON type (FeatureCollection, Feature, Point...)"},
                "features": {"type": "array", "items": FEATURE, "description": "GeoJSON features"},
                "name": {"type": "string", "description": "Simple form: the map's name"},
                "waypoints": {"type": "array", "items": MAP_POINT, "description": "Simple form: points"},
                "tracks": {"type": "array", "items": MAP_SHAPE, "description": "Simple form: tracks (2+ points)"},
                "lines": {"type": "array", "items": MAP_SHAPE, "description": "Simple form: lines (2+ points)"},
                "polygons": {"type": "array", "items": MAP_SHAPE, "description": "Simple form: polygons (3+ points)"},
            },
        },
        "photos": {"type": "array", "items": {"type": "string"},
                   "description": "Photo files or folders (.jpg, .tif, .heic, .png, .webp): their EXIF GPS positions"},
        "title": {"type": "string", "default": "Map", "description": "Title of the page"},
        "background": {"type": "string", "enum": ["osm", "none"], "default": "osm",
                       "description": "osm: OpenStreetMap tiles; none: blank background (exercises)"},
        "color_by": {"type": "string", "description": "A numeric attribute for a choropleth (quantile classes)"},
        "classes": {"type": "integer", "default": 5,
                    "description": "Choropleth classes (clamped to 2 .. the palette's colours)"},
        "palette": {"type": "string", "enum": ["YlOrRd", "Blues", "Greens", "RdBu"], "default": "YlOrRd",
                    "description": "Choropleth colours"},
        "filename": {"type": "string", "description": "Stem of the page's name (a free name is chosen, never "
                                                      "overwriting)"},
    },
    "required": [],
}
