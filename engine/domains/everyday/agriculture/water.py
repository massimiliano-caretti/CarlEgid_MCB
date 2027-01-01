"""
Soil water and irrigation (FAO-56 chapter 8, Allen et al. 1998).

  SOILS             Table 19: typical field capacity and wilting point (m3/m3, ranges) per USDA texture class;
                    the middle of each range is used unless the user gives the measured values
  TAW / RAW         eq. 82 / 83: TAW = 1000 (thetaFC - thetaWP) Zr, RAW = p TAW
  water_balance()   the daily root-zone depletion (eq. 85): Dr,i = Dr,i-1 - (P - RO) - I + ETc,adj + DP, with the
                    water-stress coefficient Ks (eq. 84) when Dr > RAW; effective rain = rain above a small
                    interception threshold, limited by the room in the root zone (the excess drains: DP, eq. 88)
  irrigation        net depth to refill to field capacity when Dr reaches the trigger (RAW by default), gross depth
                    with the field application efficiency of the system (drip 0.90, sprinkler 0.75, surface 0.60 by
                    default: FAO Irrigation Water Management Training Manual 3, Brouwer & Heibloem 1986; the user's
                    measured efficiency wins), litres per plant / per hectare
"""

from __future__ import annotations

from engine.domains.everyday.agriculture import AgricultureError, crops

SOURCE_SOILS = "FAO-56 Table 19 (typical soil water characteristics)"
# texture: (thetaFC min, max, thetaWP min, max)
SOILS: dict[str, tuple[float, float, float, float]] = {
    "sand": (0.07, 0.17, 0.02, 0.07),
    "loamy_sand": (0.11, 0.19, 0.03, 0.10),
    "sandy_loam": (0.18, 0.28, 0.06, 0.16),
    "loam": (0.20, 0.30, 0.07, 0.17),
    "silt_loam": (0.22, 0.36, 0.09, 0.21),
    "silt": (0.28, 0.36, 0.12, 0.22),
    "silty_clay_loam": (0.30, 0.37, 0.17, 0.24),
    "silty_clay": (0.30, 0.42, 0.17, 0.29),
    "clay": (0.32, 0.40, 0.20, 0.24),
}
SOIL_ALIASES = {"sabbia": "sand", "sabbioso": "sand", "sabbioso franco": "loamy_sand", "franco sabbioso": "sandy_loam",
                "franco": "loam", "medio impasto": "loam", "franco limoso": "silt_loam", "limo": "silt",
                "limoso": "silt", "franco limoso argilloso": "silty_clay_loam", "argilloso limoso": "silty_clay",
                "argilla": "clay", "argilloso": "clay"}
EFFICIENCY = {"drip": 0.90, "sprinkler": 0.75, "surface": 0.60}
EFFICIENCY_SOURCE = "FAO Irrigation Water Management Training Manual 3 (Brouwer & Heibloem 1986)"
INTERCEPTION_MM = 2.0          # daily rain below this is taken as intercepted / evaporated (configurable per call)


def soil_key(name: str) -> str:
    text = str(name or "").strip().lower().replace("-", " ")
    key = text.replace(" ", "_")
    if key in SOILS:
        return key
    if text in SOIL_ALIASES:
        return SOIL_ALIASES[text]
    raise AgricultureError(f"soil texture {name!r} unknown; one of {', '.join(SOILS)} (or give theta_fc and theta_wp "
                           "from the soil analysis)")


def soil_water(texture: str | None = None, theta_fc: float | None = None, theta_wp: float | None = None) -> dict:
    """thetaFC and thetaWP: the user's measured values, else the middle of the Table 19 ranges."""
    if theta_fc is not None and theta_wp is not None:
        if not 0 < float(theta_wp) < float(theta_fc) < 1:
            raise AgricultureError("theta_wp < theta_fc, both as fractions (m3/m3), e.g. 0.12 and 0.30")
        return {"theta_fc": float(theta_fc), "theta_wp": float(theta_wp), "source": "measured values given by the user"}
    key = soil_key(texture or "")
    fc_lo, fc_hi, wp_lo, wp_hi = SOILS[key]
    return {"texture": key, "theta_fc": round((fc_lo + fc_hi) / 2, 3), "theta_wp": round((wp_lo + wp_hi) / 2, 3),
            "theta_fc_range": [fc_lo, fc_hi], "theta_wp_range": [wp_lo, wp_hi],
            "source": f"{SOURCE_SOILS}: middle of the range for {key.replace('_', ' ')}"}


