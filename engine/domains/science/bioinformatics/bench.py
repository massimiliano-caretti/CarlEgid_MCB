"""
Bench calculations, computed (never estimated by the model), with the units parsed and every formula stated:

  dilution          C1 V1 = C2 V2, the missing value (molar <-> mass concentrations with a molecular weight)
  serial_dilution   the concentrations and transfer volumes of a serial dilution
  solution          grams to weigh for a molar / mass / % (w/v) solution, or the concentration of a weighed mass
  nucleic_acid      DNA / RNA mass <-> moles and copies (NEB formulas: dsDNA (bp x 617.96) + 36.04 g/mol...)
  ligation          insert mass for a vector mass and a molar insert:vector ratio
  buffer            a recipe: the stock volumes (or grams of solids) for the final concentrations, water to volume
  ddct              qPCR relative quantification: Livak 2^-ddCt, or Pfaffl with the primer efficiencies; replicate
                    means, standard deviations and the propagated range
  plate_layout      96 / 384-well plates: samples x replicates (+ controls), by row or column, randomised with a fixed
                    seed, optional empty edges; a grid and a CSV text

Growth curves belong to the Biology agent (engine/domains/science/biology/growth.py, the one implementation: steepest ln OD window,
lag, Gompertz fit).
"""

from __future__ import annotations

import csv
import io
import math
import random
import re
import statistics
from dataclasses import dataclass

from engine.domains.science.bioinformatics import BioError

AVOGADRO = 6.02214076e23
MOLAR = {"m": 1.0, "mm": 1e-3, "um": 1e-6, "µm": 1e-6, "nm": 1e-9, "pm": 1e-12, "fm": 1e-15}
MASS = {"kg": 1e3, "g": 1.0, "mg": 1e-3, "ug": 1e-6, "µg": 1e-6, "ng": 1e-9, "pg": 1e-12}
VOLUME = {"l": 1.0, "ml": 1e-3, "ul": 1e-6, "µl": 1e-6, "nl": 1e-9}
NUMBER = r"([-+]?\d*[.,]?\d+(?:[eE][-+]?\d+)?)"


@dataclass
class Quantity:
    value: float                 # in the base unit of its dimension
    dimension: str               # molar (M) | mass_conc (g/L) | percent (% w/v) | x (fold) | volume (L) | mass (g)
    unit: str                    # the unit as written (to answer in the same one)
    factor: float                # base units per one `unit`


def quantity(text, default_unit: str = "") -> Quantity:
    raw = str(text if text is not None else "").strip().replace("μ", "µ")
    match = re.fullmatch(NUMBER + r"\s*(.*)", raw)
    if not match:
        raise BioError(f"not a quantity: {text!r} (e.g. '10 mM', '50 ng/µL', '2 µL')")
    value = float(match.group(1).replace(",", "."))
    unit = (match.group(2) or default_unit).strip()
    key = unit.lower().replace(" ", "").replace("mol/l", "m").replace("micro", "u").replace("x", "x")
    if key in MOLAR:
        return Quantity(value * MOLAR[key], "molar", unit, MOLAR[key])
    if key in ("%", "%w/v", "percent"):
        return Quantity(value, "percent", unit, 1.0)
    if key in ("x", "×"):
        return Quantity(value, "x", unit, 1.0)
    if "/" in key:
        top, bottom = key.split("/", 1)
        if top in MASS and bottom in VOLUME:
            factor = MASS[top] / VOLUME[bottom]
            return Quantity(value * factor, "mass_conc", unit, factor)
    if key in VOLUME:
        return Quantity(value * VOLUME[key], "volume", unit, VOLUME[key])
    if key in MASS:
        return Quantity(value * MASS[key], "mass", unit, MASS[key])
    raise BioError(f"unknown unit {unit!r} in {text!r}")


VOLUME_UNITS = (("L", 1.0), ("mL", 1e-3), ("µL", 1e-6), ("nL", 1e-9))


def _fmt(value: float, unit: str, factor: float) -> str:
    """The value in the unit given; volumes in the unit that keeps the number readable (10 µL, not 0.01 mL)."""
    if unit.lower().replace("u", "µ") in ("l", "ml", "µl", "nl") and value:
        unit, factor = next(((u, f) for u, f in VOLUME_UNITS if abs(value) / f >= 1), VOLUME_UNITS[-1])
    return f"{value / factor:.4g} {unit}".strip()


