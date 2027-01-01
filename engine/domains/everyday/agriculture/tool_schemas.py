"""
Input schemas and operation catalogues of the agriculture tools other than agri_compute (its catalogue is in
compute_specs.py); the Tool classes in tools.py read them. Every property, default and bound is the one the tool's
run() applies.
"""

from __future__ import annotations

from engine.domains.everyday.agriculture.compute_specs import obj
from engine.tools.framework.operations import OperationSpec

DATE_TEXT = "YYYY-MM-DD"
PHOTO = {"type": "string", "description": "Photo file (JPEG / PNG; HEIC needs pillow-heif), path relative to the "
                                          "project or absolute"}
TOP_K = {"type": "integer", "description": "Candidates returned, clamped to 1-20 (0 or unset = the setting "
                                          "agriculture.top_k)"}

# --------------------------------------------------------------------------- #
# agri_weather (flat, discriminator `mode`)
# --------------------------------------------------------------------------- #

WEATHER_MODES = ("water", "et0", "gdd", "frost", "chill", "winkler", "huglin", "disease", "spray")
_WEATHER_PROPERTIES = {
    "mode": {"type": "string", "enum": list(WEATHER_MODES), "description": "What to compute (see the description)"},
    "place": {"type": "string", "description": "Place name, geocoded (offline GeoNames file when installed, else "
                                               "Open-Meteo); empty or 'here' = the home place"},
    "latitude": {"type": "number", "description": "Latitude, decimal degrees (with longitude, replaces place)"},
    "longitude": {"type": "number", "description": "Longitude, decimal degrees east +"},
    "past_days": {"type": "integer", "default": 7,
                  "description": "Past days of the forecast request (water, et0, disease, spray), clamped to 0-92"},
    "days": {"type": "integer", "default": 7,
             "description": "Forecast days (water, et0, disease, spray, gdd), clamped to 1-16; 0 = 7"},
    "crop": {"type": "string", "description": "water: FAO-56 crop name (English / Italian); without it only the ET0 "
                                              "table is returned"},
    "start": {"type": "string", "format": "date",
              "description": f"water: season start (planting / leaf-out); gdd: first day (unset = 1 January); "
                             f"chill: first day (unset = 1 November of last year); {DATE_TEXT}"},
    "end": {"type": "string", "format": "date",
            "description": f"chill: last day (unset = 28 February or 6 days ago, the earlier); {DATE_TEXT}"},
    "stage_lengths": {"type": "array", "items": {"type": "integer", "minimum": 0}, "maxItems": 4,
                      "description": "water: the four stage lengths in days [initial, development, mid, late] "
                                     "(empty = FAO-56 Table 11)"},
    "texture": {"type": "string", "default": "loam", "description": "water: soil texture (FAO-56 Table 19 class or "
                                                                    "Italian name)"},
    "method": {"type": "string", "description": "water: irrigation system drip (0.90) / sprinkler (0.75) / surface "
                                                "(0.60), unset = drip; gdd: average (unset) / modified / sine"},
    "area_m2": {"type": "number", "description": "water: irrigated area, m2"},
    "plants": {"type": "integer", "description": "water: plants on the area"},
    "initial_depletion_mm": {"type": "number", "default": 0,
                             "description": "water: root-zone depletion on the first past day, mm (0 = field "
                                            "capacity)"},
    "base_c": {"type": "number", "description": "gdd: base temperature, °C (from the crop's / pest's source)"},
    "upper_c": {"type": "number", "description": "gdd: upper cutoff, °C"},
    "preset": {"type": "string", "enum": ["grapevine", "maize", "wheat", "codling_moth", "olive_fly"],
               "description": "gdd: cited base / upper temperatures"},
    "target": {"type": "number", "description": "gdd: degree days whose date of reaching is reported"},
    "years": {"type": "integer", "default": 10,
              "description": "frost: past complete years of the ERA5 archive, clamped to 1-30; 0 = 10"},
    "year": {"type": "integer", "description": "winkler / huglin: a past season (unset = last year)"},
    "shoots_cm": {"type": "number", "description": "disease: grapevine shoot length, cm"},
    "bbch": {"type": "integer", "description": "disease: BBCH stage when the shoot length is unknown"},
}
WEATHER_SCHEMA = {"type": "object", "properties": _WEATHER_PROPERTIES, "required": ["mode"]}


