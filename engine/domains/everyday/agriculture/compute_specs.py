"""
The operation catalogue of agri_compute (engine/domains/everyday/agriculture/tools/): one OperationSpec per
operation with the arguments its branch of tools._compute() reads, their units and the defaults the code applies.
Strict validation checks a call's `args` against the operation's schema; find_tools '<tool> <operation>' and the
refusal of a wrong call show it. `required` lists only what the computation cannot run without.

Numbers read through tools._num() accept a number or a numeric text (decimal comma allowed): their type is
["number", "string"]. Integers, booleans and arrays are typed as the code converts them.
"""

from __future__ import annotations

from engine.tools.framework.operations import OperationSpec

NUMBER_OR_TEXT = ["number", "string"]


def num(description: str, **extra) -> dict:
    """A value read with tools._num(): a number or a numeric text."""
    return {"type": NUMBER_OR_TEXT, "description": description, **extra}


def obj(properties: dict, required: tuple[str, ...] = (), **extra) -> dict:
    schema = {"type": "object", "properties": properties, **extra}
    if required:
        schema["required"] = list(required)
    return schema


DATE = {"type": "string", "format": "date", "description": "Date, YYYY-MM-DD (unset = today)"}
DAY = {"anyOf": [{"type": "string", "format": "date"}, {"type": "integer", "minimum": 1, "maximum": 366}],
       "description": "Date YYYY-MM-DD or day of the year 1-366 (unset = today)"}
LATITUDE = num("Latitude, decimal degrees (north +)")
STAGE_LENGTHS = {"type": "array", "items": {"type": "integer", "minimum": 0}, "maxItems": 4,
                 "description": "The four FAO-56 stage lengths in days [initial, development, mid, late]; unset or "
                                "empty = the FAO-56 Table 11 row of the crop"}
TEXTURE = {"type": "string", "description": "Soil texture (FAO-56 Table 19 class, e.g. loam, sandy_loam, clay; "
                                            "Italian names such as 'medio impasto' accepted)"}
THETA_FC = num("Measured field capacity, m3/m3 (with theta_wp, replaces the texture table)")
THETA_WP = num("Measured wilting point, m3/m3")
CROP_FAO = {"type": "string", "description": "Crop name (English, Italian or FAO-56 table key, e.g. tomato, "
                                             "olivo, grapevine)"}
DAILY_TEMPS = {"type": "array", "description": "Daily rows",
               "items": obj({"date": {"type": "string", "format": "date", "description": "YYYY-MM-DD"},
                             "tmax": {"type": ["number", "null"], "description": "Maximum temperature, °C"},
                             "tmin": {"type": ["number", "null"], "description": "Minimum temperature, °C"}})}
HUGLIN_ROWS = {"type": "array", "description": "Daily rows",
               "items": obj({"date": {"type": "string", "format": "date", "description": "YYYY-MM-DD"},
                             "tmax": {"type": ["number", "null"], "description": "Maximum temperature, °C"},
                             "tmin": {"type": ["number", "null"], "description": "Minimum temperature, °C"},
                             "tmean": {"type": ["number", "null"],
                                       "description": "Mean temperature, °C (unset = (tmax + tmin) / 2)"}})}
RAIN_DAYS = {"type": "array", "description": "Daily rows",
             "items": obj({"date": {"type": "string", "format": "date", "description": "YYYY-MM-DD"},
                           "tmean": {"type": ["number", "null"], "description": "Mean temperature, °C"},
                           "tmax": {"type": ["number", "null"], "description": "Maximum temperature, °C (with tmin, "
                                                                                "replaces tmean)"},
                           "tmin": {"type": ["number", "null"], "description": "Minimum temperature, °C"},
                           "rain": {"type": ["number", "null"], "description": "Rain of the day, mm"}})}
LATITUDE_45 = num("Latitude, decimal degrees (north +; the sign selects the hemisphere's season)", default=45.0)
YEAR = {"type": "integer", "description": "Year of the season (southern hemisphere: the year the season ends)"}

