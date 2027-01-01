"""
Reference tables of the materials of digital fabrication: filaments (FDM), photopolymer resins (MSLA / SLA) and
the stock materials of CNC milling / routing.

The values are the usual STARTING ranges of the manufacturers' data sheets and of the common machining charts: a
range, never a single "true" value. The tools always say so and propose the calibration print / test cut that fixes
the value for the user's machine and spool. Densities are used for the mass and cost of a print; the cutting data
(cutting speed Vc, chip load per tooth as a fraction of the tool diameter, specific cutting energy) by feeds.py.

lookup() accepts the common names and spellings ("PET-G", "nylon", "PLA+", "alluminio", "legno duro"...).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from engine.domains.engineering.fabrication import FabricationError


@dataclass(frozen=True)
class Filament:
    name: str
    nozzle_c: tuple[int, int]
    bed_c: tuple[int, int]
    fan_pct: tuple[int, int]
    enclosure: bool
    dry_c: int                       # drying temperature (filament dryer / oven)
    dry_hours: tuple[int, int]
    density: float                   # g/cm3
    hardened_nozzle: bool = False
    uses: str = ""
    safety: str = ""


@dataclass(frozen=True)
class Resin:
    name: str
    density: float                   # g/ml
    wash: str
    cure_min: tuple[int, int]        # UV post-cure, minutes
    uses: str = ""
    safety: str = ("toxic and sensitising uncured: nitrile gloves, eye protection, ventilated room; never pour liquid "
                   "resin or washing liquid down the drain: cure the waste in the sun / UV first, then dispose of it "
                   "as the local rules say")


@dataclass(frozen=True)
class StockMaterial:
    name: str
    vc_m_min: tuple[float, float]    # cutting speed with a carbide end mill (HSS: about 40% of it)
    chip_ratio: tuple[float, float]  # chip load per tooth = ratio x tool diameter (mm/tooth)
    kc_n_mm2: float                  # specific cutting energy (spindle power)
    stepdown_ratio: float            # depth of a full-width (slot) pass, x tool diameter, rigid machine
    stepover_ratio: float            # radial engagement of a finishing / pocketing pass, x tool diameter
    plunge_ratio: float              # plunge feed = feed x ratio
    coolant: str = ""
    notes: str = ""
    metal: bool = False


FILAMENTS: dict[str, Filament] = {f.name: f for f in (
    Filament("PLA", (190, 220), (50, 65), (80, 100), False, 50, (4, 6), 1.24,
             uses="prototypes, models, low-stress parts indoors (softens at about 55 C)"),
    Filament("PETG", (220, 250), (70, 85), (30, 60), False, 65, (4, 6), 1.27,
             uses="functional parts, moderate heat and outdoor use; strings easily (retraction / drying)"),
    Filament("ABS", (230, 260), (95, 110), (0, 20), True, 80, (4, 6), 1.04,
             uses="heat-resistant parts (about 95 C), acetone smoothing", safety="styrene fumes: enclosure with a "
             "filter and a ventilated room"),
    Filament("ASA", (235, 260), (90, 110), (0, 30), True, 80, (4, 6), 1.07,
             uses="outdoor parts (UV resistant), heat resistant like ABS", safety="fumes like ABS: enclosure, "
             "filter, ventilation"),
    Filament("TPU", (210, 240), (30, 60), (50, 100), False, 55, (4, 8), 1.21,
             uses="flexible parts, gaskets, bumpers; print slowly (direct drive preferred)"),
    Filament("PA", (240, 280), (70, 100), (0, 30), True, 75, (8, 12), 1.14,
             uses="tough, wear-resistant parts, gears; very hygroscopic (dry before and during printing)",
             safety="fumes: ventilation"),
    Filament("PC", (260, 310), (100, 120), (0, 20), True, 80, (6, 8), 1.20,
             uses="strong, heat-resistant parts (about 115 C); warps: enclosure needed", safety="fumes: ventilation"),
    Filament("PLA-CF", (200, 230), (50, 65), (80, 100), False, 50, (4, 6), 1.29, True,
             uses="stiff, matte parts; abrasive: hardened steel nozzle"),
    Filament("PETG-CF", (230, 260), (70, 85), (30, 50), False, 65, (6, 8), 1.30, True,
             uses="stiff functional parts; abrasive: hardened steel nozzle"),
    Filament("PA-CF", (260, 300), (80, 100), (0, 20), True, 80, (8, 12), 1.17, True,
             uses="stiff, heat-resistant engineering parts; abrasive and hygroscopic", safety="fumes: ventilation"),
    Filament("PVA", (190, 220), (45, 60), (80, 100), False, 45, (6, 8), 1.23,
             uses="water-soluble supports (dual extrusion); store dry"),
    Filament("HIPS", (220, 250), (90, 110), (0, 20), True, 65, (4, 6), 1.04,
             uses="limonene-soluble supports for ABS, light parts", safety="fumes: ventilation"),
)}

RESINS: dict[str, Resin] = {r.name: r for r in (
    Resin("standard", 1.10, "isopropyl alcohol (IPA) 90%+, two baths of 2-3 min", (2, 5),
          uses="detailed models and miniatures; brittle"),
    Resin("ABS-like", 1.12, "isopropyl alcohol (IPA), two baths", (3, 6), uses="tougher functional prototypes"),
    Resin("water-washable", 1.10, "water (the waste water is still resin: cure it before disposal)", (2, 5),
          uses="models without IPA; more brittle and moisture sensitive"),
    Resin("tough", 1.12, "isopropyl alcohol (IPA)", (5, 10), uses="snap fits, functional parts"),
    Resin("flexible", 1.08, "isopropyl alcohol (IPA), short", (5, 10), uses="gaskets, soft-touch parts"),
    Resin("castable", 1.10, "isopropyl alcohol (IPA)", (5, 15), uses="jewellery lost-wax casting (burn-out schedule "
          "of the maker)"),
    Resin("high-temp", 1.15, "isopropyl alcohol (IPA)", (10, 60), uses="moulds and heat-resistant parts (thermal "
          "post-cure of the maker)"),
)}

STOCKS: dict[str, StockMaterial] = {s.name: s for s in (
    StockMaterial("softwood", (300, 600), (0.020, 0.030), 25, 1.0, 0.45, 0.5, "air blast, dust extraction",
                  "pine, fir, spruce; climb milling for a clean edge"),
    StockMaterial("hardwood", (250, 500), (0.015, 0.025), 45, 0.75, 0.4, 0.5, "dust extraction",
                  "oak, beech, walnut, maple"),
    StockMaterial("plywood", (300, 500), (0.018, 0.028), 35, 0.75, 0.4, 0.5, "dust extraction",
                  "compression bits avoid tear-out on both faces"),
    StockMaterial("MDF", (300, 500), (0.018, 0.028), 35, 1.0, 0.45, 0.5, "dust extraction (fine dust: mask)",
                  "MDF dust contains glue: extraction and a dust mask"),
    StockMaterial("acrylic", (150, 300), (0.010, 0.020), 60, 0.5, 0.3, 0.3, "air blast to clear chips",
                  "cast acrylic machines cleanly; extruded acrylic melts: single-flute (O-flute) bits, high feed"),
    StockMaterial("HDPE", (150, 300), (0.012, 0.025), 40, 0.75, 0.35, 0.4, "air blast",
                  "single-flute bits; chips can weld: keep the feed up"),
    StockMaterial("POM", (150, 300), (0.012, 0.022), 50, 0.6, 0.35, 0.4, "air blast", "acetal (Delrin): stable, "
                  "machines very well"),
    StockMaterial("foam", (300, 600), (0.030, 0.050), 5, 2.0, 0.5, 0.6, "dust extraction", "EPS / XPS / tooling "
                  "board"),
    StockMaterial("aluminium", (150, 300), (0.004, 0.010), 700, 0.25, 0.15, 0.25,
                  "mist or air blast with lubricant (WD-40 / alcohol on hobby machines)",
                  "6061 / 6082; 1-3 flute bits with a polished flute; adaptive clearing on light machines",
                  metal=True),
    StockMaterial("brass", (100, 200), (0.004, 0.008), 780, 0.25, 0.15, 0.25, "dry or air blast",
                  "free-machining brass (CW614N); zero-rake tools avoid grabbing", metal=True),
    StockMaterial("mild steel", (60, 120), (0.002, 0.005), 1800, 0.1, 0.1, 0.2, "flood or mist coolant",
                  "only on rigid mills; not advised on hobby routers", metal=True),
)}

ALIASES = {
    "pla+": "PLA", "pla plus": "PLA", "petg": "PETG", "pet-g": "PETG", "pet": "PETG", "abs": "ABS", "asa": "ASA",
    "tpu": "TPU", "flex": "TPU", "flessibile": "TPU", "nylon": "PA", "pa6": "PA", "pa12": "PA", "pa": "PA",
    "polycarbonate": "PC", "policarbonato": "PC", "pc": "PC", "pla-cf": "PLA-CF", "pla cf": "PLA-CF",
    "petg-cf": "PETG-CF", "petg cf": "PETG-CF", "pa-cf": "PA-CF", "nylon cf": "PA-CF", "pa cf": "PA-CF",
    "pva": "PVA", "hips": "HIPS",
    "standard resin": "standard", "resina standard": "standard", "standard": "standard", "abs-like": "ABS-like",
    "abs like": "ABS-like", "water washable": "water-washable", "water-washable": "water-washable",
    "lavabile in acqua": "water-washable", "tough": "tough", "flexible resin": "flexible", "castable": "castable",
    "high temp": "high-temp", "high-temp": "high-temp",
    "softwood": "softwood", "pine": "softwood", "pino": "softwood", "abete": "softwood", "legno tenero": "softwood",
    "wood": "softwood", "legno": "softwood", "hardwood": "hardwood", "legno duro": "hardwood", "oak": "hardwood",
    "rovere": "hardwood", "faggio": "hardwood", "beech": "hardwood", "walnut": "hardwood", "noce": "hardwood",
    "plywood": "plywood", "compensato": "plywood", "multistrato": "plywood", "mdf": "MDF", "acrylic": "acrylic",
    "pmma": "acrylic", "plexiglass": "acrylic", "plexiglas": "acrylic", "acrilico": "acrylic", "hdpe": "HDPE",
    "polyethylene": "HDPE", "polietilene": "HDPE", "pom": "POM", "delrin": "POM", "acetal": "POM", "foam": "foam",
    "polistirolo": "foam", "aluminium": "aluminium", "aluminum": "aluminium", "alluminio": "aluminium",
    "6061": "aluminium", "6082": "aluminium", "brass": "brass", "ottone": "brass", "steel": "mild steel",
    "mild steel": "mild steel", "acciaio": "mild steel", "acciaio dolce": "mild steel",
}


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip().lower().replace("_", " "))


def lookup(name: str) -> Filament | Resin | StockMaterial:
    """The table entry of a material name (any of the common spellings)."""
    key = _key(name)
    canonical = ALIASES.get(key) or ALIASES.get(key.replace(" resin", "").replace("resina ", ""))
    for table in (FILAMENTS, RESINS, STOCKS):
        for entry_name, entry in table.items():
            if entry_name.lower() in (key, (canonical or "").lower()):
                return entry
    raise FabricationError(f"unknown material '{name}'. Known: filaments {', '.join(FILAMENTS)}; resins "
                           f"{', '.join(RESINS)}; CNC stock {', '.join(STOCKS)}")


def stock(name: str) -> StockMaterial:
    entry = lookup(name)
    if not isinstance(entry, StockMaterial):
        raise FabricationError(f"'{name}' is a printing material, not a CNC stock material ({', '.join(STOCKS)})")
    return entry


def density(name: str) -> float:
    """g/cm3 (filament) or g/ml (resin)."""
    entry = lookup(name)
    if isinstance(entry, StockMaterial):
        raise FabricationError(f"'{name}' is a CNC stock material, not a printing material")
    return entry.density


def describe(name: str) -> dict:
    """The table entry as a dict with its kind, for the tools (ranges stay ranges)."""
    entry = lookup(name)
    kind = "filament" if isinstance(entry, Filament) else "resin" if isinstance(entry, Resin) else "cnc_stock"
    data = asdict(entry)
    data["kind"] = kind
    data["note"] = ("starting range from data sheets and machining charts: confirm it with a calibration print / "
                    "test cut on your machine and with the maker's data of your spool / resin / tool")
    return data


def catalogue() -> dict[str, list[str]]:
    return {"filaments": list(FILAMENTS), "resins": list(RESINS), "cnc_stock": list(STOCKS)}