def _mode(*names: str) -> dict:
    return obj({name: _WEATHER_PROPERTIES[name] for name in names})


_FORECAST = ("past_days", "days")
WEATHER_OPERATIONS = {
    "water": OperationSpec(
        "FAO-56 ET0 x Kc root-zone balance over the past and forecast days with the forecast rain: the days to "
        "irrigate and how much (without start: Kc mid for every day)",
        _mode(*_FORECAST, "crop", "start", "stage_lengths", "texture", "method", "area_m2", "plants",
              "initial_depletion_mm")),
    "et0": OperationSpec("Daily FAO-56 ET0 computed by CarlEgid, side by side with Open-Meteo's own", _mode(*_FORECAST)),
    "gdd": OperationSpec(
        "Season degree days from start to today (ERA5 archive + forecast) and over the forecast days",
        _mode("days", "start", "base_c", "upper_c", "preset", "method", "target")),
    "frost": OperationSpec("Last spring / first autumn frost statistics (Tmin <= 0 °C) over past years",
                           _mode("years")),
    "chill": OperationSpec("Weinberger chilling hours and Utah chill units, at most 200 days", _mode("start", "end")),
    "winkler": OperationSpec("Winkler index and region of a past season", _mode("year")),
    "huglin": OperationSpec("Huglin index and class of a past season", _mode("year")),
    "disease": OperationSpec("Downy mildew 3-10 rule and olive fly degree days over the forecast window",
                             _mode(*_FORECAST, "shoots_cm", "bbch")),
    "spray": OperationSpec("Spraying windows in the next 72 forecast hours (limits: settings agriculture.spray_*)",
                           _mode(*_FORECAST)),
}

# --------------------------------------------------------------------------- #
# agri_station, agri_identify, agri_plantnet, agri_parcels, agri_sentinel
# --------------------------------------------------------------------------- #

_TEMPERATURE_UNIT = {"type": "string", "enum": ["C", "F"], "description": "C or F"}
_WIND_UNIT = {"type": "string", "enum": ["ms", "kmh", "mph", "kn"], "description": "ms, kmh, mph or kn"}
_RAIN_UNIT = {"type": "string", "enum": ["mm", "in"], "description": "mm or in"}
STATION_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "Station export file (CSV / delimited text), path relative to the "
                                                  "project or absolute"},
        "latitude": {"type": "number", "description": "Station latitude, decimal degrees (needed for ET0)"},
        "altitude": {"type": "number", "default": 0, "description": "Station altitude, m"},
        "wind_height": {"type": "number", "default": 10, "description": "Anemometer height, m"},
        "base_c": {"type": "number", "description": "Base temperature for degree days, °C (average method)"},
        "upper_c": {"type": "number", "description": "Upper cutoff for degree days, °C"},
        "units": obj({"temperature": _TEMPERATURE_UNIT, "tdew": _TEMPERATURE_UNIT, "tmax_record": _TEMPERATURE_UNIT,
                      "tmin_record": _TEMPERATURE_UNIT, "wind": _WIND_UNIT, "gust": _WIND_UNIT, "rain": _RAIN_UNIT,
                      "rain_daily": _RAIN_UNIT},
                     description="Units forced per column when the header does not say them (unset: read from the "
                                 "header, else metric)"),
    },
    "required": ["path"],
}
IDENTIFY_SCHEMA = {
    "type": "object",
    "properties": {"path": PHOTO,
                   "kind": {"type": "string", "default": "species",
                            "description": "disease: the disease / pest-damage classifier; species (or any other "
                                           "value): the plant classifier"},
                   "top_k": TOP_K},
    "required": ["path"],
}
PLANTNET_SCHEMA = {
    "type": "object",
    "properties": {"path": PHOTO,
                   "organ": {"type": "string", "enum": ["auto", "leaf", "flower", "fruit", "bark", "habit", "other"],
                             "default": "auto", "description": "Organ shown in the photo"},
                   "project": {"type": "string", "default": "all",
                               "description": "Pl@ntNet project (flora) identifier"},
                   "top_k": TOP_K},
    "required": ["path"],
}
PARCELS_SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string", "description": "GeoJSON, KML / KMZ, GPX or Shapefile (.shp) in WGS84, "
                                                             "path relative to the project or absolute"}},
    "required": ["path"],
}
SENTINEL_SCHEMA = {
    "type": "object",
    "properties": {
        "latitude": {"type": "number", "description": "Parcel latitude, decimal degrees (with longitude, or bbox)"},
        "longitude": {"type": "number", "description": "Parcel longitude, decimal degrees east +"},
        "bbox": {"type": "array", "items": {"type": "number"}, "maxItems": 4,
                 "description": "[west, south, east, north], decimal degrees (wins over the point; empty = "
                                "the point)"},
        "start": {"type": "string", "format": "date", "description": f"First acquisition day, {DATE_TEXT} (unset = "
                                                                    "30 days ago)"},
        "end": {"type": "string", "format": "date", "description": f"Last acquisition day, {DATE_TEXT} (unset = "
                                                                  "today)"},
        "max_cloud": {"type": "number", "default": 20, "description": "Maximum scene cloud cover, %"},
        "top": {"type": "integer", "default": 10,
                "description": "Scenes listed (newest first), clamped to 1-50; 0 = 10"},
    },
    "required": [],
}

