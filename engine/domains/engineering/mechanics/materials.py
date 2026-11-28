"""
Materials database of the Mechanics agent: common structural and machine steels, stainless steels, cast irons,
aluminium, copper and titanium alloys, engineering plastics. Each entry: EN designation and number, approximate
equivalents (old UNI, AISI / ASTM — "approximate": the chemistry and the guaranteed values differ between
standards), condition, minimum yield and tensile strength, E, density, thermal expansion and conductivity, and the
basis of the values: "EN min" (minimum values of the standard for the smallest thickness range) or "typical"
(handbook / manufacturer averages: the datasheet of the actual supplier prevails).

Operations: lookup by any designation, filter / rank by requirements and by the Ashby performance indices (light
and stiff tie / beam / panel, light and strong tie / beam), designation equivalences.
"""

from __future__ import annotations

import re
from typing import Any

from engine.domains.engineering.mechanics.units import q

# name: (category, EN number, equivalents, condition, Re/Rp0.2 MPa, Rm MPa (min or typical), E GPa, ρ kg/m³,
#        α 1e-6/K, k W/(m·K), basis, standard)
MATERIALS: dict[str, tuple] = {
    "S235JR": ("structural steel", "1.0038", ("Fe360B (UNI 7070)", "~ASTM A283 C"), "hot rolled, t ≤ 16 mm",
               235, 360, 210, 7850, 12, 50, "EN min", "EN 10025-2"),
    "S275JR": ("structural steel", "1.0044", ("Fe430B (UNI 7070)", "~ASTM A36"), "hot rolled, t ≤ 16 mm",
               275, 410, 210, 7850, 12, 50, "EN min", "EN 10025-2"),
    "S355JR": ("structural steel", "1.0045", ("Fe510B (UNI 7070)", "~ASTM A572 Gr. 50"), "hot rolled, t ≤ 16 mm",
               355, 470, 210, 7850, 12, 50, "EN min", "EN 10025-2"),
    "C45": ("carbon steel for quenching and tempering", "1.0503", ("C45 (UNI 7845)", "~AISI 1045"),
            "+N normalized, d ≤ 16 mm", 340, 620, 210, 7850, 11.5, 48, "EN min", "EN 10083-2"),
    "C45+QT": ("carbon steel for quenching and tempering", "1.0503", ("C45 bonificato", "~AISI 1045 Q&T"),
               "+QT, d ≤ 16 mm", 490, 700, 210, 7850, 11.5, 48, "EN min", "EN 10083-2"),
    "39NiCrMo3+QT": ("alloy steel for quenching and tempering", "1.6510", ("39NiCrMo3 (UNI 7845)", "~AISI 9840"),
                     "+QT, d ≤ 16 mm", 785, 980, 210, 7850, 11.5, 40, "EN min", "EN 10083-3"),
    "42CrMo4+QT": ("alloy steel for quenching and tempering", "1.7225", ("42CrMo4 (UNI 7845)", "~AISI 4140"),
                   "+QT, d ≤ 16 mm", 900, 1100, 210, 7850, 11.5, 42, "EN min", "EN 10083-3"),
    "34CrNiMo6+QT": ("alloy steel for quenching and tempering", "1.6582", ("34CrNiMo6", "~AISI 4340"),
                     "+QT, d ≤ 16 mm", 1000, 1200, 210, 7850, 11.5, 38, "EN min", "EN 10083-3"),
    "X5CrNi18-10": ("austenitic stainless steel", "1.4301", ("X5CrNi1810 (UNI 6900)", "AISI 304"),
                    "annealed bar", 190, 500, 200, 7900, 16, 15, "EN min", "EN 10088-3"),
    "X2CrNiMo17-12-2": ("austenitic stainless steel", "1.4404", ("X2CrNiMo1712", "AISI 316L"), "annealed bar",
                        200, 500, 200, 8000, 16, 15, "EN min", "EN 10088-3"),
    "X5CrNiMo17-12-2": ("austenitic stainless steel", "1.4401", ("X5CrNiMo1712", "AISI 316"), "annealed bar",
                        200, 500, 200, 8000, 16, 15, "EN min", "EN 10088-3"),
    "EN-GJL-250": ("grey cast iron", "5.1301", ("G25 (UNI 5007)", "~ASTM A48 class 35"), "as cast",
                   None, 250, 110, 7200, 10.5, 48, "EN min", "EN 1561"),
    "EN-GJS-400-15": ("ductile cast iron", "5.3106", ("GS 400-15 (UNI 4544)", "~ASTM A536 60-40-18"), "as cast",
                      250, 400, 169, 7100, 12.5, 36, "EN min", "EN 1563"),
    "EN-GJS-500-7": ("ductile cast iron", "5.3200", ("GS 500-7", "~ASTM A536 70-50-05"), "as cast",
                     320, 500, 169, 7100, 12.5, 35, "EN min", "EN 1563"),
    "EN AW-6082 T6": ("aluminium alloy", "AlSi1MgMn", ("~UNI 9006/4", "~AA 6351"), "extruded, 5 < t ≤ 25 mm",
                      260, 310, 70, 2700, 23.1, 170, "EN min", "EN 755-2"),
    "EN AW-6061 T6": ("aluminium alloy", "AlMg1SiCu", ("UNI 6170", "AA 6061-T6"), "extruded", 240, 260, 69, 2700,
                      23.6, 167, "EN min", "EN 755-2"),
    "EN AW-7075 T6": ("aluminium alloy", "AlZn5.5MgCu", ("Ergal (trade name)", "AA 7075-T6"), "extruded bar",
                      480, 540, 72, 2810, 23.4, 130, "typical", "EN 755-2"),
    "EN AW-5083 H111": ("aluminium alloy", "AlMg4.5Mn0.7", ("Peraluman 450 (trade name)", "AA 5083"),
                        "sheet", 125, 275, 71, 2660, 24.2, 117, "typical", "EN 485-2"),
    "CW614N": ("brass", "CuZn39Pb3", ("OT58 (UNI)", "~C38500"), "drawn bar R430", 250, 430, 97, 8470, 20.9, 113,
               "typical", "EN 12164"),
    "Cu-ETP": ("copper", "CW004A", ("Cu-ETP", "C11000"), "half hard R240", 180, 240, 117, 8930, 17, 390,
               "typical", "EN 13601"),
    "Ti-6Al-4V": ("titanium alloy", "3.7165", ("Grade 5",), "annealed", 880, 950, 114, 4430, 8.6, 6.7, "typical",
                  "ASTM B348 Gr. 5"),
    "PA6": ("engineering plastic", "", ("nylon 6",), "dry as moulded", None, 80, 3.0, 1140, 90, 0.25, "typical", ""),
    "POM-C": ("engineering plastic", "", ("acetal copolymer", "Delrin is a POM-H trade name"), "", None, 65, 2.8,
              1410, 110, 0.31, "typical", ""),
    "PEEK": ("engineering plastic", "", ("polyether ether ketone",), "unfilled", None, 100, 3.6, 1300, 47, 0.25,
             "typical", ""),
    "PTFE": ("engineering plastic", "", ("Teflon (trade name)",), "", None, 25, 0.5, 2200, 120, 0.25, "typical", ""),
    "HDPE": ("plastic", "", ("PE-HD",), "", None, 25, 1.0, 950, 150, 0.45, "typical", ""),
    "PC": ("engineering plastic", "", ("polycarbonate",), "", None, 65, 2.4, 1200, 65, 0.2, "typical", ""),
    "ABS": ("plastic", "", (), "moulded", None, 40, 2.3, 1050, 90, 0.17, "typical", ""),
    "PLA": ("plastic", "", (), "moulded (3D-printed parts are weaker and anisotropic)", None, 55, 3.5, 1240, 70,
            0.13, "typical", ""),
    "PETG": ("plastic", "", (), "moulded (3D-printed parts are weaker and anisotropic)", None, 50, 2.1, 1270, 68,
             0.2, "typical", ""),
}
FIELDS = ("category", "number", "equivalents", "condition", "yield_MPa", "uts_MPa", "E_GPa", "density_kg_m3",
          "alpha_1e6_K", "k_W_mK", "basis", "standard")