ET0 = obj({
    "tmax": num("Maximum air temperature, °C"), "tmin": num("Minimum air temperature, °C"), "latitude": LATITUDE,
    "altitude": num("Altitude, m", default=0.0), "date": DAY,
    "rs": num("Measured solar radiation, MJ m-2 day-1"),
    "sunshine_hours": num("Actual sunshine duration, hours (Angstrom radiation, eq. 35)"),
    "tdew": num("Dew point, °C"), "rh_max": num("Maximum relative humidity, %"),
    "rh_min": num("Minimum relative humidity, %"), "rh_mean": num("Mean relative humidity, %"),
    "ea": num("Actual vapour pressure, kPa (replaces the humidity inputs)"),
    "wind": num("Wind speed at wind_height, m/s (unset: u2 = 2 m/s assumed)"),
    "wind_height": num("Anemometer height, m", default=2.0),
    "g": num("Soil heat flux G, MJ m-2 day-1", default=0.0),
    "coastal": {"type": "boolean", "description": "Coastal site: kRs 0.19 instead of 0.16 when Rs is estimated "
                                                  "from the temperature range", "default": False},
    "tmean": num("Mean temperature, °C (unset = (tmax + tmin) / 2)"),
    "t_previous_month": num("Monthly ET0: mean temperature of the previous month, °C (G from eq. 43)"),
    "t_next_month": num("Monthly ET0: mean temperature of the next month, °C (with t_previous_month: eq. 42)"),
}, ("tmax", "tmin", "latitude"))

ET0_HOURLY = obj({
    "temperature": num("Mean air temperature of the hour, °C"), "rh": num("Mean relative humidity of the hour, %"),
    "wind": num("Wind speed at wind_height, m/s"), "latitude": LATITUDE,
    "longitude_west": num("Longitude of the site, degrees WEST of Greenwich (FAO-56 Lm)"),
    "tz_center_west": num("Longitude of the centre of the local time zone, degrees west of Greenwich (FAO-56 Lz)"),
    "hour_mid": num("Standard clock time at the midpoint of the hour, e.g. 14.5 for 14:00-15:00"),
    "altitude": num("Altitude, m", default=0.0), "date": DAY,
    "rs": num("Solar radiation of the hour, MJ m-2 h-1 (unset = 0)"),
    "wind_height": num("Anemometer height, m", default=2.0),
}, ("temperature", "rh", "wind", "latitude", "longitude_west", "tz_center_west", "hour_mid"))

WATER_BALANCE = obj({
    "days": {"type": "array", "description": "Daily rows (forecast or measured)",
             "items": obj({"date": {"type": "string", "format": "date", "description": "YYYY-MM-DD"},
                           "et0": {"type": ["number", "null"], "description": "ET0, mm/day (null: day skipped)"},
                           "rain": {"type": ["number", "null"], "description": "Rain, mm"}})},
    "crop": CROP_FAO,
    "start": {"type": "string", "format": "date", "description": "Season start (planting / leaf-out), YYYY-MM-DD; "
                                                                 "needed unless kc_fixed"},
    "stage_lengths": STAGE_LENGTHS, "texture": TEXTURE, "theta_fc": THETA_FC, "theta_wp": THETA_WP,
    "root_depth_m": num("Root depth, m (unset = the smaller FAO-56 Table 22 value)"),
    "initial_depletion_mm": num("Root-zone depletion on the first day, mm (0 = field capacity)", default=0.0),
    "trigger_fraction_of_raw": num("Irrigate when the depletion reaches this fraction of RAW", default=1.0),
    "method": {"type": "string", "description": "Irrigation system for the efficiency: drip 0.90, sprinkler "
                                                "0.75, surface 0.60 (another name: 0.75)", "default": "drip"},
    "efficiency": num("Measured application efficiency, fraction 0.2-1 (replaces the method's value)"),
    "interception_mm": num("Daily rain below this is not counted, mm", default=2.0),
    "kc_fixed": num("One Kc for every day instead of the crop curve"),
    "area_m2": num("Irrigated area, m2 (litres and m3 in the result)"),
    "plants": {"type": "integer", "description": "Plants on the area (litres per plant)"},
    "irrigations": {"type": "object", "description": "Irrigations already given, {YYYY-MM-DD: net mm}",
                    "additionalProperties": {"type": "number"}},
    "auto_irrigate": {"type": "boolean", "description": "Propose a refill to field capacity when the trigger is "
                                                        "reached", "default": True},
}, ("crop",))

