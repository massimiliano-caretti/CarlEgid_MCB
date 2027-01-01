"""
Low-voltage installations (IEC 60364 / CEI 64-8, the Italian adoption): cable resistance at temperature, current-
carrying capacity of copper cables (IEC 60364-5-52 reference methods B1 and C, PVC and XLPE, with the temperature and
grouping factors), voltage drop, choice of the cross-section, coordination of the protective device with the cable
(overload and short circuit, k²S² ≥ I²t), prospective short-circuit currents at the end of a line (IEC 60909-0,
simplified: maximum three-phase and minimum phase-to-PE), protection against indirect contact in TT and TN systems,
earth rod resistance, MCB tripping zones (IEC 60898-1 curves B / C / D) and selectivity of MCBs and RCDs.

These are CALCULATIONS that support a design: in Italy an installation is designed and certified by a qualified
installer / engineer (DM 37/2008), and the national tables (CEI-UNEL 35024/1 for the ampacity in air) and the
manufacturers' data prevail. Every result says so.

Checks: the temperature factor from its formula vs the standard's table; the exact phasor voltage drop vs the
standard approximate formula; the three-phase short-circuit current vs the infinite-network bound of the
transformer.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.domains.engineering.electrical import ElectricalError
from engine.domains.engineering.electrical.units import q, q_opt

SQRT3 = math.sqrt(3)
DESIGN_NOTE = ("support calculation: the installation must be designed / certified by a qualified installer or "
               "engineer (in Italy DM 37/2008); national tables (CEI-UNEL 35024/1) and manufacturers' data prevail")

RHO_20 = {"copper": 0.017241, "aluminium": 0.028264}         # Ω·mm²/m at 20 °C (IEC 60228 / annealed)
ALPHA_20 = {"copper": 0.00393, "aluminium": 0.00403}         # 1/K
MAX_TEMPERATURE = {"PVC": 70.0, "XLPE": 90.0, "EPR": 90.0}   # °C in normal service
# k of the adiabatic short-circuit check (IEC 60364-4-43 Table 43A), initial = max service temperature
K_SHORT_CIRCUIT = {("copper", "PVC"): 115, ("copper", "XLPE"): 143, ("copper", "EPR"): 143,
                   ("aluminium", "PVC"): 76, ("aluminium", "XLPE"): 94, ("aluminium", "EPR"): 94}

SECTIONS_MM2 = (1.5, 2.5, 4, 6, 10, 16, 25, 35, 50, 70, 95, 120)
# IEC 60364-5-52 Tables B.52.4 (PVC) and B.52.5 (XLPE / EPR): copper, ambient air 30 °C, amperes
AMPACITY = {
    ("PVC", "B1", 2): (17.5, 24, 32, 41, 57, 76, 101, 125, 151, 192, 232, 269),
    ("PVC", "B1", 3): (15.5, 21, 28, 36, 50, 68, 89, 110, 134, 171, 207, 239),
    ("PVC", "C", 2): (19.5, 27, 36, 46, 63, 85, 112, 138, 168, 213, 258, 299),
    ("PVC", "C", 3): (17.5, 24, 32, 41, 57, 76, 96, 119, 144, 184, 223, 259),
    ("XLPE", "B1", 2): (23, 31, 42, 54, 75, 100, 133, 164, 198, 253, 306, 354),
    ("XLPE", "B1", 3): (20, 28, 37, 48, 66, 88, 117, 144, 175, 222, 269, 312),
    ("XLPE", "C", 2): (24, 33, 45, 58, 80, 107, 138, 171, 209, 269, 328, 382),
    ("XLPE", "C", 3): (22, 30, 40, 52, 71, 96, 119, 147, 179, 229, 278, 322),
}
# Table B.52.14: ambient air temperature factors
TEMPERATURE_FACTORS = {
    "PVC": {10: 1.22, 15: 1.17, 20: 1.12, 25: 1.06, 30: 1.00, 35: 0.94, 40: 0.87, 45: 0.79, 50: 0.71, 55: 0.61,
            60: 0.50},
    "XLPE": {10: 1.15, 15: 1.12, 20: 1.08, 25: 1.04, 30: 1.00, 35: 0.96, 40: 0.91, 45: 0.87, 50: 0.82, 55: 0.76,
             60: 0.71, 65: 0.65, 70: 0.58},
}
# Table B.52.17, item 1: bunched in air, on a surface, embedded or enclosed
GROUPING_FACTORS = {1: 1.00, 2: 0.80, 3: 0.70, 4: 0.65, 5: 0.60, 6: 0.57, 7: 0.54, 8: 0.52, 9: 0.50, 12: 0.45,
                    16: 0.41, 20: 0.38}
# IEC 60898-1 instantaneous tripping ranges, multiples of In
MCB_CURVES = {"B": (3, 5), "C": (5, 10), "D": (10, 20)}


def _material(material: str) -> str:
    key = {"cu": "copper", "rame": "copper", "al": "aluminium", "aluminum": "aluminium", "alluminio": "aluminium"} \
        .get(str(material).lower(), str(material).lower())
    if key not in RHO_20:
        raise ElectricalError("material: copper or aluminium")
    return key


def _insulation(insulation: str) -> str:
    key = str(insulation).upper()
    if key not in MAX_TEMPERATURE:
        raise ElectricalError("insulation: PVC, XLPE or EPR")
    return key


def _section(section: Any) -> float:
    """mm²: a bare number is read in mm² here (the way sections are always written)."""
    if isinstance(section, (int, float)) and not isinstance(section, bool):
        s = float(section)
    else:
        s = q(section, "area", "section") * 1e6
    if s <= 0:
        raise ElectricalError("the cross-section must be positive (mm²)")
    return s


def _percent(value: Any, name: str) -> float:
    """'4 %' or 4 -> 4.0 (percent)."""
    if isinstance(value, str) and value.strip().endswith("%"):
        return q(value, "dimensionless", name) * 100
    return float(value)


def resistance_per_km(section_mm2: float, material: str = "copper", temperature_C: float = 20.0) -> float:
    """Conductor resistance in Ω/km at a temperature (DC; the skin effect is negligible up to ~120 mm² at 50 Hz)."""
    m = _material(material)
    return RHO_20[m] * (1 + ALPHA_20[m] * (temperature_C - 20)) / section_mm2 * 1000


# --------------------------------------------------------------------------- #
# Ampacity, voltage drop, cross-section
# --------------------------------------------------------------------------- #

def ampacity(section: Any, method: str = "C", insulation: str = "PVC", loaded_conductors: int = 2,
             ambient: Any = "30 °C", grouped: int = 1, Iz0: Any = None) -> dict:
    """
    Current-carrying capacity Iz = Iz0 × k_temperature × k_grouping, copper. Iz0 from IEC 60364-5-52 (methods B1 =
    conductors in conduit on a wall, C = cable clipped on a wall) or given (other methods, aluminium, the national
    table); 2 loaded conductors = single-phase, 3 = three-phase.
    """
    s = _section(section)
    ins = _insulation(insulation)
    table_ins = "XLPE" if ins in ("XLPE", "EPR") else "PVC"
    theta_a = q(ambient, "temperature", "ambient") - 273.15
    theta_max = MAX_TEMPERATURE[ins]
    if theta_a >= theta_max:
        raise ElectricalError("the ambient temperature reaches the insulation's limit")
    out: dict[str, Any] = {}
    if Iz0 is not None:
        base = q(Iz0, "current", "Iz0")
        out["Iz0_source"] = "given"
    else:
        key = (table_ins, str(method).upper(), int(loaded_conductors))
        if key not in AMPACITY:
            raise ElectricalError("table methods: B1 or C, loaded conductors 2 or 3 (give Iz0 for other cases)")
        if s not in SECTIONS_MM2:
            raise ElectricalError(f"table sections (mm²): {', '.join(f'{x:g}' for x in SECTIONS_MM2)}")
        base = float(AMPACITY[key][SECTIONS_MM2.index(s)])
        out["Iz0_source"] = (f"IEC 60364-5-52 Table {'B.52.5' if table_ins == 'XLPE' else 'B.52.4'}, method "
                             f"{key[1]}, {key[2]} loaded conductors, copper, 30 °C air")
    k_temp = math.sqrt((theta_max - theta_a) / (theta_max - 30))
    groups = int(grouped)
    if groups < 1:
        raise ElectricalError("grouped: number of circuits or multicore cables in the group (≥ 1)")
    usable = [n for n in GROUPING_FACTORS if n <= groups]
    k_group = GROUPING_FACTORS[max(usable)] if groups <= 20 else GROUPING_FACTORS[20]
    out.update({"section_mm2": s, "Iz0_A": base, "k_temperature": k_temp, "k_grouping": k_group,
                "Iz_A": base * k_temp * k_group})
    if groups > 20:
        out["warnings"] = ["more than 20 circuits grouped: the factor for 20 was used (the real one is lower)"]
    elif groups not in GROUPING_FACTORS:
        out["notes"] = [f"grouping factor of {max(usable)} circuits used for {groups} (safe side)"]
    table = TEMPERATURE_FACTORS[table_ins]
    rounded = round(theta_a)
    if rounded in table and abs(theta_a - rounded) < 1e-6:
        out["check"] = {"method": "temperature factor: formula √((θmax-θa)/(θmax-30)) vs Table B.52.14",
                        "table": table[rounded], "agrees": abs(table[rounded] - k_temp) <= 0.011}
    out["design_note"] = DESIGN_NOTE
    return out


def voltage_drop(length: Any, section: Any, voltage: Any = "230 V", current: Any = None, power: Any = None,
                 pf: float = 1.0, phases: int = 1, material: str = "copper", insulation: str = "PVC",
                 temperature: Any = None, reactance: Any = "0.08 ohm/km", limit: Any = 4) -> dict:
    """
    ΔU = k·I·L·(R·cosφ + X·sinφ), k = 2 single-phase (V phase-neutral), √3 three-phase (V line-to-line). R at the
    conductor's service temperature (default: the insulation's maximum, the safe side). Recommended limit 4 % of the
    nominal voltage (CEI 64-8 art. 525; the user may give another).
    """
    if phases not in (1, 3):
        raise ElectricalError("phases: 1 or 3")
    v = q(voltage, "voltage", "voltage")
    k = 2.0 if phases == 1 else SQRT3
    if current is not None:
        i = q(current, "current", "current")
    elif power is not None:
        i = q(power, "power", "power") / ((v if phases == 1 else SQRT3 * v) * float(pf))
    else:
        raise ElectricalError("give current or power")
    length_km = q(length, "length", "length") / 1000
    s = _section(section)
    ins = _insulation(insulation)
    theta = q(temperature, "temperature", "temperature") - 273.15 if temperature is not None else \
        MAX_TEMPERATURE[ins]
    r = resistance_per_km(s, material, theta)
    x = q(reactance, "resistance_per_length", "reactance") * 1000
    cos_phi = float(pf)
    sin_phi = math.sqrt(max(0.0, 1 - cos_phi ** 2))
    drop = k * i * length_km * (r * cos_phi + x * sin_phi)
    percent = drop / v * 100
    # exact phasor drop on the per-phase circuit (loop for single-phase)
    v_ref = v if phases == 1 else v / SQRT3
    loop = (2 if phases == 1 else 1) * length_km * complex(r, x)
    v_send = abs(v_ref + loop * i * complex(cos_phi, -sin_phi))
    exact = (v_send - v_ref) / v_ref * 100
    allowed = _percent(limit, "limit")
    out: dict[str, Any] = {"current_A": i, "R_ohm_per_km": r, "X_ohm_per_km": x, "conductor_temperature_C": theta,
                           "drop_V": drop, "drop_pct": percent, "limit_pct": allowed, "within_limit": percent <= allowed,
                           "check": {"method": "exact phasor drop (|U_send| - |U_load|) vs the standard formula",
                                     "drop_pct": exact, "agrees": abs(exact - percent) <= max(0.05, 0.02 * percent)},
                           "design_note": DESIGN_NOTE}
    if percent > allowed:
        out["warnings"] = [f"voltage drop {percent:.2f} % above {allowed:g} %: larger section or shorter line"]
    return out


def cable_section(current: Any, length: Any, voltage: Any = "230 V", phases: int = 1, pf: float = 1.0,
                  protective_device: Any = None, max_drop: Any = 4, method: str = "C", insulation: str = "PVC",
                  ambient: Any = "30 °C", grouped: int = 1, material: str = "copper",
                  reactance: Any = "0.08 ohm/km") -> dict:
    """
    The smallest table section (copper) with Iz ≥ In of the protective device (or Ib) and the voltage drop within
    max_drop; each candidate is listed with the reason it was rejected.
    """
    ib = q(current, "current", "current")
    i_n = q_opt(protective_device, "current", "protective_device")
    needed = i_n if i_n is not None else ib
    if i_n is not None and i_n < ib:
        raise ElectricalError("the protective device's In is below the design current Ib")
    if _material(material) != "copper":
        raise ElectricalError("the built-in table is for copper: for aluminium compute ampacity with Iz0 from the "
                              "national table")
    loaded = 2 if phases == 1 else 3
    tried = []
    for s in SECTIONS_MM2:
        iz = ampacity(s, method, insulation, loaded, ambient, grouped)["Iz_A"]
        drop = voltage_drop(length, s, voltage, current=ib, pf=pf, phases=phases, material=material,
                            insulation=insulation, reactance=reactance, limit=max_drop)
        row = {"section_mm2": s, "Iz_A": iz, "drop_pct": drop["drop_pct"]}
        reasons = []
        if iz < needed:
            reasons.append(f"Iz {iz:.1f} A < {needed:g} A")
        if not drop["within_limit"]:
            reasons.append(f"drop {drop['drop_pct']:.2f} % > {drop['limit_pct']:g} %")
        if reasons:
            row["rejected"] = "; ".join(reasons)
            tried.append(row)
            continue
        tried.append(row)
        return {"section_mm2": s, "Iz_A": iz, "drop_pct": drop["drop_pct"], "candidates": tried,
                "criteria": f"Iz ≥ {'In' if i_n is not None else 'Ib'} = {needed:g} A and ΔU ≤ {drop['limit_pct']:g} %",
                "notes": ["then check the short-circuit withstand (protection, k²S² ≥ I²t) and the minimum sections "
                          "of the rules (e.g. 1.5 mm² for lighting, 2.5 mm² for sockets in CEI 64-8)"],
                "design_note": DESIGN_NOTE}
    return {"section_mm2": None, "candidates": tried,
            "warnings": ["no table section up to 120 mm² satisfies the criteria: parallel cables or another layout"],
            "design_note": DESIGN_NOTE}


# --------------------------------------------------------------------------- #
# Protection coordination
# --------------------------------------------------------------------------- #

def _conventional_tripping(device: str, i_n: float) -> tuple[float, str]:
    if device == "mcb":
        return 1.45 * i_n, "IEC 60898-1: I2 = 1.45 In"
    if device == "fuse":
        factor = 2.1 if i_n <= 4 else (1.9 if i_n < 16 else 1.6)
        return factor * i_n, f"IEC 60269-2 gG: I2 = {factor} In"
    if device == "mccb":
        return 1.3 * i_n, "IEC 60947-2: conventional tripping 1.3 Ir"
    raise ElectricalError("device: mcb, fuse or mccb")


def protection(Ib: Any, In: Any, Iz: Any, device: str = "mcb", section: Any = None, material: str = "copper",
               insulation: str = "PVC", Ik_max: Any = None, breaking_capacity: Any = None, time: Any = None,
               let_through_I2t: Any = None) -> dict:
    """
    Coordination of a protective device with a cable (IEC 60364-4-43 / CEI 64-8 art. 433-434): Ib ≤ In ≤ Iz and
    I2 ≤ 1.45·Iz; short circuit: breaking capacity ≥ Ik_max and k²S² ≥ I²t (the device's let-through I²t, or Ik²·t
    for times up to 5 s).
    """
    ib, i_n, iz = q(Ib, "current", "Ib"), q(In, "current", "In"), q(Iz, "current", "Iz")
    i2, rule = _conventional_tripping(device, i_n)
    checks = {"Ib ≤ In": ib <= i_n, "In ≤ Iz": i_n <= iz, "I2 ≤ 1.45·Iz": i2 <= 1.45 * iz + 1e-9}
    out: dict[str, Any] = {"I2_A": i2, "I2_rule": rule, "1.45_Iz_A": 1.45 * iz}
    if Ik_max is not None and breaking_capacity is not None:
        checks["breaking capacity ≥ Ik_max"] = q(breaking_capacity, "current", "breaking_capacity") >= \
            q(Ik_max, "current", "Ik_max")
    if section is not None and (let_through_I2t is not None or (Ik_max is not None and time is not None)):
        s = _section(section)
        k = K_SHORT_CIRCUIT[(_material(material), _insulation(insulation))]
        if let_through_I2t is not None:
            energy = float(let_through_I2t)
            source = "the device's let-through I²t (A²s)"
        else:
            t = q(time, "time", "time")
            if t > 5:
                raise ElectricalError("the adiabatic check holds up to 5 s")
            energy = q(Ik_max, "current", "Ik_max") ** 2 * t
            source = "Ik²·t"
        withstand = (k * s) ** 2
        checks["k²S² ≥ I²t"] = withstand >= energy
        out.update({"k": k, "k2S2_A2s": withstand, "I2t_A2s": energy, "I2t_source": source,
                    "minimum_section_mm2": math.sqrt(energy) / k})
    out["checks"] = checks
    out["coordinated"] = all(checks.values())
    if not out["coordinated"]:
        out["warnings"] = ["NOT coordinated: " + ", ".join(name for name, ok in checks.items() if not ok)]
    out["design_note"] = DESIGN_NOTE
    return out


def short_circuit(voltage: Any = "400 V", transformer_S: Any = None, transformer_uk: Any = None,
                  transformer_Pk: Any = None, network_Sk: Any = "500 MVA", source_Ik: Any = None,
                  source_phases: int = 3, cables: Sequence[dict] = (), c_max: float = 1.05, c_min: float = 0.95,
                  hot_factor: float = 1.5, reactance: Any = "0.08 ohm/km") -> dict:
    """
    Prospective short-circuit currents at the end of a LV line (IEC 60909-0 simplified, no motor contribution):
    source = MV network (network_Sk) + transformer (S, uk %, Pk), or the prospective current declared at the origin
    (source_Ik, e.g. by the distributor: 6 kA single-phase / 10 kA three-phase are the usual Italian declarations);
    cables [{length, section, pe_section?, material?}] in series. Ik3 max (c_max, R at 20 °C), Ik1 min phase-to-PE
    (c_min, R × hot_factor for the end-of-fault temperature, TN-S, Dyn transformer).
    """
    un = q(voltage, "voltage", "voltage")
    u0 = un / SQRT3
    x_km = q(reactance, "resistance_per_length", "reactance") * 1000
    out: dict[str, Any] = {"voltage_V": un, "c_max": c_max, "c_min": c_min}
    bound = None
    if transformer_S is not None:
        sn = q(transformer_S, "apparent_power", "transformer_S")
        uk = _percent(transformer_uk if transformer_uk is not None else 4, "transformer_uk")
        zt = uk / 100 * un ** 2 / sn
        rt = q(transformer_Pk, "power", "transformer_Pk") * un ** 2 / sn ** 2 if transformer_Pk is not None else \
            0.2 * zt
        xt = math.sqrt(max(zt ** 2 - rt ** 2, 0.0))
        zq = c_max * un ** 2 / q(network_Sk, "apparent_power", "network_Sk")
        z1_source = complex(0.1 * 0.995 * zq, 0.995 * zq) + complex(rt, xt)
        z_loop_source = (2 / 3) * complex(0.1 * 0.995 * zq, 0.995 * zq) + complex(rt, xt)
        bound = c_max * sn / (SQRT3 * un) * 100 / uk
        out["transformer"] = {"Z_ohm": zt, "R_ohm": rt, "X_ohm": xt, "I_rated_A": sn / (SQRT3 * un)}
        if transformer_Pk is None:
            out["notes"] = ["transformer R taken as 0.2 Z (give transformer_Pk for the real value)"]
        if transformer_uk is None:
            out.setdefault("notes", []).append("uk 4 % assumed (give transformer_uk)")
    elif source_Ik is not None:
        ik = q(source_Ik, "current", "source_Ik")
        if source_phases == 3:
            z1_source = complex(0.3, 0.95) / abs(complex(0.3, 0.95)) * c_max * un / (SQRT3 * ik)
            z_loop_source = z1_source
        else:
            z_loop_source = complex(0.3, 0.95) / abs(complex(0.3, 0.95)) * c_max * u0 / ik
            z1_source = z_loop_source
        out["source"] = (f"prospective {ik / 1e3:g} kA at the origin ({'three' if source_phases == 3 else 'single'}"
                         "-phase), R/X 0.3 assumed")
    else:
        raise ElectricalError("give the transformer (transformer_S, transformer_uk) or source_Ik")
    z_phase_20 = 0j
    z_loop_hot = 0j
    lines = []
    for i, cable in enumerate(cables):
        length_km = q(cable.get("length"), "length", f"cable {i + 1} length") / 1000
        s = _section(cable.get("section"))
        pe = _section(cable.get("pe_section", cable.get("section")))
        material = cable.get("material", "copper")
        r20 = resistance_per_km(s, material) * length_km
        rpe20 = resistance_per_km(pe, material) * length_km
        x = x_km * length_km
        z_phase_20 += complex(r20, x)
        z_loop_hot += complex(hot_factor * (r20 + rpe20), 2 * x)
        lines.append({"cable": i + 1, "R_phase_20C_ohm": r20, "R_pe_20C_ohm": rpe20, "X_ohm": x})
    ik1 = c_min * u0 / abs(z_loop_source + z_loop_hot)
    out.update({"cables": lines, "Ik1_min_phase_PE_A": ik1})
    if transformer_S is None and source_phases == 1:
        # single-phase supply: the largest current is phase-neutral (neutral of the same section, cold)
        z_max = z_loop_source + 2 * z_phase_20
        out["Ik1_max_phase_neutral_A"] = c_max * u0 / abs(z_max)
    else:
        z3 = z1_source + z_phase_20
        ik3 = c_max * un / (SQRT3 * abs(z3))
        out.update({"Ik3_max_A": ik3, "Ik3_at_origin_A": c_max * un / (SQRT3 * abs(z1_source)),
                    "peak_ip_A": ik3 * math.sqrt(2) * (1.02 + 0.98 * math.exp(-3 * z3.real / z3.imag))
                    if z3.imag > 0 else None})
    if bound is not None:
        out["check"] = {"method": "Ik3 ≤ the transformer's infinite-network current c·In·100/uk", "bound_A": bound,
                        "agrees": ik3 <= bound * (1 + 1e-9)}
    out["design_note"] = DESIGN_NOTE
    return out


def indirect_contact(system: str, U0: Any = "230 V", RA: Any = None, IDn: Any = None, Zs: Any = None,
                     In: Any = None, curve: str = "C", Ia: Any = None, UL: Any = "50 V") -> dict:
    """
    Protection against indirect contact (automatic disconnection): TT RA·IΔn ≤ UL (50 V, 25 V in special
    locations); TN Zs·Ia ≤ U0 with Ia the current tripping the device in the required time (MCB: the upper end of
    its instantaneous range, IEC 60898-1).
    """
    system = str(system).upper()
    ul = q(UL, "voltage", "UL")
    out: dict[str, Any] = {"system": system}
    if system == "TT":
        if RA is None or IDn is None:
            raise ElectricalError("TT: give RA (earth electrode + PE resistance) and IDn of the RCD")
        ra, idn = q(RA, "resistance", "RA"), q(IDn, "current", "IDn")
        out.update({"touch_voltage_V": ra * idn, "UL_V": ul, "max_RA_ohm": ul / idn, "protected": ra * idn <= ul})
    elif system == "TN":
        u0 = q(U0, "voltage", "U0")
        if Ia is not None:
            ia = q(Ia, "current", "Ia")
            source = "given"
        elif In is not None:
            curve = str(curve).upper()
            if curve not in MCB_CURVES:
                raise ElectricalError("curve: B, C or D")
            ia = MCB_CURVES[curve][1] * q(In, "current", "In")
            source = f"MCB curve {curve}: {MCB_CURVES[curve][1]} × In (instantaneous, < 0.1 s)"
        elif IDn is not None:
            ia = q(IDn, "current", "IDn")
            source = "RCD IΔn"
        else:
            raise ElectricalError("TN: give In and the curve of the MCB, Ia, or IDn")
        out.update({"Ia_A": ia, "Ia_source": source, "max_Zs_ohm": u0 / ia})
        if Zs is not None:
            zs = q(Zs, "resistance", "Zs")
            out.update({"Zs_ohm": zs, "fault_current_A": u0 / zs, "protected": zs * ia <= u0})
    else:
        raise ElectricalError("system: TT or TN (IT needs an insulation monitor: describe it)")
    if out.get("protected") is False:
        out["warnings"] = ["automatic disconnection NOT guaranteed: the installation is unsafe until corrected by a "
                           "qualified installer"]
    out["design_note"] = DESIGN_NOTE
    return out


def earth_rod(resistivity: Any, length: Any, diameter: Any = "16 mm") -> dict:
    """Resistance of one vertical rod (Dwight): R = ρ/(2πL)·(ln(8L/d) - 1). Soil resistivity in Ω·m."""
    rho = q(resistivity, "resistivity", "resistivity")
    length_m, d = q(length, "length", "length"), q(diameter, "length", "diameter")
    r = rho / (2 * math.pi * length_m) * (math.log(8 * length_m / d) - 1)
    return {"R_ohm": r, "notes": ["single rod in uniform soil; the soil's resistivity varies with season and "
                                  "moisture: measure the real resistance (CEI 64-8 verification)"],
            "design_note": DESIGN_NOTE}


def mcb_trip(In: Any, current: Any, curve: str = "C") -> dict:
    """The zone of an IEC 60898-1 MCB at a current: no trip, thermal (overload), uncertain or instantaneous."""
    curve = str(curve).upper()
    if curve not in MCB_CURVES:
        raise ElectricalError("curve: B, C or D")
    i_n, i = q(In, "current", "In"), q(current, "current", "current")
    low, high = MCB_CURVES[curve]
    ratio = i / i_n
    if ratio <= 1.13:
        zone = "no trip (conventional non-tripping current 1.13 In: no trip within 1 h)"
    elif ratio < 1.45:
        zone = "may trip on overload after a long time (between 1.13 and 1.45 In)"
    elif ratio < low:
        zone = "thermal (overload) trip: within 1 h at 1.45 In, faster as the current grows"
    elif ratio < high:
        zone = f"instantaneous range {low}-{high} In: may trip instantly or thermally"
    else:
        zone = f"instantaneous trip (≥ {high} In: below 0.1 s)"
    return {"multiple_of_In": ratio, "zone": zone, "instantaneous_range_A": [low * i_n, high * i_n]}


def selectivity(upstream: dict, downstream: dict, Ik: Any = None) -> dict:
    """
    MCB (curve, In) or RCD (IDn, type S / delay) pairs. MCBs: total selectivity when the prospective current at the
    downstream device stays below the upstream instantaneous threshold (the manufacturers' tables give the real
    limits). RCDs: upstream selective (type S or delayed) and IΔn upstream ≥ 3 × IΔn downstream.
    """
    out: dict[str, Any] = {}
    if "IDn" in upstream or "IDn" in downstream:
        up, down = q(upstream.get("IDn"), "current", "upstream IDn"), q(downstream.get("IDn"), "current",
                                                                          "downstream IDn")
        delayed = str(upstream.get("type", "")).upper() == "S" or bool(upstream.get("delay"))
        out.update({"kind": "RCD", "ratio": up / down, "upstream_selective_type": delayed,
                    "selective": delayed and up >= 3 * down - 1e-12,
                    "rule": "upstream type S (or time-delayed) and IΔn ratio ≥ 3"})
    else:
        curve_up, curve_down = str(upstream.get("curve", "C")).upper(), str(downstream.get("curve", "C")).upper()
        if curve_up not in MCB_CURVES or curve_down not in MCB_CURVES:
            raise ElectricalError("curve: B, C or D")
        in_up, in_down = q(upstream.get("In"), "current", "upstream In"), q(downstream.get("In"), "current",
                                                                             "downstream In")
        limit = MCB_CURVES[curve_up][0] * in_up
        out.update({"kind": "MCB", "overload_ratio": in_up / in_down, "selectivity_limit_A": limit,
                    "rule": "current selectivity up to the upstream lower instantaneous threshold"})
        if in_up <= in_down:
            out["selective"] = False
            out["warnings"] = ["the upstream In is not larger than the downstream one"]
        elif Ik is not None:
            ik = q(Ik, "current", "Ik")
            out["Ik_A"] = ik
            out["selective"] = ik < limit
            out["selectivity"] = "total" if ik < limit else "partial (up to the limit)"
        else:
            out["selective"] = None
            out["selectivity"] = f"partial: guaranteed up to {limit:g} A (give Ik for the verdict)"
        out["notes"] = ["energy (time-current) selectivity between MCBs is given only by the manufacturers' tables"]
    return out
