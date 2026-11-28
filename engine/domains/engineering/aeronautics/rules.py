"""
Drone and pilot rules: what the EU regulations and the Italian authority say, with their sources. A study aid, never
legal advice: the texts change, and the official sources (EASA, ENAC, the Official Journal) rule. Every answer
carries the sources and the date this table was written.

  drone_category   from the take-off mass, the class mark (C0..C6, none) and the camera: EU open subcategories
                   (A1 / A2 / A3) or the specific category, the pilot competence, operator registration, remote ID,
                   the general open-category conditions, the Italian notes (D-Flight, insurance, zones)
  topics           short notes with sources: the open category, the specific category (STS, PDRA, SORA), manned
                   licences (EASA Part-FCL: LAPL, PPL), Italian ultralights (VDS), VFR minima (SERA)
"""

from __future__ import annotations

from typing import Any

from engine.domains.engineering.aeronautics import AeroError
from engine.domains.engineering.mechanics.units import q

WRITTEN = "2026-10"
SOURCES = {
    "EU 2019/947 (operations)": "https://eur-lex.europa.eu/eli/reg_impl/2019/947/oj",
    "EU 2019/945 (drone classes)": "https://eur-lex.europa.eu/eli/reg_del/2019/945/oj",
    "EASA open category": "https://www.easa.europa.eu/en/domains/drones-air-mobility/operating-drone/"
                          "open-category-civil-drones",
    "EASA specific category": "https://www.easa.europa.eu/en/domains/drones-air-mobility/operating-drone/"
                              "specific-category-civil-drones",
    "ENAC drones (UAS-IT regulation)": "https://www.enac.gov.it/sicurezza-aerea/droni",
    "D-Flight (Italian registration and zones)": "https://www.d-flight.it",
    "EU 1178/2011 (Part-FCL licences)": "https://eur-lex.europa.eu/eli/reg/2011/1178/oj",
    "EU 923/2012 (SERA rules of the air)": "https://eur-lex.europa.eu/eli/reg_impl/2012/923/oj",
    "Italian ultralights (VDS): Law 106/1985 and DPR 133/2010": "https://www.normattiva.it",
}
DRONE_SOURCES = ("EU 2019/947 (operations)", "EU 2019/945 (drone classes)", "EASA open category",
                 "EASA specific category", "ENAC drones (UAS-IT regulation)", "D-Flight (Italian registration and zones)")
LIMITS_G = {"C0": 250, "C1": 900, "C2": 4000, "C3": 25000, "C4": 25000, "C5": 25000, "C6": 25000}
OPEN_CONDITIONS = [
    "maximum height 120 m from the closest point of the earth's surface (obstacle rules aside)",
    "visual line of sight (VLOS), or with an observer next to the pilot in follow-me / FPV cases as allowed",
    "never over assemblies of people; no dangerous goods; no dropping of material",
    "remote pilot at least 16 years old (member states may lower it; C0 and toys have exceptions)",
    "respect the geographical zones (airports, protected areas) published by the authority",
]


