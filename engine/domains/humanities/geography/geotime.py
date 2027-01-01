"""
The geologic time scale: eons, eras, periods and the Cenozoic / Mesozoic epochs with their base ages in millions
of years (Ma), from the International Chronostratigraphic Chart of the International Commission on Stratigraphy,
version 2022/02 (Cohen et al. 2013, updated; https://stratigraphy.org/chart). Precambrian boundaries other than
the Ediacaran's are chronometric (GSSA). The chart is revised from time to time: the source line says which
version these numbers come from, and the newest chart is on stratigraphy.org.
"""

from __future__ import annotations

from engine.domains.humanities.geography import GeographyError

SOURCE = "ICS International Chronostratigraphic Chart v2022/02 (stratigraphy.org)"

# (rank, name, base age Ma, top age Ma, parent)
UNITS: tuple[tuple[str, str, float, float, str], ...] = (
    ("eon", "Phanerozoic", 538.8, 0.0, ""),
    ("eon", "Proterozoic", 2500.0, 538.8, ""),
    ("eon", "Archean", 4000.0, 2500.0, ""),
    ("eon", "Hadean", 4567.0, 4000.0, ""),
    ("era", "Cenozoic", 66.0, 0.0, "Phanerozoic"),
    ("era", "Mesozoic", 251.902, 66.0, "Phanerozoic"),
    ("era", "Paleozoic", 538.8, 251.902, "Phanerozoic"),
    ("era", "Neoproterozoic", 1000.0, 538.8, "Proterozoic"),
    ("era", "Mesoproterozoic", 1600.0, 1000.0, "Proterozoic"),
    ("era", "Paleoproterozoic", 2500.0, 1600.0, "Proterozoic"),
    ("era", "Neoarchean", 2800.0, 2500.0, "Archean"),
    ("era", "Mesoarchean", 3200.0, 2800.0, "Archean"),
    ("era", "Paleoarchean", 3600.0, 3200.0, "Archean"),
    ("era", "Eoarchean", 4000.0, 3600.0, "Archean"),
    ("period", "Quaternary", 2.58, 0.0, "Cenozoic"),
    ("period", "Neogene", 23.03, 2.58, "Cenozoic"),
    ("period", "Paleogene", 66.0, 23.03, "Cenozoic"),
    ("period", "Cretaceous", 145.0, 66.0, "Mesozoic"),
    ("period", "Jurassic", 201.3, 145.0, "Mesozoic"),
    ("period", "Triassic", 251.902, 201.3, "Mesozoic"),
    ("period", "Permian", 298.9, 251.902, "Paleozoic"),
    ("period", "Carboniferous", 358.9, 298.9, "Paleozoic"),
    ("period", "Devonian", 419.2, 358.9, "Paleozoic"),
    ("period", "Silurian", 443.8, 419.2, "Paleozoic"),
    ("period", "Ordovician", 485.4, 443.8, "Paleozoic"),
    ("period", "Cambrian", 538.8, 485.4, "Paleozoic"),
    ("period", "Ediacaran", 635.0, 538.8, "Neoproterozoic"),
    ("period", "Cryogenian", 720.0, 635.0, "Neoproterozoic"),
    ("period", "Tonian", 1000.0, 720.0, "Neoproterozoic"),
    ("period", "Stenian", 1200.0, 1000.0, "Mesoproterozoic"),
    ("period", "Ectasian", 1400.0, 1200.0, "Mesoproterozoic"),
    ("period", "Calymmian", 1600.0, 1400.0, "Mesoproterozoic"),
    ("period", "Statherian", 1800.0, 1600.0, "Paleoproterozoic"),
    ("period", "Orosirian", 2050.0, 1800.0, "Paleoproterozoic"),
    ("period", "Rhyacian", 2300.0, 2050.0, "Paleoproterozoic"),
    ("period", "Siderian", 2500.0, 2300.0, "Paleoproterozoic"),
    ("epoch", "Holocene", 0.0117, 0.0, "Quaternary"),
    ("epoch", "Pleistocene", 2.58, 0.0117, "Quaternary"),
    ("epoch", "Pliocene", 5.333, 2.58, "Neogene"),
    ("epoch", "Miocene", 23.03, 5.333, "Neogene"),
    ("epoch", "Oligocene", 33.9, 23.03, "Paleogene"),
    ("epoch", "Eocene", 56.0, 33.9, "Paleogene"),
    ("epoch", "Paleocene", 66.0, 56.0, "Paleogene"),
    ("epoch", "Late Cretaceous", 100.5, 66.0, "Cretaceous"),
    ("epoch", "Early Cretaceous", 145.0, 100.5, "Cretaceous"),
    ("epoch", "Late Jurassic", 161.5, 145.0, "Jurassic"),
    ("epoch", "Middle Jurassic", 174.7, 161.5, "Jurassic"),
    ("epoch", "Early Jurassic", 201.3, 174.7, "Jurassic"),
    ("epoch", "Late Triassic", 237.0, 201.3, "Triassic"),
    ("epoch", "Middle Triassic", 247.2, 237.0, "Triassic"),
    ("epoch", "Early Triassic", 251.902, 247.2, "Triassic"),
)
APPROXIMATE = {"Hadean", "Archean", "Eoarchean", "Cretaceous", "Early Cretaceous", "Late Triassic", "Ediacaran",
               "Cryogenian"}
