"""
Soil analysis reports and the fertiliser plan.

  read_report()     the values of a laboratory report (CSV "parameter;value;unit" or the text of a PDF): pH, organic
                    matter / organic carbon, total N, C/N, Olsen P, exchangeable K, total and active limestone,
                    sand / silt / clay, CEC, electrical conductivity, Mg, Ca, Na; the units as written
  texture_class()   USDA texture class from sand / silt / clay (the USDA soil texture triangle)
  conversions       P <-> P2O5 (x 2.2914), K <-> K2O (x 1.2046), organic C -> organic matter (x 1.724, van
                    Bemmelen), mg/kg -> kg/ha for a depth and bulk density (kg/ha = mg/kg x BD x depth cm x 0.1)
  fertiliser_plan() the N / P2O5 / K2O balance of a tree crop (vine, olive, fruit trees) by the method and tables of
                    Regione Marche's Servizio Agrometeo (data/fertilisation_marche.json, after the regional
                    integrated-production rules): need = whole-plant uptake x expected yield; nitrogen balance
                    N = A + C + D - An - Nc - Nf; P and K enrichment / reduction by the distance from the "normal"
                    class (F = P x Da x Q), immobilisation C, fixation G, leaching H; annual caps
  manure()          tonnes of manure / compost for a nutrient amount from its analysis and N efficiency
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from engine.domains.everyday.agriculture import AgricultureError

P_TO_P2O5 = 2.2914       # (2 x 30.974 + 5 x 15.999) / (2 x 30.974)
K_TO_K2O = 1.2046        # (2 x 39.098 + 15.999) / (2 x 39.098)
C_TO_OM = 1.724          # van Bemmelen factor
DATA = Path(__file__).with_name("data") / "fertilisation_marche.json"
DECIMAL_MARK = "\x00"

PARAMETERS = (  # (key, regex on the lower-cased label)
    ("ph", r"\bph\b(?!.*kcl)"),
    ("organic_matter_pct", r"sostanza organica|organic matter|\bs\.?o\.?\b|\bsom\b"),
    ("organic_carbon_pct", r"carbonio organico|organic carbon|\bc\.? ?org"),
    ("total_n", r"azoto totale|total nitrogen|\bn totale|\bn tot|total n\b"),
    ("cn_ratio", r"\bc ?/ ?n\b"),
    ("olsen_p", r"fosforo|phosph|\bp2o5\b|\bolsen\b"),
    ("exchangeable_k", r"potassio|potassium|\bk2o\b|\bk scamb"),
    ("total_limestone_pct", r"calcare totale|total (lime|carbonate)|caco3 tot"),
    ("active_limestone_pct", r"calcare attivo|active lime"),
    ("sand_pct", r"sabbia|\bsand\b"),
    ("silt_pct", r"limo\b|\bsilt\b"),
    ("clay_pct", r"argilla|\bclay\b"),
    ("cec", r"\bc\.?s\.?c\b|\bcec\b|capacit. di scambio|exchange capacity"),
    ("ec", r"conducibilit|conductivity|\bec\b"),
    ("mg", r"magnesio|magnesium|\bmgo?\b(?!/)"),      # not the unit "mg/kg" (review 2026-10-29)
    ("ca", r"calcio scamb|exchangeable calcium|\bcao?\b"),
    ("na", r"sodio|sodium|\bna\b"),
)


def _value(text: str) -> float | None:
    match = re.search(r"-?\d+(?:[.,]\d+)?", text)
    return float(match.group(0).replace(",", ".")) if match else None


def _unit(text: str) -> str:
    match = re.search(r"(g/kg|mg/kg|ppm|‰|%|meq/100 ?g|cmol\(?\+?\)?/kg|ds/m|ms/cm|µs/cm|us/cm)", text.lower())
    return match.group(1) if match else ""


def read_report(path: Path | None = None, text: str | None = None) -> dict:
    """Parameters found in a soil report; every value with its label and unit as written."""
    if path is not None:
        if path.suffix.lower() == ".pdf":
            raise AgricultureError("PDF report: pass its text (read_file / summarize_document gives it)")
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    if not text:
        raise AgricultureError("empty soil report")
    found: dict[str, dict] = {}
    # a "," between digits is a decimal comma ("pH 7,8"), never a delimiter: it is neither counted nor split, and a
    # text without separators is read line by line (review 2026-10-29)
    protected = re.sub(r"(?<=\d),(?=\d)", DECIMAL_MARK, text)
    lines = protected.splitlines()
    delimiter = max((";", "\t", ","), key=lambda d: sum(line.count(d) for line in lines[:20]))
    rows = list(csv.reader(io.StringIO(protected), delimiter=delimiter)) if any(delimiter in line for line in lines) \
        else [[line] for line in lines]
    for cells in rows:
        cells = [c.replace(DECIMAL_MARK, ",").strip() for c in cells if c and c.strip()]
        if not cells:
            continue
        # "Fosforo assimilabile (P Olsen) 15 mg/kg": the label part stops before the first number, and only the label
        # is matched, so "Calcio 2500 mg/kg" is not read as Mg from its unit (review 2026-10-29)
        label_text = re.split(r"\s-?\d", cells[0], maxsplit=1)[0] if len(cells) == 1 else cells[0]
        label = label_text.lower()
        rest = " ".join(cells[1:]) if len(cells) > 1 else re.sub(r"^[^\d-]*", "", cells[0])
        for key, pattern in PARAMETERS:
            if key in found or not re.search(pattern, label):
                continue
            value = _value(rest)
            if value is None:
                continue
            unit = _unit(rest) or _unit(label_text)
            found[key] = {"value": value, "unit": unit, "label": label_text.strip()}
            break
    if not found:
        raise AgricultureError("no soil parameter recognised (pH, organic matter, N, P, K, texture...)")
    return found


def normalise(report: dict) -> tuple[dict, list[str]]:
    """Values in the units of the fertiliser method: %, ‰ total N, ppm P2O5 Olsen, ppm K2O."""
    out, notes = {}, []

    def value(key):
        return report[key]["value"] if key in report else None

    for key in ("ph", "cn_ratio", "total_limestone_pct", "active_limestone_pct", "sand_pct", "silt_pct", "clay_pct",
                "cec"):
        if value(key) is not None:
            out[key] = value(key)
    if value("organic_matter_pct") is not None:
        out["organic_matter_pct"] = value("organic_matter_pct")
    elif value("organic_carbon_pct") is not None:
        out["organic_matter_pct"] = round(value("organic_carbon_pct") * C_TO_OM, 3)
        notes.append("organic matter = organic carbon x 1.724 (van Bemmelen)")
    if value("total_n") is not None:
        unit = report["total_n"]["unit"]
        n = value("total_n")
        out["total_n_permille"] = n * 10 if unit == "%" else n          # g/kg and ‰ are the same
        if unit == "%":
            notes.append("total N converted from % to ‰ (x 10)")
    if value("olsen_p") is not None:
        label = (report["olsen_p"]["label"] + " " + report["olsen_p"]["unit"]).lower()
        p = value("olsen_p")
        if "p2o5" in label:
            out["olsen_p2o5_ppm"] = p
        else:
            out["olsen_p2o5_ppm"] = round(p * P_TO_P2O5, 2)
            notes.append(f"Olsen P read as elemental P ({p} mg/kg) and converted to P2O5 (x {P_TO_P2O5}); if the "
                         "report already gives P2O5, say so")
    if value("exchangeable_k") is not None:
        label = (report["exchangeable_k"]["label"] + " " + report["exchangeable_k"]["unit"]).lower()
        k = value("exchangeable_k")
        if "k2o" in label:
            out["k2o_ppm"] = k
        elif "meq" in label or "cmol" in label:
            out["k2o_ppm"] = round(k * 391.0 * K_TO_K2O, 1)
            notes.append("exchangeable K converted from meq/100 g (x 391 mg K/kg) to K2O")
        else:
            out["k2o_ppm"] = round(k * K_TO_K2O, 1)
            notes.append(f"exchangeable K read as elemental K and converted to K2O (x {K_TO_K2O})")
    if "cn_ratio" not in out and "organic_matter_pct" in out and out.get("total_n_permille"):
        out["cn_ratio"] = round(out["organic_matter_pct"] / C_TO_OM * 10 / out["total_n_permille"], 2)
        notes.append("C/N computed from organic matter and total N")
    return out, notes


def texture_class(sand: float, silt: float, clay: float) -> str:
    """USDA soil texture class (the texture triangle rules)."""
    total = sand + silt + clay
    if not 95 <= total <= 105:
        raise AgricultureError(f"sand + silt + clay = {total:g} %: they must add up to 100")
    sand, silt, clay = (v * 100 / total for v in (sand, silt, clay))
    if silt + 1.5 * clay < 15:
        return "sand"
    if silt + 2 * clay < 30:
        return "loamy_sand"
    if clay >= 40 and silt >= 40:
        return "silty_clay"
    if clay >= 40 and sand <= 45:
        return "clay"
    if clay >= 35 and sand > 45:
        return "sandy_clay"
    if clay >= 27 and sand <= 20:
        return "silty_clay_loam"
    if clay >= 27 and sand <= 45:
        return "clay_loam"
    if clay >= 20 and silt < 28 and sand > 45:
        return "sandy_clay_loam"
    if silt >= 80 and clay < 12:
        return "silt"
    if silt >= 50:
        return "silt_loam"
    if clay >= 7 and silt >= 28 and sand <= 52:
        return "loam"
    return "sandy_loam"


def tendency(sand: float | None, clay: float | None, texture: str | None = None) -> str:
    """sandy / loam / clay as the Marche tables need (sand > 60 %, clay > 35 %)."""
    if sand is not None and clay is not None:
        if sand > 60:
            return "sandy"
        if clay > 35:
            return "clay"
        return "loam"
    text = str(texture or "").lower()
    if text in ("sandy", "sand", "loamy_sand", "sabbioso"):
        return "sandy"
    if text in ("clay", "silty_clay", "sandy_clay", "argilloso"):
        return "clay"
    if text in ("loam", "franco", "medio impasto", "silt_loam", "sandy_loam", "clay_loam", "silty_clay_loam",
                "sandy_clay_loam", "silt"):
        return "loam"
    raise AgricultureError("give sand and clay (%) from the analysis, or the texture (sandy / loam / clay)")


def kg_per_ha(mg_per_kg: float, depth_cm: float, bulk_density: float) -> float:
    """mg/kg of soil -> kg/ha in a layer: mg/kg x BD (t/m3) x depth (cm) x 0.1."""
    return float(mg_per_kg) * float(bulk_density) * float(depth_cm) * 0.1


def load_tables() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _crop(tables: dict, name: str) -> tuple[str, dict]:
    key = str(name or "").strip().lower()
    key = tables["aliases"].get(key, key)
    if key not in tables["crops"]:
        raise AgricultureError(f"crop {name!r} not in the Marche tree-crop table ({', '.join(tables['crops'])}); "
                               "for other crops ask the user for the uptake coefficients (kg/q) of their region's "
                               "integrated-production rules")
    return key, tables["crops"][key]


def fertiliser_plan(crop: str, yield_t_ha: float, soil: dict, drainage: str = "normal", depth_cm: int = 40,
                    rain_oct_jan_mm: float | None = None, legume_green_manure: bool = False,
                    previous_manure_n_kg_ha: float = 0.0, uptake: list[float] | None = None) -> dict:
    """
    N, P2O5 and K2O for one year of a tree crop in production. soil: normalised values (normalise()): total N ‰,
    organic matter %, C/N, Olsen P2O5 ppm, K2O ppm, total limestone %, sand / clay %, or "texture".
    """
    tables = load_tables()
    nit = tables["nitrogen"]
    if uptake:
        if len(uptake) != 3:
            raise AgricultureError("uptake: [N, P2O5, K2O] in kg per quintale of product")
        label, coeff, source = crop, [float(v) for v in uptake], "coefficients given by the user"
    else:
        _, entry = _crop(tables, crop)
        label, coeff, source = entry["label"], entry["uptake"], tables["version"]
    yield_q = float(yield_t_ha) * 10
    tex = tendency(soil.get("sand_pct"), soil.get("clay_pct"), soil.get("texture"))
    steps, notes = [], [f"coefficients: {source}", f"texture class for the tables: {tex} ({tables['texture_rule']})"]
    need = [c * yield_q for c in coeff]
    steps.append(f"need = uptake {coeff} kg/q x {yield_q:g} q/ha = N {need[0]:.1f}, P2O5 {need[1]:.1f}, "
                 f"K2O {need[2]:.1f} kg/ha")
    # ---- nitrogen
    nitrogen = None
    if soil.get("total_n_permille") is not None and soil.get("organic_matter_pct") is not None:
        b1 = nit["ready_n_per_permille_total_n"][tex] * float(soil["total_n_permille"])
        cn = soil.get("cn_ratio")
        cn_class = "normal_cn" if cn is None or 9 <= float(cn) <= 12 else ("low_cn" if float(cn) < 9 else "high_cn")
        om = min(float(soil["organic_matter_pct"]), nit["om_cap_percent"])
        b2 = nit["mineralised_n_per_percent_om"][tex][cn_class] * om
        if rain_oct_jan_mm is None:
            leach_fraction = 1.0
            notes.append("autumn-winter rain (1 Oct - 31 Jan) not given: all ready N assumed leached (the Marche "
                         "note: rain is usually above 250 mm); give it to refine")
        else:
            low, high = nit["leaching_rain_mm"]
            rain = float(rain_oct_jan_mm)
            leach_fraction = 0.0 if rain < low else (1.0 if rain > high else (rain - low) / 100)
        c_loss = b1 * leach_fraction
        fc = nit["immobilisation_fc"][drainage][tex] if drainage in nit["immobilisation_fc"] else None
        if fc is None:
            raise AgricultureError("drainage: slow, normal or fast")
        d_loss = (b1 + b2) * fc
        an = nit["atmospheric_n_kg_ha"] + b1 + b2
        nc = nit["legume_green_manure_n_kg_ha"] if legume_green_manure else 0.0
        nf = nit["previous_manure_fraction"] * float(previous_manure_n_kg_ha or 0)
        dose_n = need[0] + c_loss + d_loss - an - nc - nf
        steps += [f"b1 ready N = {nit['ready_n_per_permille_total_n'][tex]} x {soil['total_n_permille']} ‰ = {b1:.1f}",
                  f"b2 mineralised N = {nit['mineralised_n_per_percent_om'][tex][cn_class]} x {om:g} % OM "
                  f"({cn_class.replace('_', ' ')}{', OM capped at 3 %' if float(soil['organic_matter_pct']) > 3 else ''}"
                  f") = {b2:.1f}",
                  f"C leaching = {leach_fraction:.2f} x b1 = {c_loss:.1f}",
                  f"D immobilisation = (b1 + b2) x {fc} ({drainage} drainage) = {d_loss:.1f}",
                  f"An = {nit['atmospheric_n_kg_ha']} (atmosphere) + b1 + b2 = {an:.1f}",
                  f"Nc = {nc:g} (legume green manure), Nf = 30 % x {previous_manure_n_kg_ha:g} = {nf:.1f}",
                  f"N dose = A + C + D - An - Nc - Nf = {dose_n:.1f} kg/ha"]
        nitrogen = max(dose_n, 0.0)
    else:
        notes.append("nitrogen balance needs total N (‰) and organic matter (%) from the analysis")
    # ---- phosphorus / potassium
    depth_key = "40" if int(depth_cm) >= 40 else "30"
    p_const = tables["depth_constant"][depth_key]
    da = tables["bulk_density_pk"][tex]

    def correction(value, normal):
        lo, hi = normal
        if value < lo:
            return "low", p_const * da * (lo - value)
        if value > hi:
            return "high", p_const * da * (value - hi)
        return "normal", 0.0

    phosphorus = potassium = None
    if soil.get("olsen_p2o5_ppm") is not None:
        cls, f = correction(float(soil["olsen_p2o5_ppm"]), tables["phosphorus"]["normal_ppm_p2o5_olsen"][tex])
        if cls == "low":
            c_imm = tables["phosphorus"]["immobilisation_a"][tex] + tables["phosphorus"]["limestone_factor"] * float(
                soil.get("total_limestone_pct") or 0)
            phosphorus = need[1] + f * (1 + c_imm)
            steps.append(f"P2O5: {soil['olsen_p2o5_ppm']} ppm below normal: need + F1 x (1 + C) = {need[1]:.1f} + "
                         f"{f:.1f} x (1 + {c_imm:.2f}) = {phosphorus:.1f}")
        elif cls == "high":
            phosphorus = max(need[1] - f, 0.0)
            steps.append(f"P2O5: above normal: need - F2 = {need[1]:.1f} - {f:.1f} = {phosphorus:.1f}")
        else:
            phosphorus = need[1]
            steps.append(f"P2O5: normal class: maintenance = need {need[1]:.1f}")
        if phosphorus > tables["phosphorus"]["annual_cap_kg_ha"]:
            phosphorus = float(tables["phosphorus"]["annual_cap_kg_ha"])
            notes.append("P2O5 capped at 250 kg/ha per year")
    if soil.get("k2o_ppm") is not None:
        cls, f = correction(float(soil["k2o_ppm"]), tables["potassium"]["normal_ppm_k2o"][tex])
        clay = float(soil.get("clay_pct") or 0)
        if cls == "low":
            g = 1 + tables["potassium"]["fixation_clay_factor"] * clay
            h = next(v for limit, v in tables["potassium"]["leaching_h_by_clay"] if clay <= limit)
            potassium = need[2] + f * g + h
            steps.append(f"K2O: {soil['k2o_ppm']} ppm below normal: need + F1 x G + H = {need[2]:.1f} + {f:.1f} x "
                         f"{g:.3f} + {h} = {potassium:.1f}")
            if soil.get("clay_pct") is None:
                notes.append("clay % not given: G and H computed with 0 % clay")
        elif cls == "high":
            potassium = max(need[2] - f, 0.0)
            steps.append(f"K2O: above normal: need - F2 = {need[2]:.1f} - {f:.1f} = {potassium:.1f}")
        else:
            potassium = need[2]
            steps.append(f"K2O: normal class: maintenance = need {need[2]:.1f}")
        if potassium > tables["potassium"]["annual_cap_kg_ha"]:
            potassium = float(tables["potassium"]["annual_cap_kg_ha"])
            notes.append("K2O capped at 300 kg/ha per year")
    notes.append(f"F = P x Da x Q with P = {p_const} ({depth_key} cm), Da = {da}")
    return {"crop": label, "yield_t_ha": float(yield_t_ha),
            "dose_kg_ha": {"N": None if nitrogen is None else round(nitrogen, 1),
                           "P2O5": None if phosphorus is None else round(phosphorus, 1),
                           "K2O": None if potassium is None else round(potassium, 1)},
            "steps": steps, "notes": notes,
            "warning": "a plan for the user's own decision; professional farms follow their region's rules "
                       "(nitrate-vulnerable zones have their own limits)"}


def manure(nutrient_kg_ha: float, content_kg_per_t: float, efficiency: float = 1.0, area_ha: float = 1.0,
           nutrient: str = "N") -> dict:
    """Tonnes of manure / compost that supply a nutrient amount (content from its analysis, efficiency as a fraction)."""
    if content_kg_per_t <= 0 or not 0 < efficiency <= 1:
        raise AgricultureError("content (kg per tonne, > 0) and efficiency (0-1] are needed")
    per_ha = float(nutrient_kg_ha) / (float(content_kg_per_t) * float(efficiency))
    return {"nutrient": nutrient, "target_kg_ha": float(nutrient_kg_ha), "content_kg_per_t": float(content_kg_per_t),
            "efficiency": float(efficiency), "tonnes_per_ha": round(per_ha, 2),
            "tonnes_total": round(per_ha * float(area_ha), 2), "area_ha": float(area_ha),
            "rule": "t/ha = target / (content x efficiency); mature manure efficiency at least 0.40 in the year "
                    "(Marche note); the analysis of the actual manure wins"}