NOTE = ("minimum values of the standard ('EN min') or typical values ('typical'): the supplier's certificate "
        "(EN 10204 3.1) prevails; equivalences between standards are approximate")
INDICES = {"stiff_tie": ("E/ρ", lambda m: m["E_GPa"] / m["density_kg_m3"]),
           "stiff_beam": ("E^(1/2)/ρ", lambda m: m["E_GPa"] ** 0.5 / m["density_kg_m3"]),
           "stiff_panel": ("E^(1/3)/ρ", lambda m: m["E_GPa"] ** (1 / 3) / m["density_kg_m3"]),
           "strong_tie": ("σf/ρ", lambda m: (m["yield_MPa"] or m["uts_MPa"]) / m["density_kg_m3"]),
           "strong_beam": ("σf^(2/3)/ρ", lambda m: (m["yield_MPa"] or m["uts_MPa"]) ** (2 / 3) / m["density_kg_m3"])}


class MaterialError(ValueError):
    pass


def _record(name: str) -> dict:
    return {"name": name, **dict(zip(FIELDS, MATERIALS[name]))}


def _norm(text: str) -> str:
    return re.sub(r"[\s\-_.]+", "", text).lower()


def lookup(name: str) -> dict:
    """A material by EN name, EN number, old UNI name or AISI / AA designation (approximate equivalents flagged)."""
    key = _norm(name)
    hits = []
    for material, row in MATERIALS.items():
        record = _record(material)
        names = [material, row[1], *row[2]]
        for alias in names:
            alias_key = _norm(alias.replace("~", "").split("(")[0])
            if alias_key and (alias_key == key or (len(key) > 3 and key in alias_key)):
                hits.append(record)
                break
    if not hits:
        raise MaterialError(f"{name!r} is not in the built-in table ({len(MATERIALS)} materials): give its "
                            "properties from the datasheet")
    return {"materials": hits, "note": NOTE}