def _to(q: Quantity, dimension: str, mw: float | None) -> float:
    """A concentration in another dimension (molar <-> g/L <-> % w/v) with the molecular weight."""
    if q.dimension == dimension:
        return q.value
    grams_per_l = {"molar": lambda v: v * _need(mw), "mass_conc": lambda v: v, "percent": lambda v: v * 10.0}
    if q.dimension not in grams_per_l or dimension not in grams_per_l:
        raise BioError(f"cannot convert {q.dimension} to {dimension}")
    g = grams_per_l[q.dimension](q.value)
    return {"molar": g / _need(mw) if dimension == "molar" else 0, "mass_conc": g, "percent": g / 10.0}[dimension]


def _need(mw: float | None) -> float:
    if not mw:
        raise BioError("this conversion between molar and mass concentrations needs the molecular weight (mw, g/mol)")
    return float(mw)


def dilution(c1=None, v1=None, c2=None, v2=None, mw: float | None = None) -> dict:
    given = {k: v for k, v in (("c1", c1), ("v1", v1), ("c2", c2), ("v2", v2)) if v not in (None, "")}
    missing = [k for k in ("c1", "v1", "c2", "v2") if k not in given]
    if len(missing) != 1:
        raise BioError("give exactly three of c1, v1, c2, v2")
    q = {k: quantity(v) for k, v in given.items()}
    target = missing[0]
    if target in ("v1", "v2"):
        dimension = q["c1"].dimension
        a, b = _to(q["c1"], dimension, mw), _to(q["c2"], dimension, mw)
        volume = q["v2"] if target == "v1" else q["v1"]
        value = b * volume.value / a if target == "v1" else a * volume.value / b
        result = _fmt(value, volume.unit, volume.factor)
        extra = {"diluent_volume": _fmt(volume.value - value, volume.unit, volume.factor)} if target == "v1" else \
            {"diluent_to_add": _fmt(value - volume.value, volume.unit, volume.factor)}
        # v1 above v2 (or v2 below v1): the final concentration would be above the stock
        if (value > volume.value) if target == "v1" else (value < volume.value):
            raise BioError("the final concentration is higher than the stock: this is not a dilution")
    else:
        known = q["c2"] if target == "c1" else q["c1"]
        ratio = (q["v2"].value / q["v1"].value) if target == "c1" else (q["v1"].value / q["v2"].value)
        value = known.value * ratio
        result, extra = _fmt(value, known.unit, known.factor), {}
    return {target: result, **extra, "formula": "C1 x V1 = C2 x V2",
            "given": {k: str(v) for k, v in given.items()}}


def serial_dilution(start, factor: float, steps: int, final_volume) -> dict:
    c0 = quantity(start)
    volume = quantity(final_volume)
    if factor <= 1 or steps < 1 or steps > 48:
        raise BioError("factor > 1 and 1-48 steps")
    transfer = volume.value / factor
    rows = [{"step": i, "concentration": _fmt(c0.value / factor ** i, c0.unit, c0.factor),
             "transfer_from_previous": _fmt(transfer, volume.unit, volume.factor) if i else "-",
             "diluent": _fmt(volume.value - transfer, volume.unit, volume.factor) if i else "-"}
            for i in range(steps + 1)]
    return {"factor": factor, "rows": rows,
            "note": f"each tube: {_fmt(transfer, volume.unit, volume.factor)} of the previous + "
                    f"{_fmt(volume.value - transfer, volume.unit, volume.factor)} diluent (final volume "
                    f"{_fmt(volume.value, volume.unit, volume.factor)} before the next transfer is taken out)"}


def solution(volume, concentration=None, mass=None, mw: float | None = None, purity_percent: float = 100.0) -> dict:
    """Grams to weigh (concentration given) or the concentration obtained (mass given)."""
    v = quantity(volume)
    purity = max(float(purity_percent or 100.0), 1e-6) / 100.0
    if concentration not in (None, ""):
        c = quantity(concentration)
        grams = _to(c, "mass_conc", mw) * v.value / purity
        unit, factor = ("mg", 1e-3) if grams < 1 else ("g", 1.0)
        return {"weigh": _fmt(grams, unit, factor), "grams": round(grams, 6),
                "formula": "mass = concentration x volume (x MW for molar) / purity", "purity_percent": purity * 100}
    if mass not in (None, ""):
        m = quantity(mass)
        g_per_l = m.value * purity / v.value
        out = {"mass_concentration": f"{g_per_l:.4g} g/L"}
        if mw:
            out["molarity"] = f"{g_per_l / float(mw) * 1000:.4g} mM"
        return {**out, "formula": "concentration = mass x purity / volume (/ MW for molar)"}
    raise BioError("give the concentration to prepare, or the mass weighed")