def drone_category(mass: Any, class_mark: str = "", camera: bool = True, toy: bool = False,
                   privately_built: bool = False, country: str = "IT") -> dict:
    grams = q(mass, "mass", "mass") * 1000
    mark = str(class_mark or "").upper().strip()
    if mark and mark not in LIMITS_G:
        raise AeroError("class_mark: C0, C1, C2, C3, C4, C5, C6 or empty (no class mark)")
    if mark and grams >= LIMITS_G[mark]:
        return {"warning": f"a {mark} drone must be below {LIMITS_G[mark]} g: the class mark and the mass disagree"}
    result: dict[str, Any] = {"mass_g": grams, "class_mark": mark or "none"}
    if mark in ("C5", "C6"):
        result.update({"category": "specific", "subcategories": [],
                       "how": "standard scenario declared to the authority: STS-01 (C5, VLOS over a controlled "
                              "ground area, populated environment) or STS-02 (C6, BVLOS with airspace observers, "
                              "sparsely populated)",
                       "pilot_competence": "STS theoretical knowledge certificate + practical skills "
                                           "training (self-declared)"})
    elif grams >= 25000:
        result.update({"category": "specific", "subcategories": [],
                       "how": "operational authorisation from the authority (SORA risk assessment or a PDRA), or a "
                              "standard scenario when the drone class allows it",
                       "pilot_competence": "as set by the authorisation"})
    else:
        subcategories: list[str] = []
        if mark == "C0" or (not mark and grams < 250):
            subcategories = ["A1", "A3"]
            competence = "read the user manual (C0 / below 250 g); A1/A3 online training is recommended"
        elif mark == "C1":
            subcategories = ["A1", "A3"]
            competence = "A1/A3 online training and test (proof of completion)"
        elif mark == "C2":
            subcategories = ["A2", "A3"]
            competence = ("A2: certificate of competency (A1/A3 training + self-practical training + an extra "
                          "theory exam at the authority); A3: A1/A3 online training")
        elif mark in ("C3", "C4") or not mark:
            subcategories = ["A3"]
            competence = "A1/A3 online training and test"
        else:
            competence = ""
        notes = {"A1": "may fly over uninvolved people only with C0 (not intentionally with C1), never over "
                       "assemblies of people",
                 "A2": "keep 30 m horizontally from uninvolved people (5 m in low-speed mode)",
                 "A3": "far from people: no uninvolved people in the area, at least 150 m from residential, "
                       "commercial, industrial or recreational areas"}
        result.update({"category": "open", "subcategories": subcategories,
                       "subcategory_notes": {s: notes[s] for s in subcategories},
                       "pilot_competence": competence, "general_conditions": OPEN_CONDITIONS})
        if not mark:
            result["no_class_mark"] = ("privately built, or placed on the market before 1 January 2024: below "
                                       "250 g in A1, otherwise A3 (below 25 kg)")
    needs_registration = grams >= 250 or (camera and not toy) or mark in ("C1", "C2", "C3", "C4", "C5", "C6")
    result["operator_registration"] = (
        "REQUIRED (operator registration number shown on the drone)" if needs_registration else
        "not required (below 250 g, no camera or a toy)")
    if mark in ("C1", "C2", "C3", "C5", "C6"):
        result["remote_id"] = "direct remote identification required (built into the class-marked drone)"
    if country.upper() == "IT":
        result["italy"] = [
            "operator registration on the D-Flight portal (ENAC / ENAV), with the QR code on the drone",
            "geographical zones and restrictions on the D-Flight map before every flight",
            "third-party liability insurance: required for most operations; check ENAC's UAS-IT regulation for "
            "your case",
        ]
    result.update({"sources": {k: v for k, v in SOURCES.items() if k in DRONE_SOURCES}, "written": WRITTEN,
                   "disclaimer": "study aid, not legal advice: check the current texts and the authority (EASA, "
                                 "ENAC) before flying"})
    return result


TOPICS = {
    "open_category": ("EU open category: low risk, no authorisation; subcategories A1 / A2 / A3 by drone class and "
                      "distance from people; 120 m, VLOS, under 25 kg.",
                      ["EU 2019/947 (operations)", "EASA open category"]),
    "specific_category": ("EU specific category: an operational authorisation after a risk assessment (SORA), a "
                          "predefined risk assessment (PDRA) or a declaration under a standard scenario (STS-01, "
                          "STS-02); a light UAS operator certificate (LUC) allows self-authorisation.",
                          ["EU 2019/947 (operations)", "EASA specific category"]),
    "drone_classes": ("Class marks C0-C6 of Regulation 2019/945: mass, speed, remote ID, geo-awareness and "
                      "low-speed mode requirements set by class.", ["EU 2019/945 (drone classes)"]),
    "pilot_licences": ("EASA Part-FCL: LAPL (light aircraft pilot licence, up to 2 t MTOM and 3 passengers) and "
                       "PPL (private pilot licence); class / type ratings, medical certificate (LAPL / class 2).",
                       ["EU 1178/2011 (Part-FCL licences)"]),
    "ultralights_italy": ("Italian ultralights (VDS, volo da diporto o sportivo): national rules outside EASA "
                          "(attestato VDS issued through the Aero Club d'Italia), Law 106/1985 and DPR 133/2010.",
                          ["Italian ultralights (VDS): Law 106/1985 and DPR 133/2010"]),
    "vfr_minima": ("Standardised European Rules of the Air (SERA): VMC visibility and distance from cloud by "
                   "airspace class and height, rules of the air, flight plans.",
                   ["EU 923/2012 (SERA rules of the air)"]),
    "italy_drones": ("Italy: ENAC applies the EU rules with its UAS-IT regulation; operator registration and the "
                     "zones map on D-Flight.", ["ENAC drones (UAS-IT regulation)", "D-Flight (Italian registration "
                                                                                    "and zones)"]),
}


def topic(name: str = "") -> dict:
    if not name:
        return {"topics": sorted(TOPICS), "written": WRITTEN}
    if name not in TOPICS:
        raise AeroError(f"topic: one of {', '.join(sorted(TOPICS))}")
    text, refs = TOPICS[name]
    return {"topic": name, "summary": text, "sources": {r: SOURCES[r] for r in refs}, "written": WRITTEN,
            "disclaimer": "summary for study: the official texts rule and change over time"}