# --------------------------------------------------------------------------- #
# agri_records (flat, discriminator `action`), agri_garden (flat, `action`)
# --------------------------------------------------------------------------- #

RECORD_ACTIONS = ("add", "list", "export", "season_report", "copper_budget")
_ENTRY = obj({
    "date": {"type": "string", "format": "date", "description": f"{DATE_TEXT} (unset = today)"},
    "type": {"type": "string", "description": "register: treatment (unset), fertilisation, irrigation, harvest, "
                                              "sowing, transplanting, pruning, tillage or other"},
    "parcel": {"type": "string", "description": "Parcel name"},
    "crop": {"type": "string", "description": "Crop"},
    "product": {"type": "string", "description": "register: commercial product"},
    "dose": {"type": ["number", "string"], "description": "register: dose applied (with dose_unit)"},
    "target": {"type": "string", "description": "register: pest / disease treated"},
    "phi_days": {"type": "integer", "description": "register: pre-harvest interval, days (earliest_harvest is "
                                                   "computed)"},
    "copper_kg": {"type": "number", "description": "register: metallic copper applied, kg"},
}, additionalProperties=True,
    description="The row: the columns of the kind. register: date, type, parcel, crop, area_ha, product, "
                "registration_no, active_substances, dose, dose_unit, total_quantity, unit, target, bbch, operator, "
                "phi_days, earliest_harvest, copper_kg, water_l, notes (a treatment needs product, crop, dose, "
                "target). seeds: date, crop, variety, lot, year, quantity, unit, germination_percent, source, notes. "
                "hives: date, hive, queen_seen, eggs, brood_frames, stores_frames, temper, varroa_method, "
                "varroa_count, bees_sampled, drop_days, treatment, notes. ledger: date, parcel, crop, category "
                "('revenue' / 'sale' = income, else a cost), amount, currency, quantity, unit, notes. Other keys "
                "are appended to notes")
_RECORD_PROPERTIES = {
    "action": {"type": "string", "enum": list(RECORD_ACTIONS), "description": "What to do (see the description)"},
    "kind": {"type": "string", "enum": ["register", "seeds", "hives", "ledger"], "default": "register",
             "description": "Which register (add, list, export)"},
    "entry": _ENTRY,
    "filters": {"type": "object", "additionalProperties": {"type": ["string", "number"]},
                "description": "list / export: {column: text}, rows whose column contains the text (any case)"},
    "start": {"type": "string", "format": "date", "description": f"First date, {DATE_TEXT} (season_report: unset = "
                                                                "1 January)"},
    "end": {"type": "string", "format": "date", "description": f"Last date, {DATE_TEXT} (season_report: unset = "
                                                              "today)"},
    "areas_ha": {"type": "object", "additionalProperties": {"type": "number"},
                 "description": "season_report: {parcel: hectares}, replaces the areas found in the register"},
    "area_ha": {"type": "number", "exclusiveMinimum": 0, "description": "copper_budget: parcel area, ha"},
    "parcel": {"type": "string", "description": "copper_budget: parcel name (unset = every register row)"},
}
RECORDS_SCHEMA = {"type": "object", "properties": _RECORD_PROPERTIES, "required": ["action"]}