NUCLEIC = {"dsdna": (617.96, 36.04), "ssdna": (308.97, 18.02), "rna": (320.5, 159.0)}


def nucleic_acid(length: int, kind: str = "dsDNA", mass=None, moles=None) -> dict:
    """NEB formulas: g/mol = length x per-base mass + ends; copies = moles x Avogadro."""
    key = str(kind or "dsdna").lower().replace(" ", "").replace("-", "")
    if key not in NUCLEIC:
        raise BioError("kind is dsDNA, ssDNA or RNA")
    per_base, ends = NUCLEIC[key]
    mw = int(length) * per_base + ends
    if mass not in (None, ""):
        grams = quantity(mass).value
        mol = grams / mw
    elif moles not in (None, ""):
        mol = quantity(str(moles).replace("mol", "M").replace("molM", "M")).value
        grams = mol * mw
    else:
        raise BioError("give mass (e.g. '100 ng') or moles (e.g. '0.05 pmol')")
    return {"molecular_weight_g_per_mol": round(mw, 2), "mass_ng": round(grams * 1e9, 4),
            "pmol": round(mol * 1e12, 6), "copies": f"{mol * AVOGADRO:.4g}",
            "formula": f"MW = {length} x {per_base} + {ends} g/mol (NEB); copies = mol x 6.022e23"}


def ligation(vector_bp: int, insert_bp: int, vector_mass="50 ng", ratio: float = 3.0) -> dict:
    vector = quantity(vector_mass)
    insert_g = vector.value * (float(insert_bp) / float(vector_bp)) * float(ratio)
    return {"insert_mass_ng": round(insert_g * 1e9, 3), "vector_mass_ng": round(vector.value * 1e9, 3),
            "molar_ratio_insert_to_vector": ratio,
            "formula": "insert ng = vector ng x (insert bp / vector bp) x ratio"}


def buffer(total_volume, components: list[dict]) -> dict:
    """components: {name, final, stock} (liquid stock) or {name, final, mw} (solid, g/mol)."""
    volume = quantity(total_volume)
    rows, used = [], 0.0
    for item in components:
        name = str(item.get("name") or "component")
        final = quantity(item.get("final"))
        if item.get("stock") not in (None, ""):
            stock = quantity(item["stock"])
            dimension = stock.dimension
            ratio = _to(final, dimension, item.get("mw")) / _to(stock, dimension, item.get("mw"))
            if ratio > 1:
                raise BioError(f"{name}: the final concentration is above the stock")
            take = ratio * volume.value
            used += take
            rows.append({"component": name, "add": _fmt(take, volume.unit, volume.factor), "from": str(item["stock"]),
                         "final": str(item.get("final"))})
        else:
            grams = _to(final, "mass_conc", item.get("mw")) * volume.value
            unit, factor = ("mg", 1e-3) if grams < 1 else ("g", 1.0)
            rows.append({"component": name, "weigh": _fmt(grams, unit, factor), "final": str(item.get("final"))})
    if used > volume.value:
        raise BioError("the stock volumes exceed the total volume: use more concentrated stocks")
    rows.append({"component": "water (or solvent)", "add": "to " + _fmt(volume.value, volume.unit, volume.factor),
                 "note": f"about {_fmt(volume.value - used, volume.unit, volume.factor)} after the liquid stocks; "
                         "dissolve the solids first, adjust the pH, then bring to volume"})
    return {"total_volume": str(total_volume), "recipe": rows,
            "formula": "stock volume = final / stock x total volume; solid mass = concentration x volume (x MW)"}


# --- qPCR -------------------------------------------------------------------------------------------------------

def _mean_sd(values: list[float]) -> tuple[float, float]:
    return statistics.fmean(values), (statistics.stdev(values) if len(values) > 1 else 0.0)