def taw_raw(theta_fc: float, theta_wp: float, root_depth_m: float, p: float) -> tuple[float, float]:
    """TAW and RAW in mm (eq. 82, 83)."""
    if root_depth_m <= 0:
        raise AgricultureError("root depth must be positive (m)")
    taw = 1000 * (theta_fc - theta_wp) * root_depth_m
    return taw, p * taw


def water_balance(days: list[dict], crop: str, start: str | None = None, lengths: list[int] | None = None,
                  texture: str | None = None, theta_fc: float | None = None, theta_wp: float | None = None,
                  root_depth_m: float | None = None, initial_depletion_mm: float = 0.0,
                  trigger_fraction_of_raw: float = 1.0, method: str = "drip", efficiency: float | None = None,
                  interception_mm: float = INTERCEPTION_MM, kc_fixed: float | None = None,
                  area_m2: float | None = None, plants: int | None = None, irrigations: dict | None = None,
                  auto_irrigate: bool = True) -> dict:
    """
    Daily water balance over the rows {date, et0, rain} (forecast or measured). Kc comes from the crop curve (start
    + stage lengths) or kc_fixed; irrigations already given {date: mm} are applied; with auto_irrigate the balance
    proposes an irrigation (refill to field capacity) each day the depletion would pass the trigger.
    """
    info = crops.crop_info(crop)
    soil = soil_water(texture, theta_fc, theta_wp)
    zr = float(root_depth_m) if root_depth_m else info["root_depth_m"][0]     # smaller Zr: scheduling (FAO-56)
    p_table = info["depletion_fraction_p"]
    eff = float(efficiency) if efficiency else EFFICIENCY.get(method, 0.75)
    if not 0.2 <= eff <= 1.0:
        raise AgricultureError("application efficiency: a fraction between 0.2 and 1")
    notes = [f"crop {info['label']}: Kc from {crops.SOURCE_KC}", f"soil: {soil['source']}",
             f"root depth {zr} m ({'given' if root_depth_m else 'smaller value of ' + crops.SOURCE_ROOTS + ', for scheduling'})",
             f"p = {p_table} at ETc 5 mm/day, adjusted daily for ETc ({crops.SOURCE_ROOTS} footnote)",
             f"daily rain under {interception_mm} mm not counted (interception); runoff not modelled",
             f"application efficiency {eff} ({'given' if efficiency else EFFICIENCY_SOURCE + ', ' + method})"]
    stage = None
    if kc_fixed is None:
        if not start:
            raise AgricultureError("give the season start (planting / leaf-out date) or kc_fixed")
        stage, stage_note = crops.stage_lengths(info["crop"], lengths)
        notes.append(stage_note)
    from datetime import date

    taw, _ = taw_raw(soil["theta_fc"], soil["theta_wp"], zr, p_table)
    depletion = min(max(float(initial_depletion_mm), 0.0), taw)
    given = {str(k)[:10]: float(v) for k, v in (irrigations or {}).items()}
    rows, total_net, total_gross, total_etc, total_rain_eff, total_dp = [], 0.0, 0.0, 0.0, 0.0, 0.0
    for day in days:
        when = str(day.get("date"))[:10]
        et0 = day.get("et0")
        if et0 is None:
            rows.append({"date": when, "note": "no ET0: day skipped"})
            continue
        if kc_fixed is not None:
            kc, phase = float(kc_fixed), "fixed Kc"
        else:
            kc, phase = crops.kc_on(date.fromisoformat(when), date.fromisoformat(str(start)[:10]), stage,
                                    info["kc_ini"], info["kc_mid"], info["kc_end"])
        etc = kc * float(et0)
        p = crops.adjusted_p(p_table, etc)
        raw = p * taw
        ks = 1.0 if depletion <= raw else max((taw - depletion) / ((1 - p) * taw), 0.0)       # eq. 84
        etc_adj = ks * etc
        rain = float(day.get("rain") or 0.0)
        effective = rain if rain >= interception_mm else 0.0
        irrigation_net = given.get(when, 0.0)
        depletion_new = depletion - effective - irrigation_net + etc_adj
        deep = 0.0
        if depletion_new < 0:
            deep, depletion_new = -depletion_new, 0.0                       # water above field capacity drains (DP)
        proposed = 0.0
        if auto_irrigate and depletion_new >= trigger_fraction_of_raw * raw and depletion_new > 0:
            proposed = depletion_new                                       # refill the root zone to field capacity
            depletion_new = 0.0
        depletion = min(depletion_new, taw)
        net = irrigation_net + proposed
        total_net += net
        total_gross += net / eff
        total_etc += etc_adj
        total_rain_eff += effective
        total_dp += deep
        row = {"date": when, "et0": round(float(et0), 2), "kc": round(kc, 3), "stage": phase, "etc_mm": round(etc, 2),
               "ks": round(ks, 3), "rain_mm": round(rain, 1), "effective_rain_mm": round(effective, 1),
               "depletion_end_mm": round(depletion, 1), "raw_mm": round(raw, 1)}
        if irrigation_net:
            row["irrigation_given_mm"] = round(irrigation_net, 1)
        if proposed:
            row["irrigate_net_mm"] = round(proposed, 1)
            row["irrigate_gross_mm"] = round(proposed / eff, 1)
            if area_m2:
                row["irrigate_litres_area"] = round(proposed / eff * float(area_m2), 0)
            if area_m2 and plants:
                row["irrigate_litres_per_plant"] = round(proposed / eff * float(area_m2) / int(plants), 1)
        if deep:
            row["deep_percolation_mm"] = round(deep, 1)
        rows.append(row)
    summary = {"taw_mm": round(taw, 1), "theta_fc": soil["theta_fc"], "theta_wp": soil["theta_wp"],
               "root_depth_m": zr, "etc_total_mm": round(total_etc, 1),
               "effective_rain_total_mm": round(total_rain_eff, 1), "irrigation_net_total_mm": round(total_net, 1),
               "irrigation_gross_total_mm": round(total_gross, 1), "deep_percolation_mm": round(total_dp, 1),
               "final_depletion_mm": round(depletion, 1)}
    if area_m2:
        summary["irrigation_gross_total_m3"] = round(total_gross * float(area_m2) / 1000, 2)
        summary["note_volume"] = "1 mm over 1 m2 = 1 litre; 1 mm over 1 ha = 10 m3"
    return {"summary": summary, "days": rows, "notes": notes,
            "method": "FAO-56 chapter 8 root-zone water balance (eq. 82-88), single crop coefficient"}


def irrigation_volume(depth_mm: float, area_m2: float | None = None, plants: int | None = None,
                      emitters_per_plant: int | None = None, emitter_flow_lph: float | None = None,
                      efficiency: float = 1.0) -> dict:
    """Litres for a depth over an area, per plant, and the run time of the drippers."""
    gross = float(depth_mm) / max(float(efficiency), 0.01)
    out = {"depth_net_mm": float(depth_mm), "depth_gross_mm": round(gross, 2), "efficiency": efficiency}
    if area_m2:
        litres = gross * float(area_m2)
        out.update({"litres": round(litres, 1), "m3": round(litres / 1000, 3)})
        if plants:
            per_plant = litres / int(plants)
            out["litres_per_plant"] = round(per_plant, 2)
            if emitters_per_plant and emitter_flow_lph:
                minutes = per_plant / (int(emitters_per_plant) * float(emitter_flow_lph)) * 60
                out["run_time_minutes"] = round(minutes, 1)
    return out