ITALIAN = {"Phanerozoic": "Fanerozoico", "Proterozoic": "Proterozoico", "Archean": "Archeano", "Hadean": "Adeano",
           "Cenozoic": "Cenozoico", "Mesozoic": "Mesozoico", "Paleozoic": "Paleozoico", "Quaternary": "Quaternario",
           "Neogene": "Neogene", "Paleogene": "Paleogene", "Cretaceous": "Cretaceo", "Jurassic": "Giurassico",
           "Triassic": "Triassico", "Permian": "Permiano", "Carboniferous": "Carbonifero", "Devonian": "Devoniano",
           "Silurian": "Siluriano", "Ordovician": "Ordoviciano", "Cambrian": "Cambriano", "Holocene": "Olocene",
           "Pleistocene": "Pleistocene", "Pliocene": "Pliocene", "Miocene": "Miocene", "Oligocene": "Oligocene",
           "Eocene": "Eocene", "Paleocene": "Paleocene"}


def _row(unit) -> dict:
    rank, name, base, top, parent = unit
    return {"rank": rank, "name": name, "base_ma": base, "top_ma": top, "parent": parent,
            "approximate_boundary": name in APPROXIMATE}


def at_age(age_ma: float) -> dict:
    """The eon, era, period and epoch (when listed) of an age in Ma (a boundary age starts the younger unit)."""
    age = float(age_ma)
    if not 0 <= age <= 4567:
        raise GeographyError("age in millions of years before present, 0 .. 4567")
    found = {}
    for unit in UNITS:
        rank, name, base, top, _ = unit
        if top < age <= base or (age == 0 and top == 0):
            found.setdefault(rank, _row(unit))
    return {"age_ma": age, **found, "source": SOURCE}


def unit(name: str) -> dict:
    """The bounds of a named unit (English or Italian name, case-insensitive)."""
    wanted = str(name or "").strip().lower()
    reverse = {it.lower(): en for en, it in ITALIAN.items()}
    wanted = reverse.get(wanted, wanted).lower()
    for item in UNITS:
        if item[1].lower() == wanted:
            row = _row(item)
            row["duration_myr"] = round(item[2] - item[3], 4)
            row["children"] = [u[1] for u in UNITS if u[4] == item[1]]
            return {**row, "source": SOURCE}
    raise GeographyError(f"unknown unit {name!r}: eons, eras, periods and the Cenozoic / Mesozoic epochs are listed")
