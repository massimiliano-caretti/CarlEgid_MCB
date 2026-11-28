"""
Weather-driven risk rules (published rules, cited) and spraying windows. They SUPPORT the decision: the regional
phytosanitary bulletins, the field monitoring (traps, leaf samples) and the product label decide.

  downy_mildew_310   grapevine downy mildew (Plasmopara viticola) primary infection, the "3-10 rule"
                     (Baldacci 1947): mean temperature >= 10 °C, rain >= 10 mm in 24-48 h, shoots >= 10 cm long.
                     Days when the rule is met are flagged; the shoot length comes from the user or the BBCH stage
                     (BBCH 53+ means shoots well above 10 cm)
  olive_fly          Bactrocera oleae: degree days above 9 °C with a 30 °C horizontal cutoff and the egg-to-adult
                     thermal constant of about 379 degree days (IOBC-WPRS, wintering populations in Liguria: lower
                     threshold 8.99 °C, 379 ± 41 DD), plus the days with Tmax >= 35 °C, when immature stages do
                     not complete development (laboratory study at 16-35 °C: no pupal development at 35 °C)
  spray_windows      hours of the forecast suitable for spraying: wind within [min, max], no rain in the hour and
                     in the next rain-free hours, temperature and humidity within limits. Defaults are the settings
                     agriculture.spray_* (good-practice values for drift and efficacy); the LABEL wins
"""

from __future__ import annotations

from engine.domains.everyday.agriculture import thermal

OLIVE_FLY_BASE, OLIVE_FLY_UPPER, OLIVE_FLY_GENERATION_DD = 9.0, 30.0, 379.0
OLIVE_FLY_HOT_C = 35.0


def downy_mildew_310(days: list[dict], shoots_cm: float | None = None, bbch: int | None = None) -> dict:
    """Rows {date, tmean | tmax+tmin, rain}: the days when the 3-10 rule is met."""
    shoots_ok = None
    if shoots_cm is not None:
        shoots_ok = float(shoots_cm) >= 10
    elif bbch is not None:
        shoots_ok = int(bbch) >= 53            # inflorescences clearly visible: shoots well past 10 cm
    flagged, rows = [], []
    for i, row in enumerate(days):
        tmean = row.get("tmean")
        if tmean is None and row.get("tmax") is not None and row.get("tmin") is not None:
            tmean = (float(row["tmax"]) + float(row["tmin"])) / 2
        rain_48h = float(row.get("rain") or 0) + (float(days[i - 1].get("rain") or 0) if i else 0.0)
        warm = tmean is not None and float(tmean) >= 10
        wet = rain_48h >= 10
        met = warm and wet and shoots_ok is not False
        rows.append({"date": row.get("date"), "tmean": None if tmean is None else round(float(tmean), 1),
                     "rain_48h_mm": round(rain_48h, 1), "rule_met": met})
        if met:
            flagged.append(row.get("date"))
    notes = ["3-10 rule (Baldacci 1947): T mean >= 10 °C, >= 10 mm rain in 24-48 h, shoots >= 10 cm"]
    if shoots_ok is None:
        notes.append("shoot length unknown: the shoot condition was assumed met; ask the user (or the BBCH stage)")
    elif shoots_ok is False:
        notes.append("shoots shorter than 10 cm: no primary infection by the rule")
    notes.append("the rule flags POSSIBLE primary infections; the incubation period and the regional bulletin "
                 "decide the timing of treatments")
    return {"infection_possible_days": flagged, "days": rows, "notes": notes}


def olive_fly(days: list[dict], start: str | None = None) -> dict:
    """Degree days for Bactrocera oleae from the rows {date, tmax, tmin} and the hot days."""
    series = thermal.gdd_series(days, OLIVE_FLY_BASE, OLIVE_FLY_UPPER, "sine", start=start)
    hot = [str(r.get("date"))[:10] for r in days if r.get("tmax") is not None and float(r["tmax"]) >= OLIVE_FLY_HOT_C
           and (not start or str(r.get("date"))[:10] >= start)]
    generations = series["total_gdd"] / OLIVE_FLY_GENERATION_DD
    return {"degree_days": series["total_gdd"], "generations_equivalent": round(generations, 2),
            "hot_days_tmax_35": hot, "days": series["days"],
            "notes": [f"degree days above {OLIVE_FLY_BASE} °C, horizontal cutoff {OLIVE_FLY_UPPER} °C, single sine; "
                      f"one egg-to-adult generation ~{OLIVE_FLY_GENERATION_DD:g} DD (IOBC-WPRS, Liguria: 8.99 °C, "
                      "379 ± 41 DD)",
                      "days with Tmax >= 35 °C slow the infestation (no pupal development at 35 °C in the laboratory)",
                      "treatment decisions follow the active infestation of sampled olives (eggs + young larvae) "
                      "against the threshold of the regional integrated-production rules, and the trap catches"]}


def spray_windows(hours: list[dict], wind_min: float, wind_max: float, temp_max: float, temp_min: float,
                  rh_min: float, rain_free_hours: int, gust_max: float | None = None) -> dict:
    """Hourly rows {time, temperature, rh, wind (m/s at 10 m), gust, rain, rain_probability}: suitable hours."""
    ok_flags = []
    for i, row in enumerate(hours):
        reasons = []
        wind = row.get("wind")
        if wind is None:
            reasons.append("no wind data")
        elif float(wind) < wind_min:
            reasons.append(f"wind {wind} m/s < {wind_min} (inversion / drift risk)")
        elif float(wind) > wind_max:
            reasons.append(f"wind {wind} m/s > {wind_max}")
        if gust_max is not None and row.get("gust") is not None and float(row["gust"]) > gust_max:
            reasons.append(f"gusts {row['gust']} m/s")
        t = row.get("temperature")
        if t is not None and float(t) > temp_max:
            reasons.append(f"{t} °C > {temp_max}")
        if t is not None and float(t) < temp_min:
            reasons.append(f"{t} °C < {temp_min}")
        if row.get("rh") is not None and float(row["rh"]) < rh_min:
            reasons.append(f"RH {row['rh']} % < {rh_min}")
        ahead = hours[i:i + 1 + rain_free_hours]
        if any(float(h.get("rain") or 0) > 0 for h in ahead):
            reasons.append(f"rain within {rain_free_hours} h")
        ok_flags.append((row.get("time"), reasons))
    windows, current = [], None
    for when, reasons in ok_flags:
        if not reasons:
            current = current or {"from": when, "hours": 0}
            current["to"] = when
            current["hours"] += 1
        elif current:
            windows.append(current)
            current = None
    if current:
        windows.append(current)
    blocked = [{"time": w, "why": r} for w, r in ok_flags if r][:48]
    return {"windows": windows, "suitable_hours": sum(1 for _, r in ok_flags if not r), "hours": len(ok_flags),
            "limits": {"wind_ms": [wind_min, wind_max], "temperature_c": [temp_min, temp_max], "rh_min": rh_min,
                       "rain_free_hours_after": rain_free_hours, "gust_max_ms": gust_max},
            "blocked_examples": blocked,
            "notes": ["wind is the forecast at 10 m (the boom / canopy wind is lower)",
                      "limits are CarlEgid's good-practice defaults (Settings: agriculture.spray_*); the product "
                      "label (rain-fastness, temperature, buffer zones) and the national rules win"]}
