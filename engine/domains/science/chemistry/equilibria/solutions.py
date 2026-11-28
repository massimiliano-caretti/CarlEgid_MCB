"""Acid-base systems and their solutions: Kw, the pH solver (bisection + Newton), speciation, solubility, buffers."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np


LN10 = math.log(10.0)
FARADAY = 96485.33212
GAS_CONSTANT = 8.314462618
ZERO_CELSIUS = 273.15
PKA_SOURCE = "Harris, Quantitative Chemical Analysis (25 °C, I = 0)"

# name -> (pKa values ascending, charge of the most protonated form, species names from most protonated)
LIBRARY: dict[str, tuple[tuple[float, ...], int, tuple[str, ...]]] = {
    "acetic": ((4.756,), 0, ("CH3COOH", "CH3COO-")),
    "formic": ((3.745,), 0, ("HCOOH", "HCOO-")),
    "benzoic": ((4.202,), 0, ("C6H5COOH", "C6H5COO-")),
    "lactic": ((3.86,), 0, ("CH3CH(OH)COOH", "CH3CH(OH)COO-")),
    "hydrofluoric": ((3.17,), 0, ("HF", "F-")),
    "hydrocyanic": ((9.21,), 0, ("HCN", "CN-")),
    "hypochlorous": ((7.53,), 0, ("HClO", "ClO-")),
    "phenol": ((9.997,), 0, ("C6H5OH", "C6H5O-")),
    "boric": ((9.237,), 0, ("B(OH)3", "B(OH)4-")),
    "carbonic": ((6.351, 10.329), 0, ("H2CO3*", "HCO3-", "CO3 2-")),
    "sulfurous": ((1.857, 7.172), 0, ("H2SO3", "HSO3-", "SO3 2-")),
    "oxalic": ((1.250, 4.266), 0, ("H2C2O4", "HC2O4-", "C2O4 2-")),
    "phthalic": ((2.950, 5.408), 0, ("H2Phthalate", "HPhthalate-", "Phthalate 2-")),
    "phosphoric": ((2.148, 7.198, 12.375), 0, ("H3PO4", "H2PO4-", "HPO4 2-", "PO4 3-")),
    "citric": ((3.128, 4.761, 6.396), 0, ("H3Cit", "H2Cit-", "HCit 2-", "Cit 3-")),
    "sulfuric": ((1.99,), -1, ("HSO4-", "SO4 2-")),
    "ammonium": ((9.245,), 1, ("NH4+", "NH3")),
    "methylammonium": ((10.645,), 1, ("CH3NH3+", "CH3NH2")),
    "pyridinium": ((5.20,), 1, ("C5H5NH+", "C5H5N")),
    "tris": ((8.072,), 1, ("TrisH+", "Tris")),
    "glycine": ((2.350, 9.778), 1, ("H2Gly+", "HGly", "Gly-")),
    "edta": ((0.0, 1.5, 2.00, 2.69, 6.13, 10.37), 2,
             ("H6Y2+", "H5Y+", "H4Y", "H3Y-", "H2Y 2-", "HY 3-", "Y 4-")),
}
ALIASES = {
    "acetic acid": "acetic", "acetate": "acetic", "acido acetico": "acetic", "ch3cooh": "acetic",
    "formic acid": "formic", "benzoic acid": "benzoic", "lactic acid": "lactic", "hf": "hydrofluoric",
    "hcn": "hydrocyanic", "hclo": "hypochlorous", "hypochlorite": "hypochlorous", "boric acid": "boric",
    "borate": "boric", "carbonate": "carbonic", "bicarbonate": "carbonic", "co2": "carbonic", "h2co3": "carbonic",
    "oxalate": "oxalic", "phthalate": "phthalic", "khp": "phthalic", "h3po4": "phosphoric", "phosphate": "phosphoric",
    "phosphoric acid": "phosphoric", "citrate": "citric", "citric acid": "citric", "h2so4": "sulfuric",
    "hso4-": "sulfuric", "sulfate": "sulfuric", "sulfite": "sulfurous", "ammonia": "ammonium", "nh3": "ammonium",
    "nh4+": "ammonium", "ammoniaca": "ammonium", "methylamine": "methylammonium", "pyridine": "pyridinium",
    "trizma": "tris", "glycinate": "glycine", "acido fosforico": "phosphoric", "acido citrico": "citric",
}
# pKw of water 0-100 °C (Harris; IAPWS)
PKW_TABLE = ((0, 14.944), (5, 14.734), (10, 14.535), (15, 14.346), (20, 14.167), (25, 13.995), (30, 13.836),
             (35, 13.685), (40, 13.535), (45, 13.396), (50, 13.262), (60, 13.017), (70, 12.80), (80, 12.60),
             (90, 12.42), (100, 12.26))


class EquilibriumError(ValueError):
    """An equilibrium problem that cannot be solved as given (the message says why)."""


@dataclass
class System:
    name: str
    pkas: tuple[float, ...]
    z0: int
    conc: float
    species: tuple[str, ...]


def pkw(temperature_c: float = 25.0) -> float:
    temps = [t for t, _ in PKW_TABLE]
    if not temps[0] <= temperature_c <= temps[-1]:
        raise EquilibriumError("Kw is tabulated for 0-100 °C")
    return float(np.interp(temperature_c, temps, [v for _, v in PKW_TABLE]))


def nernst_slope(temperature_c: float = 25.0) -> float:
    """RT ln10 / F in volts (0.05916 V at 25 °C)."""
    return GAS_CONSTANT * (temperature_c + ZERO_CELSIUS) * LN10 / FARADAY


def system(spec: dict | str, conc: float | None = None) -> System:
    """{"system": "acetic", "conc": 0.1} or {"pka": [..], "z0": 0, "conc": .., "name": ..}."""
    if isinstance(spec, str):
        spec = {"system": spec, "conc": conc}
    name = str(spec.get("system") or spec.get("name") or "").strip()
    c = float(spec.get("conc", conc if conc is not None else 0) or 0)
    if c < 0:
        raise EquilibriumError(f"{name}: negative concentration")
    if spec.get("pka") is not None:
        pkas = tuple(sorted(float(v) for v in (spec["pka"] if isinstance(spec["pka"], (list, tuple))
                                                 else [spec["pka"]])))
        z0 = int(spec.get("z0", 0))
        species = tuple(spec.get("species") or (f"{name or 'H'}{len(pkas) - j}" for j in range(len(pkas) + 1)))
        return System(name or "acid", pkas, z0, c, species)
    key = ALIASES.get(name.lower(), name.lower().replace(" acid", "").replace("acido ", ""))
    if key not in LIBRARY:
        raise EquilibriumError(f"unknown acid-base system {name!r}: give its pKa values (pka: [...]) and the charge "
                               f"of its most protonated form (z0); built in: {', '.join(sorted(LIBRARY))}")
    pkas, z0, species = LIBRARY[key]
    return System(key, pkas, z0, c, species)


def _fractions(log_h: float, log_ks: Sequence[float]) -> np.ndarray:
    """α_j (j = protons removed) from ln[H+] and the ln of the stepwise concentration constants."""
    n = len(log_ks)
    terms = np.array([(n - j) * log_h + sum(log_ks[:j]) for j in range(n + 1)])
    top = terms.max()
    weights = np.exp(terms - top)
    return weights / weights.sum()


def davies(charge: int, ionic_strength: float, temperature_c: float = 25.0) -> float:
    a = 0.4918 + 6.6098e-4 * temperature_c + 5.0231e-6 * temperature_c ** 2
    root = math.sqrt(max(ionic_strength, 0.0))
    return 10 ** (-a * charge * charge * (root / (1 + root) - 0.3 * ionic_strength))


def _residual(log_h: float, systems, log_ks_all, ions: list[tuple[float, int]], log_kw: float) -> float:
    h = math.exp(log_h)
    total = h - math.exp(log_kw - log_h) + sum(c * z for c, z in ions)
    for sys_, log_ks in zip(systems, log_ks_all):
        alphas = _fractions(log_h, log_ks)
        total += sys_.conc * float(sum(a * (sys_.z0 - j) for j, a in enumerate(alphas)))
    return total


def _bisection(f, low: float, high: float) -> float:
    f_low, f_high = f(low), f(high)
    if f_low > 0 or f_high < 0:
        raise EquilibriumError("no pH between -1 and 16 satisfies the charge balance: check the concentrations")
    for _ in range(200):
        middle = (low + high) / 2
        if f(middle) < 0:
            low = middle
        else:
            high = middle
        if high - low < 1e-13:
            break
    return (low + high) / 2


def _newton(f, start: float, low: float, high: float) -> float | None:
    x = start
    for _ in range(300):
        value = f(x)
        step_h = 1e-7
        slope = (f(x + step_h) - f(x - step_h)) / (2 * step_h)
        if slope <= 0 or not math.isfinite(slope):
            return None
        step = max(-1.5, min(1.5, value / slope))
        x = min(high, max(low, x - step))
        if abs(step) < 1e-12:
            return x
    return None


def solve_ph(systems: Sequence[dict | System] = (), cations: float = 0.0, anions: float = 0.0,
             ions: Sequence[dict] = (), temperature: float = 25.0, activity: bool = False,
             pkw_value: float | None = None) -> dict:
    """
    pH of a mixture. cations / anions: molar concentrations of monovalent strong ions (Na+ of NaOH, Cl- of HCl);
    ions: [{"conc", "charge"}] for others (Ca2+, SO4 2- of a fully dissociated salt...).
    """
    parsed = [s if isinstance(s, System) else system(s) for s in systems]
    strong = [(float(cations), 1), (float(anions), -1)] + [(float(i["conc"]), int(i["charge"])) for i in ions]
    kw_p = float(pkw_value) if pkw_value is not None else pkw(temperature)
    notes = [f"pKw = {kw_p:.3f} at {temperature:g} °C"]
    if any(s.name in LIBRARY for s in parsed):
        notes.append(f"built-in pKa values: {PKA_SOURCE}" + ("; they are 25 °C values: give yours for "
                                                             f"{temperature:g} °C" if temperature != 25 else ""))
    ionic = 0.5 * sum(c * z * z for c, z in strong)
    gammas = {}
    low, high = -16.5 * LN10, 1.5 * LN10                      # ln[H+] between pH 16.5 and pH -1.5
    log_h = None
    for _ in range(60 if activity else 1):
        def gamma(z: int) -> float:
            if not activity:
                return 1.0
            if z not in gammas:
                gammas[z] = davies(z, ionic, temperature)
            return gammas[z]
        gammas.clear()
        g1 = gamma(1)
        log_kw = -kw_p * LN10 - 2 * math.log(g1)
        log_ks_all = []
        for s in parsed:
            ks = []
            for j, pka in enumerate(s.pkas, 1):
                z_before, z_after = s.z0 - (j - 1), s.z0 - j
                ks.append(-pka * LN10 + math.log(gamma(z_before)) - math.log(g1) - math.log(gamma(z_after)))
            log_ks_all.append(ks)

        def f(x: float) -> float:
            return _residual(x, parsed, log_ks_all, strong, log_kw)

        log_h = _bisection(f, low, high)
        if not activity:
            break
        h = math.exp(log_h)
        new_ionic = 0.5 * (h + math.exp(log_kw - log_h)) + 0.5 * sum(c * z * z for c, z in strong)
        for s, log_ks in zip(parsed, log_ks_all):
            for j, a in enumerate(_fractions(log_h, log_ks)):
                new_ionic += 0.5 * s.conc * a * (s.z0 - j) ** 2
        if abs(new_ionic - ionic) < 1e-12:
            ionic = new_ionic
            break
        ionic = new_ionic
    if log_h is None:
        raise EquilibriumError("not solved")
    newton = _newton(f, -7 * LN10 if abs(log_h + 7 * LN10) > 1 else -3 * LN10, low, high)
    h = math.exp(log_h)
    g1 = davies(1, ionic, temperature) if activity else 1.0
    ph = -math.log10(g1 * h)
    species = []
    for s, log_ks in zip(parsed, log_ks_all):
        alphas = _fractions(log_h, log_ks)
        species.append({"system": s.name, "total": s.conc, "pka": list(s.pkas),
                        "species": {name: {"fraction": float(a), "conc": float(a * s.conc)}
                                    for name, a in zip(s.species, alphas)}})
    newton_ph = -math.log10(g1 * math.exp(newton)) if newton is not None else None
    if activity:
        notes.append(f"activities by the Davies equation (I = {ionic:.4g} M; reliable up to about 0.5 M)")
    else:
        notes.append("concentrations used for activities (ideal solution): ask for activities at high ionic "
                     "strength")
    return {"pH": ph, "pOH": kw_p - ph, "h_conc": h, "oh_conc": math.exp(log_kw - log_h),
            "ionic_strength": ionic, "systems": species, "temperature_c": temperature, "notes": notes,
            "check": {"newton_pH": newton_ph, "charge_balance_residual": f(log_h),
                      "agrees": newton_ph is not None and abs(newton_ph - ph) < 1e-6}}


def speciation(spec: dict | str, ph_from: float = 0.0, ph_to: float = 14.0, step: float = 0.25) -> dict:
    """α of every species over a pH range (ideal, 25 °C pKa values unless given)."""
    s = spec if isinstance(spec, System) else system(spec if isinstance(spec, dict) else {"system": spec})
    if step <= 0 or ph_to <= ph_from:
        raise EquilibriumError("give ph_from < ph_to and a positive step")
    grid = np.arange(ph_from, ph_to + step / 2, step)
    log_ks = [-p * LN10 for p in s.pkas]
    rows = [[float(v) for v in _fractions(-ph * LN10, log_ks)] for ph in grid]
    crossings = [{"pH": p, "between": [s.species[j], s.species[j + 1]]} for j, p in enumerate(s.pkas)]
    return {"system": s.name, "pka": list(s.pkas), "species": list(s.species), "pH": grid.round(6).tolist(),
            "fractions": rows, "equal_fractions_at": crossings,
            "check": {"fractions_sum_to_one": all(abs(sum(r) - 1) < 1e-12 for r in rows), "agrees": True}}


def alpha_at(spec: dict | str, ph: float, index: int = -1) -> float:
    s = spec if isinstance(spec, System) else system(spec if isinstance(spec, dict) else {"system": spec})
    return float(_fractions(-ph * LN10, [-p * LN10 for p in s.pkas])[index])


def solubility(ksp: float, cation_count: int = 1, anion_count: int = 1, common_cation: float = 0.0,
               common_anion: float = 0.0) -> dict:
    """Molar solubility s of MmXn from Ksp = [M]^m [X]^n (ideal; no hydrolysis or complexes)."""
    m, n = int(cation_count), int(anion_count)
    if ksp <= 0 or m < 1 or n < 1:
        raise EquilibriumError("Ksp > 0 and positive stoichiometry needed")

    def excess(log_s: float) -> float:
        s = math.exp(log_s)
        return m * math.log(m * s + common_cation) + n * math.log(n * s + common_anion) - math.log(ksp)

    log_s = _bisection(excess, -200.0, 10.0)
    s = math.exp(log_s)
    closed = (ksp / (m ** m * n ** n)) ** (1 / (m + n)) if not (common_cation or common_anion) else None
    back = (m * s + common_cation) ** m * (n * s + common_anion) ** n
    return {"molar_solubility": s, "cation_conc": m * s + common_cation, "anion_conc": n * s + common_anion,
            "notes": ["ideal solution; hydrolysis, ion pairs and complexes are not included"],
            "check": {"ksp_back": back, "closed_form": closed,
                      "agrees": abs(back / ksp - 1) < 1e-8 and (closed is None or abs(closed / s - 1) < 1e-8)}}


def buffer_recipe(spec: dict | str, total: float, target_ph: float, volume_l: float = 1.0,
                  temperature: float = 25.0, activity: bool = False) -> dict:
    """
    The strong base (or acid) to add to the most protonated form of the system (with its counter-ions) to reach the
    target pH: exact, by the charge balance; compared with the Henderson-Hasselbalch estimate.
    """
    s = system(spec if isinstance(spec, dict) else {"system": spec}, total)
    s.conc = float(total)
    counter_anions = s.z0 * total if s.z0 > 0 else 0.0
    counter_cations = -s.z0 * total if s.z0 < 0 else 0.0

    def ph_with(base: float) -> float:
        return solve_ph([s], cations=counter_cations + max(base, 0.0),
                        anions=counter_anions + max(-base, 0.0), temperature=temperature, activity=activity)["pH"]

    limit = total * (len(s.pkas) + 1) + 1.0
    low, high = -limit, limit
    if not ph_with(low) <= target_ph <= ph_with(high):
        raise EquilibriumError("this pH cannot be reached with this system and concentration")
    for _ in range(200):
        middle = (low + high) / 2
        if ph_with(middle) < target_ph:
            low = middle
        else:
            high = middle
        if high - low < 1e-14 * max(1.0, limit):
            break
    base = (low + high) / 2
    nearest = min(range(len(s.pkas)), key=lambda j: abs(s.pkas[j] - target_ph))
    ratio = 10 ** (target_ph - s.pkas[nearest])
    step = 1e-4
    capacity = (2 * step) / (ph_with(base + step * total) - ph_with(base - step * total)) * total
    result = {"system": s.name, "total_conc": total, "target_pH": target_ph,
              "start_from": s.species[0] + (" (with its counter-ion)" if s.z0 else ""),
              "strong_base_conc" if base >= 0 else "strong_acid_conc": abs(base),
              "strong_base_mol" if base >= 0 else "strong_acid_mol": abs(base) * volume_l, "volume_l": volume_l,
              "buffer_capacity_mol_per_l_per_pH": capacity,
              "henderson_hasselbalch": {"pKa_used": s.pkas[nearest], "ratio_base_to_acid": ratio,
                                        "note": "approximation; the exact amount above includes water and the other "
                                                "equilibria"},
              "notes": ["useful buffering within about pKa ± 1"] +
              ([] if abs(s.pkas[nearest] - target_ph) <= 1 else ["the target is more than 1 unit from every pKa: "
                                                                   "poor buffer capacity"])}
    result["check"] = {"pH_with_this_amount": ph_with(base), "agrees": abs(ph_with(base) - target_ph) < 1e-6}
    return result