def select(category: str = "", min_yield: Any = None, min_uts: Any = None, min_E: Any = None,
           max_density: Any = None, max_alpha: float | None = None, index: str = "", top: int = 10) -> dict:
    """Materials meeting the requirements, ranked by an Ashby index (stiff_tie, stiff_beam, ..., strong_beam)."""
    rows = []
    fy = q(min_yield, "stress", "min_yield") / 1e6 if min_yield is not None else None
    fu = q(min_uts, "stress", "min_uts") / 1e6 if min_uts is not None else None
    e = q(min_E, "stress", "min_E") / 1e9 if min_E is not None else None
    rho = q(max_density, "density", "max_density") if max_density is not None else None
    for name in MATERIALS:
        m = _record(name)
        if category and category.lower() not in m["category"]:
            continue
        if fy is not None and (m["yield_MPa"] or 0) < fy:
            continue
        if fu is not None and m["uts_MPa"] < fu:
            continue
        if e is not None and m["E_GPa"] < e:
            continue
        if rho is not None and m["density_kg_m3"] > rho:
            continue
        if max_alpha is not None and m["alpha_1e6_K"] > float(max_alpha):
            continue
        rows.append(m)
    if index:
        if index not in INDICES:
            raise MaterialError(f"index: {', '.join(INDICES)}")
        formula, function = INDICES[index]
        for m in rows:
            m["index"] = function(m)
        rows.sort(key=lambda m: m["index"], reverse=True)
        best = rows[0]["index"] if rows else 1
        for m in rows:
            m["index_relative"] = m["index"] / best
    return {"count": len(rows), "materials": rows[: int(top)], "index": INDICES[index][0] if index else None,
            "note": NOTE + "; a shortlist to verify (cost, availability, machinability, corrosion, weldability)"}
