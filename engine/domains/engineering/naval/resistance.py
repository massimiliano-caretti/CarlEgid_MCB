"""
Resistance, power and propulsion of ships and boats.

  ittc57          friction line C_F = 0.075 / (log10 Rn - 2)^2
  holtrop         Holtrop & Mennen (1982, International Shipbuilding Progress 29(335)): friction with form factor,
                  appendages, wave, bulb, transom and correlation resistance of displacement ships; verified
                  against the paper's worked example (205 m ship at 25 kn); version 1984 uses the form factor and
                  the wave-resistance term of Holtrop's 1984 re-analysis instead
  savitsky        Savitsky (1964) prismatic planing hull, the simple case of thrust through the centre of gravity:
                  running trim, wetted length, resistance and effective power, with the validity limits of the
                  method and the porpoising margin of Day & Haag
  froude_scale    model <-> ship: Froude scaling of speed, forces and power, with the ITTC-57 friction correction
  hull_speed      Froude number, speed-length ratio, the displacement "hull speed" 1.34 sqrt(LWL ft)
  power_chain     effective -> delivered -> brake power through the efficiencies, ideal efficiency of the actuator
                  disc (momentum theory upper bound), propeller slip
  crouch          Crouch's planing speed formula V = C / sqrt(displacement_lb / shp) (empirical, constant C by
                  boat type, as in Gerr's "Propeller Handbook")
  electric        battery capacity, endurance and range of an electric boat, solar energy of the deck panels

Speeds in m/s inside (inputs may be "12 kn"); powers in W inside and kW in the results.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics import units
from engine.domains.engineering.naval import NavalError

G = 9.80665
KNOT = 1852 / 3600
NU_SEA_15C = 1.18831e-6           # m²/s, sea water at 15 °C (ITTC 7.5-02-01-03)
NU_FRESH_15C = 1.13902e-6
CROUCH = {"average": 150, "runabout": 150, "cruiser": 150, "high_speed": 190, "light_planing": 190,
          "race": 210, "hydroplane": 230}


def ittc57(reynolds: float) -> float:
    if reynolds <= 1e4:
        raise NavalError(f"Reynolds number {reynolds:.3g} too small for the ITTC-57 line")
    return 0.075 / (math.log10(reynolds) - 2) ** 2


def _speeds(value: Any) -> list[float]:
    values = value if isinstance(value, (list, tuple)) else [value]
    speeds = [units.q(v, "velocity", "speed") for v in values]
    if not speeds or any(v <= 0 for v in speeds):
        raise NavalError("give one or more positive speeds ('12 kn')")
    return speeds


def friction(speed: Any, length: Any, wetted_surface: Any, water: str = "sea") -> dict:
    v = units.q(speed, "velocity", "speed")
    L = units.q(length, "length", "length")
    S = units.q(wetted_surface, "area", "wetted surface")
    nu, rho = (NU_FRESH_15C, 1000.0) if str(water).startswith("fresh") else (NU_SEA_15C, 1025.0)
    rn = v * L / nu
    cf = ittc57(rn)
    return {"Reynolds": rn, "CF": cf, "RF_kN": 0.5 * rho * v ** 2 * S * cf / 1e3,
            "note": "ITTC-57 line, 15 °C water"}


# --------------------------------------------------------------------------- #
# Holtrop & Mennen
# --------------------------------------------------------------------------- #

def holtrop(length: Any, beam: Any, draft: Any, volume: Any, speed: Any, lcb: float = 0.0, cm: float = 0.98,
            cwp: float | None = None, abt: Any = 0, hb: Any = None, transom_area: Any = 0,
            wetted_surface: Any = None, appendage_area: Any = 0, k2: float = 1.5, c_stern: float = 0.0,
            draft_fwd: Any = None, water: str = "sea", version: Any = 1982) -> dict:
    """Holtrop & Mennen 1982 (or the 1984 variant). length = LWL, lcb in % of L forward of 0.5 L (negative aft), abt transverse bulb area at the
    forward perpendicular, hb its centre above the keel, c_stern -25 pram with gondola, -10 V-shaped, 0 normal,
    +10 U-shaped sections with Hogner stern."""
    L = units.q(length, "length", "LWL")
    B = units.q(beam, "length", "beam")
    T = units.q(draft, "length", "draft")
    TF = units.q(draft_fwd, "length", "draft fwd") if draft_fwd is not None else T
    vol = units.q(volume, "volume", "displacement volume")
    ABT = units.q(abt, "area", "bulb area")
    hB = units.q(hb, "length", "bulb centre height") if hb is not None else 0.4 * TF
    AT = units.q(transom_area, "area", "transom area")
    Sapp = units.q(appendage_area, "area", "appendage area")
    rho, nu = (1000.0, NU_FRESH_15C) if str(water).startswith("fresh") else (1025.0, NU_SEA_15C)
    cb = vol / (L * B * T)
    cp = cb / cm
    if cwp is None:
        raise NavalError("give cwp (waterplane coefficient): naval_compute hydrostatics computes it from the hull")
    warnings = []
    if not (0.55 <= cp <= 0.85):
        warnings.append(f"Cp = {cp:.3f} outside the 0.55-0.85 range of the regression")
    if not (3.9 <= L / B <= 9.5):
        warnings.append(f"L/B = {L / B:.2f} outside the 3.9-9.5 range of the regression")
    if not (2.1 <= B / T <= 4.0):
        warnings.append(f"B/T = {B / T:.2f} outside the 2.1-4.0 range of the regression")
    LR = L * (1 - cp + 0.06 * cp * lcb / (4 * cp - 1))
    version = int(version)
    if version not in (1982, 1984):
        raise NavalError("version: 1982 (Holtrop & Mennen) or 1984 (Holtrop's re-analysis)")
    if version == 1984:
        k1 = 0.93 + 0.487118 * (1 + 0.011 * c_stern) * (B / L) ** 1.06806 * (T / L) ** 0.46106 \
            * (L / LR) ** 0.121563 * (L ** 3 / vol) ** 0.36486 * (1 - cp) ** -0.604247
    else:
        ratio_tl = T / L
        if ratio_tl > 0.05:
            c12 = ratio_tl ** 0.2228446
        elif ratio_tl > 0.02:
            c12 = 48.20 * (ratio_tl - 0.02) ** 2.078 + 0.479948
        else:
            c12 = 0.479948
        k1 = (1 + 0.003 * c_stern) * (0.93 + c12 * (B / LR) ** 0.92497 * (0.95 - cp) ** -0.521448
                                      * (1 - cp + 0.0225 * lcb) ** 0.6906)
    if wetted_surface is None:
        S = L * (2 * T + B) * math.sqrt(cm) * (0.4530 + 0.4425 * cb - 0.2862 * cm - 0.003467 * B / T
                                               + 0.3696 * cwp) + 2.38 * ABT / cb
        s_source = "Holtrop's estimate"
    else:
        S = units.q(wetted_surface, "area", "wetted surface")
        s_source = "given"
    c7 = 0.229577 * (B / L) ** 0.33333 if B / L < 0.11 else (B / L if B / L < 0.25 else 0.5 - 0.0625 * L / B)
    ie = 1 + 89 * math.exp(-(L / B) ** 0.80856 * (1 - cwp) ** 0.30484 * (1 - cp - 0.0225 * lcb) ** 0.6367
                           * (LR / B) ** 0.34574 * (100 * vol / L ** 3) ** 0.16302)
    c1 = 2223105 * c7 ** 3.78613 * (T / B) ** 1.07961 * (90 - ie) ** -1.37565
    c3 = 0.56 * ABT ** 1.5 / (B * T * (0.31 * math.sqrt(ABT) + TF - hB)) if ABT > 0 else 0.0
    c2 = math.exp(-1.89 * math.sqrt(c3))
    c5 = 1 - 0.8 * AT / (B * T * cm)
    lam = 1.446 * cp - 0.03 * L / B if L / B < 12 else 1.446 * cp - 0.36
    c16 = 8.07981 * cp - 13.8673 * cp ** 2 + 6.984388 * cp ** 3 if cp < 0.8 else 1.73014 - 0.7067 * cp
    m1 = 0.0140407 * L / T - 1.75254 * vol ** (1 / 3) / L - 4.79323 * B / L - c16
    ratio = L ** 3 / vol
    c15 = -1.69385 if ratio < 512 else (0.0 if ratio > 1726.91 else -1.69385 + (L / vol ** (1 / 3) - 8.0) / 2.36)
    c4 = min(TF / L, 0.04)
    ca = 0.006 * (L + 100) ** -0.16 - 0.00205 + 0.003 * math.sqrt(L / 7.5) * cb ** 4 * c2 * (0.04 - c4)
    rows = []
    for v in _speeds(speed):
        q = 0.5 * rho * v ** 2
        fn = v / math.sqrt(G * L)
        cf = ittc57(v * L / nu)
        rf = q * S * cf
        rapp = q * Sapp * k2 * cf
        if version == 1984:
            m4 = c15 * 0.4 * math.exp(-0.034 * fn ** -3.29)
        else:
            m4 = c15 * cp ** 2 * math.exp(-0.1 * fn ** -2)
        rw = c1 * c2 * c5 * vol * rho * G * math.exp(m1 * fn ** -0.9 + m4 * math.cos(lam * fn ** -2))
        if ABT > 0:
            pb = 0.56 * math.sqrt(ABT) / (TF - 1.5 * hB)
            fni = v / math.sqrt(G * (TF - hB - 0.25 * math.sqrt(ABT)) + 0.15 * v ** 2)
            rb = 0.11 * math.exp(-3 * pb ** -2) * fni ** 3 * ABT ** 1.5 * rho * G / (1 + fni ** 2)
        else:
            rb = 0.0
        if AT > 0:
            fnt = v / math.sqrt(2 * G * AT / (B + B * cwp))
            rtr = q * AT * (0.2 * (1 - 0.2 * fnt) if fnt < 5 else 0.0)
        else:
            rtr = 0.0
        ra = q * S * ca
        total = rf * k1 + rapp + rw + rb + rtr + ra
        rows.append({"speed_kn": v / KNOT, "speed_m_s": v, "Fn": fn, "Rn": v * L / nu, "CF": cf,
                     "RF_kN": rf / 1e3, "RF_1k1_kN": rf * k1 / 1e3, "Rapp_kN": rapp / 1e3, "RW_kN": rw / 1e3,
                     "RB_kN": rb / 1e3, "RTR_kN": rtr / 1e3, "RA_kN": ra / 1e3, "RT_kN": total / 1e3,
                     "PE_kW": total * v / 1e3})
        if fn > 0.45:
            warnings.append(f"Fn = {fn:.2f} above 0.45: outside the method's range")
    return {"method": "Holtrop & Mennen 1982" if version == 1982 else "Holtrop 1984 (form factor and wave terms)",
            "CB": cb, "CP": cp, "LR_m": LR, "one_plus_k1": k1,
            "wetted_surface_m2": S, "wetted_surface_source": s_source, "iE_deg": ie, "CA": ca,
            "speeds": rows, "warnings": list(dict.fromkeys(warnings)),
            "note": "statistical method: typical uncertainty a few percent inside its range, more outside"}


def cl_of(mass: float, v: float, b: float, rho: float) -> float:
    return mass * G / (0.5 * rho * v ** 2 * b ** 2)


# --------------------------------------------------------------------------- #
# Savitsky planing
# --------------------------------------------------------------------------- #

def _savitsky_point(v: float, mass: float, b: float, lcg: float, beta_deg: float, rho: float, nu: float,
                    tau: float) -> dict | None:
    """Wetted length-beam ratio and forces at a given trim tau (deg); None when there is no planing solution."""
    weight = mass * G
    cv = v / math.sqrt(G * b)
    cl_beta = weight / (0.5 * rho * v ** 2 * b ** 2)
    # CL0 from CLbeta = CL0 - 0.0065 beta CL0^0.6 (solve by fixed point / bisection)
    low, high = cl_beta, cl_beta * 3 + 1
    for _ in range(100):
        mid = (low + high) / 2
        if mid - 0.0065 * beta_deg * mid ** 0.6 < cl_beta:
            low = mid
        else:
            high = mid
    cl0 = (low + high) / 2
    # CL0 = tau^1.1 (0.012 lambda^0.5 + 0.0055 lambda^2.5 / Cv^2): increasing in lambda
    target = cl0 / tau ** 1.1

    def lift(lam: float) -> float:
        return 0.012 * lam ** 0.5 + 0.0055 * lam ** 2.5 / cv ** 2

    lo, hi = 1e-4, 50.0
    if lift(hi) < target:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        if lift(mid) < target:
            lo = mid
        else:
            hi = mid
    lam = (lo + hi) / 2
    lp = lam * b * (0.75 - 1 / (5.21 * cv ** 2 / lam ** 2 + 2.39))
    t = math.radians(tau)
    base = 0.012 * lam ** 0.5 * tau ** 1.1
    inner = 1 - (base - 0.0065 * beta_deg * base ** 0.6) / (lam * math.cos(t))
    if inner <= 0:
        return None
    vm = v * math.sqrt(inner)
    rn = vm * lam * b / nu
    cf = ittc57(rn) + 0.0004
    df = 0.5 * rho * vm ** 2 * lam * b ** 2 / math.cos(math.radians(beta_deg)) * cf
    drag = weight * math.tan(t) + df / math.cos(t)
    return {"trim_deg": tau, "lambda": lam, "lp_m": lp, "Cv": cv, "CL0": cl0, "Vm_m_s": vm, "Df_N": df,
            "R_N": drag, "moment_residual_m": lp - lcg}


def savitsky(displacement: Any, beam: Any, lcg: Any, deadrise: Any, speed: Any, water: str = "sea") -> dict:
    """Savitsky 1964 for a prismatic planing hull; lcg from the transom, beam = chine beam, deadrise in degrees.
    Simple case: all forces through the centre of gravity (thrust line, friction and lift moments ignored)."""
    mass = units.q(displacement, "mass", "displacement")
    b = units.q(beam, "length", "chine beam")
    lcg_m = units.q(lcg, "length", "LCG from transom")
    beta = math.degrees(units.q(deadrise, "angle", "deadrise")) if isinstance(deadrise, str) else float(deadrise)
    rho, nu = (1000.0, NU_FRESH_15C) if str(water).startswith("fresh") else (1025.0, NU_SEA_15C)
    rows, warnings = [], []
    for v in _speeds(speed):
        taus = np.linspace(0.5, 20, 391)
        points = [_savitsky_point(v, mass, b, lcg_m, beta, rho, nu, float(t)) for t in taus]
        solution = None
        for first, second in zip(points, points[1:]):
            if first and second and (first["moment_residual_m"] <= 0) != (second["moment_residual_m"] <= 0):
                lo, hi = first["trim_deg"], second["trim_deg"]
                for _ in range(60):
                    mid = (lo + hi) / 2
                    p = _savitsky_point(v, mass, b, lcg_m, beta, rho, nu, mid)
                    if p is None:
                        break
                    if (p["moment_residual_m"] <= 0) == (first["moment_residual_m"] <= 0):
                        lo = mid
                    else:
                        hi = mid
                solution = _savitsky_point(v, mass, b, lcg_m, beta, rho, nu, (lo + hi) / 2)
                break
        if solution is None:
            rows.append({"speed_kn": v / KNOT, "error": "no planing equilibrium (too slow, LCG outside the "
                                                        "wetted length, or outside the method's range)"})
            continue
        cv, lam, tau = solution["Cv"], solution["lambda"], solution["trim_deg"]
        row = {"speed_kn": v / KNOT, "speed_m_s": v, "trim_deg": tau, "wetted_length_beam_ratio": lam,
               "mean_wetted_length_m": lam * b, "Cv": cv, "CL0": solution["CL0"],
               "friction_kN": solution["Df_N"] / 1e3, "resistance_kN": solution["R_N"] / 1e3,
               "PE_kW": solution["R_N"] * v / 1e3, "resistance_to_weight": solution["R_N"] / (mass * G)}
        row["sqrt_CLbeta_over_2"] = math.sqrt(cl_of(mass, v, b, rho) / 2)
        notes = []
        if not 0.6 <= cv <= 13:
            notes.append(f"Cv = {cv:.2f} outside 0.6-13")
        if not 2 <= tau <= 15:
            notes.append(f"trim {tau:.1f} deg outside 2-15 deg")
        if lam > 4:
            notes.append(f"lambda = {lam:.2f} above 4")
        if beta > 30:
            notes.append(f"deadrise {beta:.0f} deg above 30 deg")
        if cv < 1.5:
            notes.append("Cv below about 1.5: the hull is not fully planing (pre-planing hump), Savitsky is "
                         "not reliable here")
        if notes:
            row["validity"] = notes
            warnings += notes
        rows.append(row)
    return {"method": "Savitsky 1964, prismatic planing hull, forces through the centre of gravity",
            "displacement_kg": mass, "chine_beam_m": b, "LCG_m": lcg_m, "deadrise_deg": beta, "speeds": rows,
            "warnings": list(dict.fromkeys(warnings)),
            "note": "friction with the ITTC-57 line + 0.0004 roughness allowance; spray, air and appendage drag "
                    "are not included; compare the running trim with the porpoising limits (Day & Haag) at "
                    "sqrt(CL_beta / 2)"}


# --------------------------------------------------------------------------- #
# Scaling, speed ratios, power
# --------------------------------------------------------------------------- #

def hull_speed(lwl: Any, speed: Any = None) -> dict:
    L = units.q(lwl, "length", "LWL")
    out = {"LWL_m": L, "hull_speed_kn": 1.34 * math.sqrt(L / 0.3048),
           "hull_speed_Fn": 1.34 * KNOT * math.sqrt(1 / 0.3048) / math.sqrt(G),
           "note": "the 'hull speed' (speed-length ratio 1.34, Fn about 0.40) is where the bow wave length equals "
                   "the waterline: heavy displacement hulls need much more power beyond it, light planing or "
                   "slender hulls do not stop there"}
    if speed is not None:
        v = units.q(speed, "velocity", "speed")
        out.update({"speed_kn": v / KNOT, "Fn": v / math.sqrt(G * L), "speed_length_ratio": (v / KNOT) /
                    math.sqrt(L / 0.3048), "Fn_volume_note": "for planing craft also give the volume Froude number"})
    return out


def froude_scale(scale: float, model_speed: Any = None, ship_speed: Any = None, model_length: Any = None,
                 model_resistance: Any = None, model_wetted_surface: Any = None, model_water: str = "fresh",
                 ship_water: str = "sea") -> dict:
    """Froude scaling (same Fn) with the ITTC-57 friction correction (Froude's method)."""
    lam = float(scale)
    if lam <= 1:
        raise NavalError("scale = ship / model length ratio (> 1)")
    if model_speed is not None:
        vm = units.q(model_speed, "velocity", "model speed")
        vs = vm * math.sqrt(lam)
    elif ship_speed is not None:
        vs = units.q(ship_speed, "velocity", "ship speed")
        vm = vs / math.sqrt(lam)
    else:
        raise NavalError("give model_speed or ship_speed")
    rho_m = 1000.0 if str(model_water).startswith("fresh") else 1025.0
    rho_s = 1000.0 if str(ship_water).startswith("fresh") else 1025.0
    out = {"scale": lam, "model_speed_m_s": vm, "ship_speed_m_s": vs, "ship_speed_kn": vs / KNOT,
           "factors": {"length": lam, "speed": math.sqrt(lam), "time": math.sqrt(lam), "area": lam ** 2,
                       "volume": lam ** 3, "force (same water)": lam ** 3, "power (same water)": lam ** 3.5},
           "note": "Froude scaling keeps wave-making similar; viscous effects do not scale (Reynolds differs), "
                   "hence the friction correction"}
    if model_resistance is not None:
        if model_length is None or model_wetted_surface is None:
            raise NavalError("the extrapolation needs model_length and model_wetted_surface")
        Lm = units.q(model_length, "length", "model length")
        Sm = units.q(model_wetted_surface, "area", "model wetted surface")
        Rm = units.q(model_resistance, "force", "model resistance")
        nu_m = NU_FRESH_15C if rho_m == 1000.0 else NU_SEA_15C
        nu_s = NU_FRESH_15C if rho_s == 1000.0 else NU_SEA_15C
        ctm = Rm / (0.5 * rho_m * vm ** 2 * Sm)
        cfm, cfs = ittc57(vm * Lm / nu_m), ittc57(vs * Lm * lam / nu_s)
        cts = ctm - cfm + cfs
        Ss = Sm * lam ** 2
        rs = cts * 0.5 * rho_s * vs ** 2 * Ss
        out.update({"CTm": ctm, "CFm": cfm, "CFs": cfs, "CR": ctm - cfm, "CTs": cts, "ship_resistance_kN": rs / 1e3,
                    "ship_PE_kW": rs * vs / 1e3,
                    "method": "Froude's method: the same residuary coefficient CR on model and ship"})
    return out


def power_chain(resistance: Any = None, speed: Any = None, effective_power: Any = None, eta_hull: float = None,
                eta_open_water: float = None, eta_relative_rotative: float = 1.0, eta_shaft: float = 0.97,
                eta_gear: float = 1.0, sea_margin: float = 0.15, engine_margin: float = 0.10,
                propeller_diameter: Any = None, pitch: Any = None, rpm: Any = None, wake_fraction: float = 0.0,
                water: str = "sea") -> dict:
    """PE -> PD = PE / (eta_H eta_O eta_R) -> PB = PD / (eta_S eta_G), with sea and engine margins. The
    efficiencies must come from the designer (Holtrop's propulsion factors, a propeller series, a tank test);
    the actuator-disc ideal efficiency is an upper bound for eta_O."""
    rho = 1000.0 if str(water).startswith("fresh") else 1025.0
    if effective_power is not None:
        pe = units.q(effective_power, "power", "effective power")
        v = units.q(speed, "velocity", "speed") if speed is not None else None
    else:
        if resistance is None or speed is None:
            raise NavalError("give effective_power, or resistance and speed")
        v = units.q(speed, "velocity", "speed")
        pe = units.q(resistance, "force", "resistance") * v
    out: dict[str, Any] = {"PE_kW": pe / 1e3}
    if eta_hull is None or eta_open_water is None:
        out["missing"] = ("give eta_hull (= (1-t)/(1-w)) and eta_open_water from a propeller series or a test; "
                          "no default is assumed")
    else:
        eta_d = eta_hull * eta_open_water * eta_relative_rotative
        if not 0.2 < eta_d < 1.0:
            raise NavalError(f"quasi-propulsive efficiency {eta_d:.3f} is not plausible")
        pd = pe / eta_d
        pb = pd / (eta_shaft * eta_gear)
        out.update({"eta_D": eta_d, "PD_kW": pd / 1e3, "PB_kW": pb / 1e3,
                    "PB_with_margins_kW": pb * (1 + sea_margin) / (1 - engine_margin) / 1e3,
                    "margins": {"sea": sea_margin, "engine (MCR not used)": engine_margin}})
    if propeller_diameter is not None and v is not None:
        D = units.q(propeller_diameter, "length", "propeller diameter")
        va = v * (1 - wake_fraction)
        thrust = pe / v if v else 0.0          # the resistance as thrust (thrust deduction ignored: upper bound)
        ct = thrust / (0.5 * rho * va ** 2 * math.pi * D ** 2 / 4)
        out["actuator_disc"] = {"CT": ct, "ideal_efficiency": 2 / (1 + math.sqrt(1 + ct)),
                                "note": "momentum theory: no real propeller reaches it (typically 70-85 % of it)"}
        if rpm is not None and pitch is not None:
            n = units.q(rpm, "angular_velocity", "rpm") / (2 * math.pi)
            P = units.q(pitch, "length", "pitch")
            out["apparent_slip"] = 1 - v / (P * n)
            out["real_slip"] = 1 - va / (P * n)
            out["advance_ratio_J"] = va / (n * D)
            out["tip_speed_m_s"] = math.pi * D * n
    return out


def crouch(displacement: Any, power: Any = None, speed: Any = None, constant: Any = "average") -> dict:
    mass = units.q(displacement, "mass", "displacement")
    pounds = mass / 0.45359237
    c = CROUCH.get(str(constant).lower()) if not isinstance(constant, (int, float)) else float(constant)
    if c is None:
        raise NavalError(f"constant: a number or one of {', '.join(CROUCH)}")
    out: dict[str, Any] = {"constant_C": c, "method": "Crouch's planing formula V(kn) = C / sqrt(lb / shp) "
                           "(empirical; C 150 average runabouts and cruisers, 190 high-speed, 210 race boats, "
                           "230 hydroplanes)"}
    if power is not None:
        shp = units.q(power, "power", "shaft power") / 745.699872
        out["speed_kn"] = c / math.sqrt(pounds / shp)
    if speed is not None:
        kn = units.q(speed, "velocity", "speed") / KNOT
        out["shaft_power_kW"] = pounds / (c / kn) ** 2 * 745.699872 / 1e3
    if len(out) == 2:
        raise NavalError("give power or speed")
    return out


def electric(power: Any, speed: Any = None, battery_capacity: Any = None, hours: Any = None,
             depth_of_discharge: float = 0.8, efficiency: float = 0.85, solar_area: Any = None,
             panel_efficiency: float = 0.2, sun_hours: float = None, system_voltage: Any = None) -> dict:
    """Electric boat: battery energy for a run, endurance and range at a cruising power, solar yield per day
    (panel area x 1000 W/m² x panel efficiency x peak sun hours)."""
    p = units.q(power, "power", "motor power at cruise")
    if not 0 < depth_of_discharge <= 1 or not 0 < efficiency <= 1:
        raise NavalError("depth_of_discharge and efficiency are fractions (0..1]")
    out: dict[str, Any] = {"cruise_power_kW": p / 1e3, "depth_of_discharge": depth_of_discharge,
                           "drive_efficiency": efficiency}
    v = units.q(speed, "velocity", "speed") if speed is not None else None
    if battery_capacity is not None:
        energy = units.q(battery_capacity, "energy", "battery capacity")
        endurance = energy * depth_of_discharge * efficiency / p
        out["endurance_h"] = endurance / 3600
        if v:
            out["range_nm"] = v * endurance / 1852
            out["range_km"] = v * endurance / 1000
    if hours is not None:
        seconds = units.q(hours, "time", "running time")
        needed = p * seconds / (depth_of_discharge * efficiency)
        out["battery_needed_kWh"] = needed / 3.6e6
        if system_voltage is not None:
            volts = float(units.parse(system_voltage)[0])
            out["battery_needed_Ah"] = needed / 3600 / volts
    if solar_area is not None:
        if sun_hours is None:
            raise NavalError("give sun_hours (peak sun hours per day at the place and season)")
        area = units.q(solar_area, "area", "solar panel area")
        daily = area * 1000 * panel_efficiency * sun_hours * 3600 * 0.85
        out["solar_kWh_per_day"] = daily / 3.6e6
        out["solar_note"] = "1000 W/m² x panel efficiency x peak sun hours, 15 % losses (heat, wiring, MPPT)"
        out["solar_motor_hours_per_day"] = daily * efficiency / p / 3600
    return out


def resistance_curve(rows: Sequence[dict], key: str = "RT_kN") -> tuple[list[float], list[float]]:
    xs = [r["speed_kn"] for r in rows if key in r]
    ys = [r[key] for r in rows if key in r]
    return xs, ys