def _action(names: tuple[str, ...], required: tuple[str, ...] = ()) -> dict:
    return obj({name: _RECORD_PROPERTIES[name] for name in names}, required)


RECORDS_OPERATIONS = {
    "add": OperationSpec("Append one row to a register (derived values such as earliest harvest and varroa % "
                         "computed)", _action(("kind", "entry"))),
    "list": OperationSpec("Rows of a register (the last 200 shown, with the count)",
                          _action(("kind", "filters", "start", "end"))),
    "export": OperationSpec("A new .xlsx (openpyxl; .csv without it) of a register in the chat's outputs folder",
                            _action(("kind", "filters", "start", "end"))),
    "season_report": OperationSpec(
        "Totals per crop / parcel from the register and the ledger: costs by category, revenue, margin, harvest, "
        "yield and copper per ha", _action(("start", "end", "areas_ha"))),
    "copper_budget": OperationSpec(
        "Metallic copper per ha in the register rows of this and the previous 6 calendar years against 28 kg/ha",
        _action(("area_ha", "parcel"), ("area_ha",))),
}

_GARDEN_PROPERTIES = {
    "action": {"type": "string", "enum": ["layout", "calendar"], "description": "What to create"},
    "beds": {"type": "array", "description": "layout: the beds",
             "items": obj({
                 "name": {"type": "string", "description": "Bed name"},
                 "width_m": {"type": "number", "exclusiveMinimum": 0, "description": "Bed width, m"},
                 "length_m": {"type": "number", "exclusiveMinimum": 0, "description": "Bed length, m (rows run "
                                                                                      "along it)"},
                 "x_m": {"type": "number", "description": "Position of the bed, m (unset: 0)"},
                 "y_m": {"type": "number", "description": "Position of the bed, m (unset: below the previous bed)"},
                 "rows": {"type": "array", "description": "Crop bands across the bed's width, in order",
                          "items": obj({
                              "crop": {"type": "string", "description": "Crop"},
                              "row_spacing_m": {"type": "number", "exclusiveMinimum": 0,
                                                "description": "Distance between rows, m"},
                              "plant_spacing_m": {"type": "number", "exclusiveMinimum": 0,
                                                  "description": "Distance between plants in a row, m"},
                              "staggered": {"type": "boolean", "description": "Offset every other row by half a "
                                                                              "spacing"},
                              "band_m": {"type": "number", "description": "Width of this crop's band, m (unset = "
                                                                          "the rest of the bed)"}},
                              ("row_spacing_m", "plant_spacing_m"))}},
                 ("width_m", "length_m"))},
    "events": {"type": "array", "description": "calendar: all-day events",
               "items": obj({"date": {"type": "string", "format": "date", "description": DATE_TEXT},
                             "title": {"type": "string", "description": "Event title"},
                             "description": {"type": "string", "description": "Event notes"},
                             "end_date": {"type": "string", "format": "date",
                                          "description": f"Last day, {DATE_TEXT} (unset = date)"}}, ("date",))},
    "title": {"type": "string", "default": "garden", "description": "Title of the drawing / calendar and stem of "
                                                                    "the file names"},
    "scale_px_per_m": {"type": "number", "minimum": 0, "default": 100,
                       "description": "layout: SVG pixels per metre (0 = 100)"},
}
GARDEN_SCHEMA = {"type": "object", "properties": _GARDEN_PROPERTIES, "required": ["action"]}
GARDEN_OPERATIONS = {
    "layout": OperationSpec("Beds drawn to scale as SVG + DXF (metres) with the plant counts",
                            obj({name: _GARDEN_PROPERTIES[name] for name in ("beds", "title", "scale_px_per_m")},
                                ("beds",))),
    "calendar": OperationSpec("An .ics calendar (RFC 5545) of all-day events",
                              obj({name: _GARDEN_PROPERTIES[name] for name in ("events", "title")}, ("events",))),
}