GDD = obj({
    "rows": DAILY_TEMPS,
    "base_c": num("Base temperature, °C, from the crop's / pest's source (or a preset)"),
    "upper_c": num("Upper cutoff temperature, °C"),
    "preset": {"type": "string", "enum": ["grapevine", "maize", "wheat", "codling_moth", "olive_fly"],
               "description": "Cited base / upper temperatures (replace base_c / upper_c)"},
    "method": {"type": "string", "enum": ["average", "modified", "sine"], "default": "average",
               "description": "average (Tmean - base), modified (temperatures clipped to [base, upper]), sine "
                              "(single sine, horizontal cutoffs)"},
    "start": {"type": "string", "format": "date", "description": "First day counted, YYYY-MM-DD"},
    "end": {"type": "string", "format": "date", "description": "Last day counted, YYYY-MM-DD"},
    "target": num("Degree days whose date of reaching is reported"),
})

DOSE_UNITS = ["kg", "g", "L", "mL", "cc", "hL"]
DOSE = obj({
    "area_ha": num("Treated area, ha (1 ha = 10 000 m2)"),
    "dose_per_ha": num("Label dose per hectare, in dose_unit"),
    "dose_unit": {"type": "string", "enum": DOSE_UNITS, "default": "L", "description": "Unit of dose_per_ha"},
    "concentration_per_hl": num("Label dose per hectolitre of water, in concentration_unit (with a water "
                                "volume)"),
    "concentration_unit": {"type": "string", "enum": DOSE_UNITS, "default": "mL",
                           "description": "Unit of concentration_per_hl"},
    "water_l_per_ha": num("Sprayer water volume, L/ha"),
    "reference_water_l_per_ha": num("The label's reference water volume, L/ha (wins for the per-hL dose)"),
    "tank_l": num("Tank volume, L (per-tank amounts; needs water_l_per_ha)"),
    "copper_percent": num("Metallic copper content of a product in kg, %"),
    "product": {"type": "string", "description": "Product name (echoed in the result)"},
}, ("area_ha",))

SOIL = obj({
    "total_n_permille": {"type": "number", "description": "Total nitrogen, ‰"},
    "organic_matter_pct": {"type": "number", "description": "Organic matter, %"},
    "cn_ratio": {"type": "number", "description": "C/N ratio"},
    "olsen_p2o5_ppm": {"type": "number", "description": "Olsen phosphorus as P2O5, ppm"},
    "k2o_ppm": {"type": "number", "description": "Exchangeable potassium as K2O, ppm"},
    "total_limestone_pct": {"type": "number", "description": "Total limestone, %"},
    "sand_pct": {"type": "number", "description": "Sand, %"},
    "clay_pct": {"type": "number", "description": "Clay, %"},
    "texture": {"type": "string", "description": "Texture when sand / clay are unknown (sandy, loam, clay or a "
                                                 "USDA class)"},
}, description="The analysis in the units of soil_report's 'normalised' result; sand_pct + clay_pct or texture "
               "needed")


