"""
Plant protection treatments: dose maths, pre-harvest intervals, the organic-farming list and the quarantine pests.

GOLDEN RULE: a dose is never taken from memory. The label dose comes from the user (the label / the product sheet)
or from the official database the user names; this module only does the arithmetic and names it:
  per hectare      product = label dose (kg or L per ha) x treated area (ha)
  per hectolitre   concentration dose (g or mL per hL of water) x water volume (hL); with the label's reference
                   water volume per hectare, the dose per hectare = concentration x reference hL/ha (the label's
                   rule for concentrated / diluted spraying wins)
  per tank         product per tank = dose per ha x tank volume / water volume per ha; number of tanks for the area
  copper           kg of metallic copper = product x copper content (%); the organic limit (28 kg/ha over 7 years)
  pre-harvest      earliest harvest date = treatment date + pre-harvest interval (days, from the label)
Lists (versioned JSON in engine/domains/everyday/agriculture/data, replaceable by the user's newer files: Settings
agriculture.organic_list_file / quarantine_list_file):
  organic_eu.json        Regulation (EU) 2021/1165 Annex I (substances allowed in organic production)
  priority_pests.json    Delegated Regulation (EU) 2019/1702 (EU priority quarantine pests)
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from engine.domains.everyday.agriculture import AgricultureError

DATA = Path(__file__).with_name("data")
LABEL_WARNING = ("Doses come from the label data given: always follow the product label (crop, dose, number of "
                 "treatments, pre-harvest interval, re-entry interval, buffer zones) and wear the protective "
                 "equipment it prescribes (gloves, mask / respirator, goggles, coverall).")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def load_list(kind: str, override: str = "") -> dict:
    """The bundled list ("organic" / "quarantine") or the user's newer file of the same shape."""
    name = {"organic": "organic_eu.json", "quarantine": "priority_pests.json"}[kind]
    path = Path(os.path.expanduser(override)) if str(override or "").strip() else DATA / name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AgricultureError(f"list {path} not readable: {exc}") from exc
    data["file"] = str(path)
    return data


def organic_check(substances: list[str], override: str = "") -> dict:
    """For each active substance: in the organic list (with its conditions) or not, and the list version."""
    data = load_list("organic", override)
    results = []
    for raw in substances:
        query = _fold(raw)
        if not query:
            continue
        found = None
        for entry in data.get("substances") or []:
            names = [entry.get("name", "")] + list(entry.get("aliases") or [])
            if any(query == _fold(n) or (len(query) > 3 and re.search(rf"\b{re.escape(query)}\b", _fold(n)))
                   or (len(_fold(n)) > 3 and re.search(rf"\b{re.escape(_fold(n))}\b", query)) for n in names):
                found = entry
                break
        if found:
            results.append({"substance": raw, "allowed_in_organic": True, "entry": found["name"],
                            "section": found.get("section"), "conditions": found.get("conditions") or "none listed",
                            **({"limit": found["limit"]} if found.get("limit") else {})})
        else:
            results.append({"substance": raw, "allowed_in_organic": False,
                            "note": "not in this version of the list (a synthetic substance, a misspelling, or a "
                                    "newer entry): check the current annex"})
    return {"list_version": data.get("version"), "source": data.get("url"), "results": results,
            "warning": data.get("warning")}


def quarantine_matches(names: list[str], override: str = "") -> list[dict]:
    """The priority pests whose scientific or common name appears in the given names (identification candidates)."""
    data = load_list("quarantine", override)
    hits = []
    for raw in names:
        text = _fold(raw)
        for pest in data.get("pests") or []:
            labels = [pest["name"]] + list(pest.get("common") or [])
            for label in labels:
                folded = _fold(label)
                if folded and re.search(rf"\b{re.escape(folded)}\b", text):
                    hits.append({"name": raw, "quarantine_pest": pest["name"], "matched": label,
                                 "warning": data.get("warning"), "list_version": data.get("version")})
                    break
            else:
                continue
            break
    return hits


def _unit_factor(unit: str) -> tuple[str, float]:
    """(base unit, factor to kg or L) of a product amount unit."""
    unit = unit.strip().lower()
    table = {"kg": ("kg", 1.0), "g": ("kg", 0.001), "l": ("L", 1.0), "ml": ("L", 0.001), "cc": ("L", 0.001),
             "hl": ("L", 100.0)}
    if unit not in table:
        raise AgricultureError(f"unit {unit!r}: kg, g, L or mL")
    return table[unit]