def ddct(rows: list[dict], reference_gene: str, control_sample: str, efficiencies: dict | None = None) -> dict:
    """
    rows: {sample, gene, ct} (replicates as repeated rows). Efficiency per gene as amplification factor (2.0 = 100%)
    or percent (95 -> 1.95). Equal efficiencies of 2: Livak; otherwise Pfaffl.
    """
    groups: dict[tuple[str, str], list[float]] = {}
    for row in rows:
        try:
            ct = float(row["ct"])
        except (KeyError, TypeError, ValueError):
            continue                                           # "Undetermined" wells are left out (said below)
        groups.setdefault((str(row["sample"]), str(row["gene"])), []).append(ct)
    samples = sorted({s for s, _ in groups})
    genes = sorted({g for _, g in groups} - {reference_gene})
    if (control_sample, reference_gene) not in groups:
        raise BioError(f"no Ct of the reference gene {reference_gene!r} in the control sample {control_sample!r}")

    def efficiency(gene: str) -> float:
        value = float((efficiencies or {}).get(gene, 2.0))
        return 1.0 + value / 100.0 if value > 3 else value

    pfaffl = any(abs(efficiency(g) - 2.0) > 1e-9 for g in genes + [reference_gene])
    ref_c, ref_c_sd = _mean_sd(groups[(control_sample, reference_gene)])
    results = []
    for gene in genes:
        if (control_sample, gene) not in groups:
            continue
        tgt_c, tgt_c_sd = _mean_sd(groups[(control_sample, gene)])
        for sample in samples:
            if (sample, gene) not in groups or (sample, reference_gene) not in groups:
                continue
            tgt, tgt_sd = _mean_sd(groups[(sample, gene)])
            ref, ref_sd = _mean_sd(groups[(sample, reference_gene)])
            dct, dct_sd = tgt - ref, math.hypot(tgt_sd, ref_sd)
            ddct_value = dct - (tgt_c - ref_c)
            if pfaffl:
                fold = efficiency(gene) ** (tgt_c - tgt) / efficiency(reference_gene) ** (ref_c - ref)
            else:
                fold = 2.0 ** (-ddct_value)
            results.append({"sample": sample, "gene": gene, "mean_ct": round(tgt, 3), "sd_ct": round(tgt_sd, 3),
                            "reference_mean_ct": round(ref, 3), "delta_ct": round(dct, 3), "sd_delta_ct": round(dct_sd, 3),
                            "delta_delta_ct": round(ddct_value, 3), "fold_change": round(fold, 4),
                            "fold_range": [round(2.0 ** (-(ddct_value + dct_sd)), 4),
                                           round(2.0 ** (-(ddct_value - dct_sd)), 4)] if not pfaffl else None,
                            "replicates": len(groups[(sample, gene)])})
    left_out = sum(1 for row in rows if not _is_number(row.get("ct")))
    return {"method": "Pfaffl (efficiency-corrected)" if pfaffl else "Livak 2^-ddCt (efficiencies assumed 100%)",
            "reference_gene": reference_gene, "control_sample": control_sample, "results": results,
            "wells_without_ct": left_out,
            "note": "fold range = 2^-(ddCt +/- SD of dCt), SDs of target and reference combined in quadrature"}


def _is_number(value) -> bool:
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


# --- plates -----------------------------------------------------------------------------------------------------------

PLATES = {96: (8, 12), 384: (16, 24), 24: (4, 6), 48: (6, 8), 6: (2, 3), 12: (3, 4)}


def plate_layout(samples: list[str], replicates: int = 3, plate: int = 96, controls: list[str] | None = None,
                 by: str = "row", randomise: bool = False, seed: int = 1, skip_edges: bool = False) -> dict:
    if plate not in PLATES:
        raise BioError(f"plate of {plate} wells not known ({', '.join(map(str, PLATES))})")
    rows, columns = PLATES[plate]
    wells = []
    order = ([(r, c) for r in range(rows) for c in range(columns)] if by == "row"
             else [(r, c) for c in range(columns) for r in range(rows)])
    for r, c in order:
        if skip_edges and (r in (0, rows - 1) or c in (0, columns - 1)):
            continue
        wells.append(f"{chr(65 + r)}{c + 1}")
    items = [f"{name}" for name in list(controls or []) + list(samples) for _ in range(max(1, int(replicates)))]
    if len(items) > len(wells):
        raise BioError(f"{len(items)} wells needed, {len(wells)} available on a {plate}-well plate"
                       + (" without the edges" if skip_edges else "") + ": use more plates or fewer replicates")
    if randomise:
        random.Random(seed).shuffle(items)
    assignment = dict(zip(wells, items))
    grid = ["\t" + "\t".join(str(c + 1) for c in range(columns))]
    for r in range(rows):
        grid.append(chr(65 + r) + "\t" + "\t".join(assignment.get(f"{chr(65 + r)}{c + 1}", "-") for c in range(columns)))
    buffer_csv = io.StringIO()
    writer = csv.writer(buffer_csv)
    writer.writerow(["well", "content"])
    for well in sorted(assignment, key=lambda w: (w[0], int(w[1:]))):
        writer.writerow([well, assignment[well]])
    return {"plate": plate, "wells_used": len(assignment), "wells_free": len(wells) - len(assignment), "order": by, "randomised": f"yes (seed {seed})" if randomise else "no",
            "edges_left_empty": skip_edges, "grid": "\n".join(grid), "csv": buffer_csv.getvalue()}