COMPUTE_OPERATIONS: dict[str, OperationSpec] = {
    "et0": OperationSpec(
        "FAO-56 Penman-Monteith ET0 of a day (mm/day) with the intermediate values; monthly ET0 with "
        "t_previous_month; missing humidity, radiation or wind replaced by the FAO-56 missing-data rules (listed in "
        "the result's assumptions)", ET0),
    "et0_hourly": OperationSpec("FAO-56 hourly Penman-Monteith ET0 (eq. 53), mm/h", ET0_HOURLY),
    "hargreaves": OperationSpec(
        "Hargreaves ET0 from temperatures only (FAO-56 eq. 52), mm/day: a fallback, less accurate",
        obj({"tmax": num("Maximum temperature, °C"), "tmin": num("Minimum temperature, °C"), "latitude": LATITUDE,
             "date": DAY}, ("tmax", "tmin", "latitude"))),
    "crop": OperationSpec("FAO-56 Kc ini / mid / end, height, rooting depth, depletion fraction and stage lengths "
                          "of a crop", obj({"crop": CROP_FAO}, ("crop",))),
    "kc_curve": OperationSpec(
        "Kc of each day (weekly over the season unless days are given) with its stage; climate-adjusted with u2 and "
        "rh_min (FAO-56 eq. 62 / 65)",
        obj({"crop": CROP_FAO,
             "start": {"type": "string", "format": "date", "description": "Season start, YYYY-MM-DD (unset = "
                                                                          "today)"},
             "stage_lengths": STAGE_LENGTHS,
             "table_row": {"type": "integer", "default": 0,
                           "description": "Which FAO-56 Table 11 row of the crop (0 = first), clamped to the rows "
                                          "available"},
             "u2": num("Mean wind at 2 m in the mid / late season, m/s (with rh_min)"),
             "rh_min": num("Mean minimum relative humidity in the mid / late season, % (with u2)"),
             "days": {"type": "array", "items": {"type": "string", "format": "date"},
                      "description": "Dates whose Kc is wanted, YYYY-MM-DD"}}, ("crop",))),
    "water_balance": OperationSpec(
        "Daily FAO-56 root-zone water balance (ch. 8) over given ET0 / rain rows: depletion, Ks, proposed "
        "irrigations (net, gross, litres); needs texture or theta_fc + theta_wp, and start or kc_fixed",
        WATER_BALANCE),
    "irrigation_volume": OperationSpec(
        "Litres / m3 for a depth over an area, per plant, and the dripper run time",
        obj({"depth_mm": num("Net irrigation depth, mm"), "area_m2": num("Area, m2"),
             "plants": {"type": "integer", "description": "Plants on the area"},
             "emitters_per_plant": {"type": "integer", "description": "Drippers per plant"},
             "emitter_flow_lph": num("Flow of one dripper, L/h"),
             "efficiency": num("Application efficiency, fraction", default=1.0)}, ("depth_mm",))),
    "soil_water": OperationSpec(
        "Field capacity and wilting point (measured, else FAO-56 Table 19 mid-range); TAW / RAW with root_depth_m "
        "and p",
        obj({"texture": TEXTURE, "theta_fc": THETA_FC, "theta_wp": THETA_WP,
             "root_depth_m": num("Root depth, m"), "p": num("Depletion fraction p (0-1)")})),
    "gdd": OperationSpec("Growing degree days over daily rows, cumulative, and the date a target is reached", GDD),
    "winkler": OperationSpec(
        "Winkler index (degree days base 10 °C, 1 Apr - 31 Oct; south 1 Oct - 30 Apr) and region I-V",
        obj({"rows": DAILY_TEMPS, "latitude": LATITUDE_45, "year": YEAR}, ("year",))),
    "huglin": OperationSpec(
        "Huglin heliothermal index (1 Apr - 30 Sep; south 1 Oct - 31 Mar) and its class",
        obj({"rows": HUGLIN_ROWS, "latitude": LATITUDE_45, "year": YEAR}, ("year",))),
    "chilling": OperationSpec(
        "Weinberger chilling hours (<= 7.2 °C) and Utah chill units from hourly temperatures",
        obj({"hours": {"type": "array", "description": "Hourly rows",
                       "items": obj({"time": {"type": "string", "description": "Time, ISO 8601"},
                                     "temperature": {"type": ["number", "null"],
                                                     "description": "Air temperature, °C"}})}})),
    "frost": OperationSpec(
        "Last spring / first autumn frost dates (median, extremes, 1 year in 10) and the frost-free season from "
        "daily minima; needs at least one year with 300+ days",
        obj({"rows": {"type": "array", "description": "Daily rows",
                      "items": obj({"date": {"type": "string", "format": "date", "description": "YYYY-MM-DD"},
                                    "tmin": {"type": ["number", "null"], "description": "Minimum temperature, °C"}})},
             "threshold_c": num("Frost threshold on the daily minimum, °C", default=0.0),
             "latitude": LATITUDE_45})),
    "downy_mildew": OperationSpec(
        "Grapevine downy mildew 3-10 rule (Baldacci 1947): the days a primary infection is possible",
        obj({"days": RAIN_DAYS, "shoots_cm": {"type": "number", "description": "Shoot length, cm"},
             "bbch": {"type": "integer", "description": "BBCH stage when the shoot length is unknown (53+ counts as "
                                                         "shoots over 10 cm)"}})),
    "olive_fly": OperationSpec(
        "Olive fly (Bactrocera oleae) degree days above 9 °C (30 °C cutoff, single sine), generation equivalents "
        "and the days with Tmax >= 35 °C",
        obj({"days": DAILY_TEMPS,
             "start": {"type": "string", "format": "date", "description": "First day counted, YYYY-MM-DD"}})),
    "dose": OperationSpec(
        "Product amount from the LABEL dose given (per ha or per hL with the water volume): total, per tank, "
        "metallic copper; never a dose of its own", DOSE),
    "pre_harvest": OperationSpec(
        "Earliest harvest date = treatment date + the label's pre-harvest interval",
        obj({"date": {**DATE, "description": "Treatment date, YYYY-MM-DD (unset = today)"},
             "phi_days": {"type": "integer", "minimum": 0, "description": "Pre-harvest interval from the label, days"},
             "reentry_hours": {"type": "integer", "description": "Re-entry interval from the label, hours"}},
            ("phi_days",))),
    "organic_check": OperationSpec(
        "Whether active substances are in the organic-farming list (EU 2021/1165 Annex I, the version bundled or "
        "the setting agriculture.organic_list_file), with their conditions",
        obj({"substances": {"type": "array", "items": {"type": "string"}, "description": "Active substance names"}})),
    "quarantine_check": OperationSpec(
        "Which names match an EU priority quarantine pest (Delegated Regulation 2019/1702 list), with the "
        "official-service warning",
        obj({"names": {"type": "array", "items": {"type": "string"},
                       "description": "Scientific or common names to check"}})),
    "soil_report": OperationSpec(
        "Reads a soil analysis (CSV 'parameter;value;unit' or plain text; PDF: pass its text) and normalises the "
        "values for fertiliser_plan; the file is the tool's top-level path argument",
        obj({"text": {"type": "string", "description": "Text of the report (when no path is given)"}})),
    "texture": OperationSpec(
        "USDA texture class from sand / silt / clay (sum 95-105 %)",
        obj({"sand_pct": num("Sand, %"), "silt_pct": num("Silt, %"), "clay_pct": num("Clay, %")},
            ("sand_pct", "silt_pct", "clay_pct"))),
    "fertiliser_plan": OperationSpec(
        "N / P2O5 / K2O balance of a tree crop for one year by Regione Marche's method and tables (kiwi, apricot, "
        "cherry, apple, pear, peach, nectarine, plum, olive, hazelnut, walnut, grapevine_hill / _plain; Italian "
        "names accepted) or the user's uptake coefficients",
        obj({"crop": {"type": "string", "description": "Tree crop of the Marche table (unless uptake is given)"},
             "yield_t_ha": num("Expected yield, t/ha"), "soil": SOIL,
             "drainage": {"type": "string", "enum": ["slow", "normal", "fast"], "default": "normal",
                          "description": "Soil drainage (N immobilisation)"},
             "depth_cm": {"type": "integer", "default": 40, "description": "Soil depth worked, cm (>= 40 uses the "
                                                                          "40 cm constant, less the 30 cm one)"},
             "rain_oct_jan_mm": num("Rain 1 Oct - 31 Jan, mm (unset: all ready N assumed leached)"),
             "legume_green_manure": {"type": "boolean", "default": False,
                                     "description": "A legume green manure was buried"},
             "previous_manure_n_kg_ha": num("N of last year's manure, kg/ha", default=0.0),
             "uptake": {"type": "array", "items": {"type": "number"}, "maxItems": 3,
                        "description": "Own uptake coefficients [N, P2O5, K2O], kg per quintal of product (three "
                                       "values; empty = the Marche table)"}},
            ("yield_t_ha", "soil"))),
    "manure": OperationSpec(
        "Tonnes of manure / compost supplying a nutrient amount (t/ha = target / (content x efficiency))",
        obj({"nutrient_kg_ha": num("Nutrient to supply, kg/ha"),
             "content_kg_per_t": num("Nutrient content of the manure, kg per tonne (> 0)"),
             "efficiency": num("Efficiency, fraction (0-1]", default=1.0),
             "area_ha": num("Area, ha", default=1.0),
             "nutrient": {"type": "string", "default": "N", "description": "Nutrient label (echoed)"}},
            ("nutrient_kg_ha", "content_kg_per_t"))),
    "soil_kg_ha": OperationSpec(
        "mg/kg of soil to kg/ha in a layer (mg/kg x bulk density x depth cm x 0.1)",
        obj({"mg_per_kg": num("Concentration, mg/kg"), "depth_cm": num("Layer depth, cm"),
             "bulk_density": num("Bulk density, t/m3")}, ("mg_per_kg", "depth_cm", "bulk_density"))),
    "must": OperationSpec(
        "Every must scale (°Brix, SG, Oechsle, Baumé) from one reading, sugar g/L and potential alcohol % vol",
        obj({"brix": num("°Brix (0-45)"), "sg": num("Specific gravity (0.99-1.20)"), "oechsle": num("°Oechsle"),
             "baume": num("°Baumé"), "sugar_g_l": num("Laboratory sugar, g/L (replaces the estimate)"),
             "non_sugar_brix": num("Non-sugar solids subtracted from °Brix for the sugar estimate", default=2.5)})),
    "so2": OperationSpec(
        "SO2 addition for a free or molecular target at the wine's pH: grams of SO2, potassium metabisulphite, mL of "
        "a solution",
        obj({"volume_l": num("Wine volume, L"), "ph": num("Wine pH"),
             "free_now_mg_l": num("Free SO2 now, mg/L", default=0.0),
             "target_free_mg_l": num("Target free SO2, mg/L"),
             "target_molecular_mg_l": num("Target molecular SO2, mg/L (when no free target)"),
             "solution_percent": num("SO2 solution strength, % w/v")}, ("volume_l", "ph"))),
    "acidity": OperationSpec(
        "Tartaric acid to add, or deacidifier to remove acidity, for a TA target (stoichiometric)",
        obj({"volume_l": num("Volume, L"), "ta_now_g_l": num("Titratable acidity now, g/L"),
             "ta_target_g_l": num("Target titratable acidity, g/L"),
             "expressed_as": {"type": "string", "default": "tartaric",
                              "description": "TA expressed as tartaric, or sulphuric (converted x 1.530)"},
             "deacidifier": {"type": "string", "default": "potassium_bicarbonate",
                             "description": "potassium_bicarbonate (any name starting with 'potassium'); "
                                            "anything else is calcium carbonate"}},
            ("volume_l", "ta_now_g_l", "ta_target_g_l"))),
    "enrichment": OperationSpec(
        "Litres of rectified concentrated must to raise the potential alcohol (sugar mass balance)",
        obj({"volume_l": num("Must volume, L"), "delta_vol": num("Increase of potential alcohol, % vol"),
             "concentrate_sugar_g_l": num("Sugar of the concentrate, g/L"),
             "must_sugar_g_l": num("Sugar of the must, g/L", default=0.0)},
            ("volume_l", "delta_vol", "concentrate_sugar_g_l"))),
    "oil_yield": OperationSpec(
        "Olive oil yield %, kg, litres (density 0.915 kg/L) from the olives and the oil or the yield %",
        obj({"olives_kg": num("Olives, kg"), "oil_kg": num("Oil, kg"), "oil_l": num("Oil, L"),
             "yield_percent": num("Expected yield, %")}, ("olives_kg",))),
    "olive_maturity": OperationSpec(
        "Jaén olive maturity index from the olives counted in colour classes 0-7",
        obj({"counts": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 8, "maxItems": 8,
                        "description": "Olives in classes 0..7 (a sample of 100 is the method's)"}}, ("counts",))),
    "grape_ripeness": OperationSpec(
        "°Brix / TA ratio and potential alcohol of grapes",
        obj({"brix": num("°Brix"), "ta_g_l": num("Titratable acidity, g/L as tartaric"), "ph": num("pH")},
            ("brix", "ta_g_l"))),
    "bbch": OperationSpec(
        "BBCH stage of a code, the closest stages to a description, or the whole scale (neither given)",
        obj({"scale": {"type": "string", "default": "general",
                       "description": "general, grapevine or olive (Italian names such as vite, olivo accepted)"},
             "code": {"type": "integer", "description": "BBCH code"},
             "text": {"type": "string", "description": "Description of the stage, matched by its words"}})),
    "rotation": OperationSpec(
        "Flags the same botanical family on the same bed within gap_years; unknown crops are listed",
        obj({"plan": {"type": "array", "description": "Crops per bed and year",
                      "items": obj({"bed": {"type": "string", "description": "Bed name"},
                                    "year": {"type": "integer", "description": "Year"},
                                    "crop": {"type": "string", "description": "Crop"}}, ("year",))},
             "gap_years": {"type": "integer", "description": "Minimum years between crops of the same family (0 or "
                                                           "unset = the setting agriculture.rotation_gap_years)"}})),
    "companions": OperationSpec(
        "Traditional companion / antagonist pairs among the crops (tradition with limited evidence)",
        obj({"crops": {"type": "array", "items": {"type": "string"}, "description": "Crop names"}})),
    "germination": OperationSpec(
        "Germination % with its 95 % Wilson interval and the seeds to sow for a target number of plants",
        obj({"sown": {"type": "integer", "minimum": 1, "description": "Seeds in the test"},
             "germinated": {"type": "integer", "minimum": 0, "default": 0, "description": "Seeds that germinated"},
             "target_plants": {"type": "integer", "description": "Plants wanted"},
             "field_factor": num("Expected field emergence relative to the test, fraction", default=1.0)},
            ("sown",))),
}
