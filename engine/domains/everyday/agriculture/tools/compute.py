"""The AgriComputeTool tool."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

from engine.domains.everyday.agriculture.compute_specs import COMPUTE_OPERATIONS
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.everyday.agriculture.tools.common import _options, _result


def _num(args: dict, key: str, default=None):
    from engine.domains.everyday.agriculture import number

    value = args.get(key, default)
    return None if value is None or value == "" else number(value, key)


# --------------------------------------------------------------------------- #
# agri_compute
# --------------------------------------------------------------------------- #

def _compute(operation: str, args: dict, context: ToolContext, base: Path) -> tuple[object, list[str]]:
    from engine.domains.everyday.agriculture import (AgricultureError, crops, et0, garden, phenology, risk, soil, thermal, treatments,
                                    water, wine)

    options = _options(context)
    if operation == "et0":
        g = _num(args, "g", 0.0)
        if args.get("t_previous_month") is not None:
            tmean = _num(args, "tmean")          # 0 °C is a mean, not a missing one (review 2026-10-29)
            if tmean is None:
                tmean = (_num(args, "tmax") + _num(args, "tmin")) / 2
            g = et0.soil_heat_flux_monthly(tmean, _num(args, "t_previous_month"), _num(args, "t_next_month"))
        result = et0.et0_daily(_num(args, "tmax"), _num(args, "tmin"), _num(args, "latitude"),
                               _num(args, "altitude", 0.0), args.get("date") or date.today().isoformat(),
                               rs=_num(args, "rs"), sunshine_hours=_num(args, "sunshine_hours"),
                               tdew=_num(args, "tdew"), rh_max=_num(args, "rh_max"), rh_min=_num(args, "rh_min"),
                               rh_mean=_num(args, "rh_mean"), wind=_num(args, "wind"),
                               wind_height=_num(args, "wind_height", 2.0), g=g, coastal=bool(args.get("coastal")),
                               tmean=_num(args, "tmean"), ea=_num(args, "ea"))
        return result, [et0.SOURCE]
    if operation == "et0_hourly":
        return et0.et0_hourly(_num(args, "temperature"), _num(args, "rh"), _num(args, "wind"), _num(args, "latitude"),
                              _num(args, "longitude_west"), _num(args, "tz_center_west"), _num(args, "altitude", 0.0),
                              args.get("date") or date.today().isoformat(), _num(args, "hour_mid"),
                              rs=_num(args, "rs"), wind_height=_num(args, "wind_height", 2.0)), []
    if operation == "hargreaves":
        return et0.hargreaves(_num(args, "tmax"), _num(args, "tmin"), _num(args, "latitude"),
                              args.get("date") or date.today().isoformat()), []
    if operation == "crop":
        return crops.crop_info(str(args.get("crop") or "")), []
    if operation == "kc_curve":
        return crops.kc_curve(str(args.get("crop") or ""), str(args.get("start") or date.today().isoformat()),
                              args.get("stage_lengths"), int(args.get("table_row") or 0), _num(args, "u2"),
                              _num(args, "rh_min"), args.get("days")), []
    if operation == "water_balance":
        result = water.water_balance(
            list(args.get("days") or []), str(args.get("crop") or ""), args.get("start"), args.get("stage_lengths"),
            args.get("texture"), _num(args, "theta_fc"), _num(args, "theta_wp"), _num(args, "root_depth_m"),
            # a trigger of 0 (irrigate at any depletion) is legal, no longer replaced by 1 (review 2026-10-29)
            _num(args, "initial_depletion_mm", 0.0) or 0.0, _num(args, "trigger_fraction_of_raw", 1.0),
            str(args.get("method") or "drip"), _num(args, "efficiency"), _num(args, "interception_mm", 2.0),
            _num(args, "kc_fixed"), _num(args, "area_m2"), args.get("plants"), args.get("irrigations"),
            args.get("auto_irrigate", True) is not False)
        return result, []
    if operation == "irrigation_volume":
        return water.irrigation_volume(_num(args, "depth_mm"), _num(args, "area_m2"), args.get("plants"),
                                       args.get("emitters_per_plant"), _num(args, "emitter_flow_lph"),
                                       _num(args, "efficiency", 1.0) or 1.0), []
    if operation == "soil_water":
        info = water.soil_water(args.get("texture"), _num(args, "theta_fc"), _num(args, "theta_wp"))
        if args.get("root_depth_m") and args.get("p") is not None:
            taw, raw = water.taw_raw(info["theta_fc"], info["theta_wp"], _num(args, "root_depth_m"), _num(args, "p"))
            info.update({"taw_mm": round(taw, 1), "raw_mm": round(raw, 1)})
        return info, ["TAW = 1000 (thetaFC - thetaWP) Zr; RAW = p TAW (FAO-56 eq. 82-83)"]
    if operation == "gdd":
        base, upper = _num(args, "base_c"), _num(args, "upper_c")
        notes = []
        if args.get("preset"):
            preset = thermal.BASES.get(str(args["preset"]))
            if preset is None:
                raise AgricultureError(f"preset: one of {', '.join(thermal.BASES)}")
            base, upper = preset[0], preset[1]
            notes.append(f"base {base} °C, upper {upper} °C: {preset[2]}")
        if base is None:
            raise AgricultureError("give base_c (the crop's / pest's base temperature from its source) or a preset")
        return thermal.gdd_series(list(args.get("rows") or []), base, upper, str(args.get("method") or "average"),
                                  args.get("start"), args.get("end"), _num(args, "target")), notes
    if operation == "winkler":
        return thermal.winkler(list(args.get("rows") or []), _num(args, "latitude", 45.0), int(args.get("year"))), []
    if operation == "huglin":
        return thermal.huglin(list(args.get("rows") or []), _num(args, "latitude", 45.0), int(args.get("year"))), []
    if operation == "chilling":
        return thermal.chilling(list(args.get("hours") or [])), []
    if operation == "frost":
        return thermal.frost_statistics(list(args.get("rows") or []), _num(args, "threshold_c", 0.0) or 0.0,
                                        _num(args, "latitude", 45.0)), []
    if operation == "downy_mildew":
        return risk.downy_mildew_310(list(args.get("days") or []), _num(args, "shoots_cm"), args.get("bbch")), []
    if operation == "olive_fly":
        return risk.olive_fly(list(args.get("days") or []), args.get("start")), []
    if operation == "dose":
        return treatments.dose(_num(args, "area_ha"), _num(args, "dose_per_ha"), str(args.get("dose_unit") or "L"),
                               _num(args, "concentration_per_hl"), str(args.get("concentration_unit") or "mL"),
                               _num(args, "water_l_per_ha"), _num(args, "reference_water_l_per_ha"),
                               _num(args, "tank_l"), _num(args, "copper_percent"), str(args.get("product") or "")), []
    if operation == "pre_harvest":
        return treatments.pre_harvest(str(args.get("date") or date.today().isoformat()), int(args.get("phi_days")),
                                      args.get("reentry_hours")), []
    if operation == "organic_check":
        names = args.get("substances") or []
        return treatments.organic_check([str(n) for n in names], options.organic_list_file), []
    if operation == "quarantine_check":
        hits = treatments.quarantine_matches([str(n) for n in args.get("names") or []], options.quarantine_list_file)
        return {"matches": hits, "checked": args.get("names") or []}, []
    if operation == "soil_report":
        if args.get("path"):
            path = resolve_target(str(args["path"]), base)
            report = soil.read_report(path=path)
        else:
            report = soil.read_report(text=str(args.get("text") or ""))
        values, notes = soil.normalise(report)
        if values.get("sand_pct") is not None and values.get("silt_pct") is not None and \
                values.get("clay_pct") is not None:
            values["usda_texture"] = soil.texture_class(values["sand_pct"], values["silt_pct"], values["clay_pct"])
            notes.append("USDA texture class from sand / silt / clay (texture triangle)")
        return {"as_read": report, "normalised": values}, notes
    if operation == "texture":
        return {"usda_texture": soil.texture_class(_num(args, "sand_pct"), _num(args, "silt_pct"),
                                                   _num(args, "clay_pct"))}, ["USDA soil texture triangle"]
    if operation == "fertiliser_plan":
        return soil.fertiliser_plan(str(args.get("crop") or ""), _num(args, "yield_t_ha"), dict(args.get("soil") or {}),
                                    str(args.get("drainage") or "normal"), int(args.get("depth_cm") or 40),
                                    _num(args, "rain_oct_jan_mm"), bool(args.get("legume_green_manure")),
                                    _num(args, "previous_manure_n_kg_ha", 0.0) or 0.0, args.get("uptake")), []
    if operation == "manure":
        return soil.manure(_num(args, "nutrient_kg_ha"), _num(args, "content_kg_per_t"),
                           _num(args, "efficiency", 1.0) or 1.0, _num(args, "area_ha", 1.0) or 1.0,
                           str(args.get("nutrient") or "N")), []
    if operation == "soil_kg_ha":
        value = soil.kg_per_ha(_num(args, "mg_per_kg"), _num(args, "depth_cm"), _num(args, "bulk_density"))
        return {"kg_per_ha": round(value, 2)}, ["kg/ha = mg/kg x bulk density (t/m3) x depth (cm) x 0.1"]
    if operation == "must":
        return wine.must(_num(args, "brix"), _num(args, "sg"), _num(args, "oechsle"), _num(args, "baume"),
                         _num(args, "sugar_g_l"), _num(args, "non_sugar_brix", 2.5)), []      # 0 kept (review 2026-10-29)
    if operation == "so2":
        return wine.so2(_num(args, "volume_l"), _num(args, "ph"), _num(args, "free_now_mg_l", 0.0) or 0.0,
                        _num(args, "target_free_mg_l"), _num(args, "target_molecular_mg_l"),
                        _num(args, "solution_percent")), []
    if operation == "acidity":
        return wine.acidity(_num(args, "volume_l"), _num(args, "ta_now_g_l"), _num(args, "ta_target_g_l"),
                            str(args.get("expressed_as") or "tartaric"),
                            str(args.get("deacidifier") or "potassium_bicarbonate")), []
    if operation == "enrichment":
        return wine.chaptalisation_need(_num(args, "volume_l"), _num(args, "delta_vol"),
                                        _num(args, "concentrate_sugar_g_l"), _num(args, "must_sugar_g_l", 0.0) or 0.0), []
    if operation == "oil_yield":
        return wine.oil_yield(_num(args, "olives_kg"), _num(args, "oil_kg"), _num(args, "oil_l"),
                              _num(args, "yield_percent")), []
    if operation == "olive_maturity":
        return wine.olive_maturity([int(c) for c in args.get("counts") or []]), []
    if operation == "grape_ripeness":
        return wine.grape_ripeness(_num(args, "brix"), _num(args, "ta_g_l"), _num(args, "ph")), []
    if operation == "bbch":
        code = args.get("code")
        return phenology.lookup(str(args.get("scale") or "general"), None if code in (None, "") else int(code),
                                str(args.get("text") or "")), []
    if operation == "rotation":
        return garden.rotation(list(args.get("plan") or []), int(args.get("gap_years") or options.rotation_gap_years)), []
    if operation == "companions":
        return garden.companions([str(c) for c in args.get("crops") or []]), []
    if operation == "germination":
        return garden.germination(int(args.get("sown") or 0), int(args.get("germinated") or 0),
                                  args.get("target_plants"), _num(args, "field_factor", 1.0) or 1.0), []
    raise AgricultureError(f"unknown operation {operation!r}")


class AgriComputeTool(DomainTool):
    name = "agri_compute"
    group = "science"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    OPERATIONS = tuple(COMPUTE_OPERATIONS)
    description = (
        "Agriculture computations by CarlEgid's code, offline, from cited tables and the user's data (FAO-56, EU "
        "organic / quarantine lists, Regione Marche's fertilisation method, cellar stoichiometry); results carry the "
        "method / source notes. For the weather of a place use agri_weather, for a station export agri_station. "
        "args holds the operation's arguments (schema: find_tools 'agri_compute <operation>'; a wrong call is "
        "refused with the expected shape); numbers may be text with a decimal comma. Water: et0 {tmax, tmin, "
        "latitude}, et0_hourly, hargreaves, crop, kc_curve {crop, start}, water_balance {days, crop, start | "
        "kc_fixed, texture}, irrigation_volume, soil_water. Heat and risk: gdd {rows, base_c | preset}, winkler / "
        "huglin {rows, year}, chilling, frost, downy_mildew, olive_fly. Protection: dose {area_ha, dose_per_ha | "
        "concentration_per_hl} (label data only), pre_harvest, organic_check, quarantine_check. Soil: soil_report "
        "(path or text), texture, fertiliser_plan {yield_t_ha, soil}, manure, soil_kg_ha. Cellar and olive: must, "
        "so2, acidity, enrichment, oil_yield, olive_maturity, grape_ripeness. Garden: bbch, rotation, companions, "
        "germination."
    )
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    operations = COMPUTE_OPERATIONS
    input_schema = operations_input_schema(COMPUTE_OPERATIONS, tool_name="agri_compute", extra={
        "path": {"type": "string", "description": "soil_report: the report file (CSV or text), path relative to the "
                                                  "project or absolute"}})

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError

        operation = str(arguments.get("operation") or "")
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        args = dict(arguments.get("args") or {})
        if arguments.get("path"):
            args["path"] = arguments["path"]
        try:
            result, notes = await asyncio.to_thread(_compute, operation, args, context, self.path_base(context))
        except (AgricultureError, KeyError, TypeError, ValueError, OSError) as exc:
            return ToolResult.failure(f"not computed: {type(exc).__name__}: {exc}")
        if isinstance(result, dict):
            notes = list(notes) + [str(n) for n in result.pop("notes", []) or []]
        return _result(f"agri {operation}", result, context, notes)