def dose(area_ha: float, dose_per_ha: float | None = None, dose_unit: str = "L",
         concentration_per_hl: float | None = None, concentration_unit: str = "mL",
         water_l_per_ha: float | None = None, reference_water_l_per_ha: float | None = None,
         tank_l: float | None = None, copper_percent: float | None = None, product: str = "") -> dict:
    """The product for a treatment from the LABEL data given (per ha, or per hL with the water volume)."""
    if area_ha is None or float(area_ha) <= 0:
        raise AgricultureError("treated area (ha) must be positive; 1 ha = 10 000 m2")
    area = float(area_ha)
    steps, notes = [], [LABEL_WARNING]
    if dose_per_ha is not None:
        base, factor = _unit_factor(dose_unit)
        per_ha = float(dose_per_ha) * factor
        steps.append(f"label dose {dose_per_ha} {dose_unit}/ha = {per_ha:g} {base}/ha")
    elif concentration_per_hl is not None:
        base, factor = _unit_factor(concentration_unit)
        volume = reference_water_l_per_ha or water_l_per_ha
        if not volume:
            raise AgricultureError("a dose per hL needs the water volume per hectare (the label's reference volume "
                                   "or the sprayer's volume)")
        per_ha = float(concentration_per_hl) * factor * float(volume) / 100
        steps.append(f"{concentration_per_hl} {concentration_unit}/hL x {float(volume) / 100:g} hL/ha "
                     f"({'reference volume of the label' if reference_water_l_per_ha else 'water volume used'}) = "
                     f"{per_ha:g} {base}/ha")
        if reference_water_l_per_ha and water_l_per_ha and float(water_l_per_ha) != float(reference_water_l_per_ha):
            notes.append("the water volume differs from the label's reference volume: the amount per hectare is kept "
                         "(the concentration in the tank changes); check that the label allows it")
    else:
        raise AgricultureError("give the label dose per hectare (dose_per_ha) or per hectolitre (concentration_per_hl)")
    total = per_ha * area
    result = {"product": product, "dose_per_ha": round(per_ha, 4), "unit": base, "area_ha": area,
              "total_product": round(total, 4), "steps": steps + [f"{per_ha:g} {base}/ha x {area:g} ha = {total:g} "
                                                                  f"{base}"]}
    if water_l_per_ha:
        water_total = float(water_l_per_ha) * area
        result["water_total_l"] = round(water_total, 1)
        result["concentration_in_tank_per_hl"] = round(per_ha / float(water_l_per_ha) * 100, 4)
        if tank_l:
            tanks = water_total / float(tank_l)
            per_tank = per_ha * float(tank_l) / float(water_l_per_ha)
            result.update({"product_per_full_tank": round(per_tank, 4), "tanks": round(tanks, 2),
                           "full_tanks": int(tanks), "last_tank_water_l": round(water_total - int(tanks) * float(tank_l), 1),
                           "last_tank_product": round(per_ha * (water_total - int(tanks) * float(tank_l))
                                                      / float(water_l_per_ha), 4)})
            result["steps"].append(f"per tank: {per_ha:g} {base}/ha x {float(tank_l):g} L / {float(water_l_per_ha):g} "
                                   f"L/ha = {per_tank:g} {base}")
    elif tank_l:
        notes.append("tank maths needs the water volume per hectare of the sprayer (calibrated)")
    if copper_percent is not None:
        if base != "kg":
            notes.append("copper content applies to a product in kg (a liquid needs its density: say so)")
        else:
            copper = total * float(copper_percent) / 100
            result["metallic_copper_kg"] = round(copper, 4)
            result["metallic_copper_kg_per_ha"] = round(per_ha * float(copper_percent) / 100, 4)
            notes.append("organic limit: 28 kg of copper per hectare over 7 years (EU 2021/1165 Annex I): keep the "
                         "running total in the field register")
    result["notes"] = notes
    return result


def pre_harvest(treatment_date: str, phi_days: int, reentry_hours: int | None = None) -> dict:
    when = date.fromisoformat(str(treatment_date)[:10])
    if int(phi_days) < 0:
        raise AgricultureError("pre-harvest interval: days >= 0 (from the label)")
    result = {"treatment_date": when.isoformat(), "phi_days": int(phi_days),
              "earliest_harvest": (when + timedelta(days=int(phi_days))).isoformat(),
              "rule": "earliest harvest = treatment date + pre-harvest interval of the label (days)"}
    if reentry_hours:
        result["reentry_after_hours"] = int(reentry_hours)
    return result


def copper_budget(entries: list[dict], area_ha: float, today: str | None = None, limit_kg_ha: float = 28.0,
                  years: int = 7) -> dict:
    """Metallic copper used per hectare in the last `years` years from register rows {date, copper_kg}."""
    end = date.fromisoformat(today[:10]) if today else date.today()
    start = date(end.year - years + 1, 1, 1)
    used = sum(float(e.get("copper_kg") or 0) for e in entries
               if e.get("date") and start <= date.fromisoformat(str(e["date"])[:10]) <= end)
    per_ha = used / float(area_ha) if area_ha else 0.0
    return {"period": [start.isoformat(), end.isoformat()], "copper_kg": round(used, 3),
            "copper_kg_per_ha": round(per_ha, 3), "limit_kg_per_ha": limit_kg_ha,
            "remaining_kg_per_ha": round(limit_kg_ha - per_ha, 3),
            "source": "EU 2021/1165 Annex I: 28 kg Cu/ha over 7 years"}
