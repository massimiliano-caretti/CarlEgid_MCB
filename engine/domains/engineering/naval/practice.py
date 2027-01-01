"""
Seakeeping, ground tackle, tonnage, design categories and the yard / owner sums.

  wave_spectrum     Pierson-Moskowitz or JONSWAP spectrum for Hs and Tp (DNV-RP-C205 form); the check is the
                    zeroth moment m0 = Hs^2 / 16
  encounter         encounter frequency of waves met at a speed and heading: w_e = w - w^2 U cos(mu) / g
  natural_periods   roll (from the radius of gyration, or the IMO weather-criterion formula T = 2 C B / sqrt(GM)),
                    heave and pitch (with the added mass the user gives; without it the period is a lower bound)
  accelerations     accelerations at a point of the vessel from roll, pitch and heave amplitudes and periods
  anchor            catenary of the chain rode: the length that keeps the pull at the anchor horizontal for a
                    load and depth, or the largest horizontal load a given length holds; tension at the bow
  wind_load         wind force 0.5 rho_air Cd A V^2 on the boat at anchor or in a berth (Cd stated)
  tonnage           gross and net tonnage by the International Convention on Tonnage Measurement of Ships 1969
  rcd_category      design categories A-D of the EU Recreational Craft Directive 2013/53/EU
  weights           weight estimate table: total, centre of gravity, design margin
  ownership         yearly cost of ownership from the purchase price and the running costs given
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics import units
from engine.domains.engineering.naval import NavalError

G = 9.80665
RHO_AIR = 1.225
RCD_CATEGORIES = {
    "A": {"wind_beaufort": "may exceed 8", "significant_wave_height_m": "may exceed 4",
          "note": "excluding abnormal conditions such as storms, violent storms, hurricanes, tornadoes"},
    "B": {"wind_beaufort": "up to and including 8", "significant_wave_height_m": "up to and including 4"},
    "C": {"wind_beaufort": "up to and including 6", "significant_wave_height_m": "up to and including 2"},
    "D": {"wind_beaufort": "up to and including 4", "significant_wave_height_m": "up to and including 0.3",
          "note": "occasional waves of 0.5 m maximum height, e.g. from passing vessels"},
}


def wave_spectrum(hs: Any, tp: Any, kind: str = "jonswap", gamma: float = 3.3, points: int = 400) -> dict:
    Hs = units.q(hs, "length", "Hs")
    Tp = units.q(tp, "time", "Tp")
    if Hs <= 0 or Tp <= 0:
        raise NavalError("Hs and Tp must be positive")
    wp = 2 * math.pi / Tp
    w = np.linspace(0.2 * wp, 6 * wp, points)
    s_pm = 5 / 16 * Hs ** 2 * wp ** 4 * w ** -5 * np.exp(-1.25 * (w / wp) ** -4)
    if kind.lower().startswith("pm") or kind.lower().startswith("pierson"):
        s, label, gamma = s_pm, "Pierson-Moskowitz", 1.0
    else:
        if not 1 <= gamma <= 7:
            raise NavalError("JONSWAP gamma between 1 and 7 (3.3 mean North Sea)")
        sigma = np.where(w <= wp, 0.07, 0.09)
        s = (1 - 0.287 * math.log(gamma)) * s_pm * gamma ** np.exp(-0.5 * ((w - wp) / (sigma * wp)) ** 2)
        label = "JONSWAP"
    m0 = float(np.trapezoid(s, w))
    m1 = float(np.trapezoid(s * w, w))
    m2 = float(np.trapezoid(s * w ** 2, w))
    return {"spectrum": label, "Hs_m": Hs, "Tp_s": Tp, "gamma": gamma, "m0": m0,
            "Hm0_from_spectrum_m": 4 * math.sqrt(m0), "T1_mean_s": 2 * math.pi * m0 / m1,
            "Tz_zero_crossing_s": 2 * math.pi * math.sqrt(m0 / m2),
            "check": {"method": "Hm0 = 4 sqrt(m0) equals Hs", "agrees": bool(abs(4 * math.sqrt(m0) - Hs) < 0.03 * Hs)},
            "_w": w, "_s": s}


def encounter(wave_period: Any, speed: Any, heading_deg: float) -> dict:
    """heading 180 = head seas, 0 = following seas (angle between ship course and wave direction of travel)."""
    T = units.q(wave_period, "time", "wave period")
    U = units.q(speed, "velocity", "speed")
    w = 2 * math.pi / T
    we = w - w ** 2 * U * math.cos(math.radians(heading_deg)) / G
    out = {"wave_frequency_rad_s": w, "encounter_frequency_rad_s": we,
           "encounter_period_s": 2 * math.pi / abs(we) if abs(we) > 1e-9 else "infinite (riding the wave)",
           "wavelength_deep_water_m": G * T ** 2 / (2 * math.pi), "wave_celerity_m_s": G * T / (2 * math.pi)}
    if we < 0:
        out["note"] = "negative: the ship overtakes the waves (following seas faster than the waves)"
    return out


def natural_periods(gm: Any, beam: Any = None, displacement: Any = None, radius_of_gyration: Any = None,
                    draft: Any = None, lwl: Any = None, waterplane_area: Any = None, gml: Any = None,
                    heave_added_mass: float | None = None, pitch_radius: Any = None,
                    pitch_added_inertia: float | None = None) -> dict:
    GM = units.q(gm, "length", "GM")
    if GM <= 0:
        raise NavalError("GM must be positive for a roll period")
    out: dict[str, Any] = {}
    if radius_of_gyration is not None:
        k = units.q(radius_of_gyration, "length", "roll radius of gyration")
        out["roll_period_s"] = 2 * math.pi * k / math.sqrt(G * GM)
        out["roll_method"] = "T = 2 pi k / sqrt(g GM), k including added inertia as given"
    if beam is not None and draft is not None and lwl is not None:
        B, d, L = (units.q(v, "length", n) for v, n in ((beam, "beam"), (draft, "draft"), (lwl, "LWL")))
        c = 0.373 + 0.023 * B / d - 0.043 * L / 100
        out["roll_period_imo_s"] = 2 * c * B / math.sqrt(GM)
        out["imo_C"] = c
        out["imo_note"] = "IMO 2008 IS Code weather criterion: T = 2 C B / sqrt(GM), C = 0.373 + 0.023 B/d - " \
                          "0.043 L/100 (ships)"
    if displacement is not None and waterplane_area is not None:
        mass = units.q(displacement, "mass", "displacement")
        awp = units.q(waterplane_area, "area", "waterplane area")
        factor = 1 + (heave_added_mass or 0.0)
        out["heave_period_s"] = 2 * math.pi * math.sqrt(mass * factor / (1025 * G * awp))
        if heave_added_mass is None:
            out["heave_note"] = "no added mass given: this is a LOWER bound (added mass is often 0.5-1.5 times " \
                                "the mass for ship sections; give heave_added_mass from a BEM run or the literature)"
        if gml is not None and pitch_radius is not None:
            k = units.q(pitch_radius, "length", "pitch radius of gyration")
            gl = units.q(gml, "length", "GML")
            factor = 1 + (pitch_added_inertia or 0.0)
            out["pitch_period_s"] = 2 * math.pi * k * math.sqrt(factor / (G * gl))
    if not out:
        raise NavalError("give radius_of_gyration, or beam + draft + lwl, or displacement + waterplane_area")
    return out


def accelerations(point: Sequence[float], roll: Any = None, roll_period: Any = None, pitch: Any = None,
                  pitch_period: Any = None, heave: Any = None, heave_period: Any = None) -> dict:
    """point = [x from the centre of gravity (forward +), y (starboard +), z above the centre of gravity];
    amplitudes are single amplitudes; harmonic motions, peak values, combined both as the sum (conservative) and
    the root sum of squares."""
    x, y, z = (float(v) for v in point)
    vertical, lateral, longitudinal = [], [], []
    if roll is not None and roll_period is not None:
        a = units.q(roll, "angle", "roll amplitude")
        w = 2 * math.pi / units.q(roll_period, "time", "roll period")
        vertical.append(w ** 2 * a * abs(y))
        lateral.append(w ** 2 * a * abs(z) + G * math.sin(a))
    if pitch is not None and pitch_period is not None:
        a = units.q(pitch, "angle", "pitch amplitude")
        w = 2 * math.pi / units.q(pitch_period, "time", "pitch period")
        vertical.append(w ** 2 * a * abs(x))
        longitudinal.append(w ** 2 * a * abs(z) + G * math.sin(a))
    if heave is not None and heave_period is not None:
        h = units.q(heave, "length", "heave amplitude")
        w = 2 * math.pi / units.q(heave_period, "time", "heave period")
        vertical.append(w ** 2 * h)
    if not (vertical or lateral):
        raise NavalError("give at least one motion amplitude with its period")

    def both(values: list[float]) -> dict:
        return {"sum_m_s2": sum(values), "rss_m_s2": math.sqrt(sum(v * v for v in values)),
                "sum_g": sum(values) / G}

    return {"vertical": both(vertical), "lateral_incl_gravity": both(lateral),
            "longitudinal_incl_gravity": both(longitudinal),
            "note": "harmonic peaks; the gravity component of the inclination is included in the lateral and "
                    "longitudinal values. Comfort: ISO 2631 / motion sickness incidence need the spectrum of the "
                    "motion, not only the peaks"}


def anchor(depth: Any, chain_weight: Any, horizontal_load: Any = None, chain_length: Any = None,
           freeboard: Any = 0, steel_density: float = 7850.0, water_density: float = 1025.0) -> dict:
    """All-chain rode as a catenary. depth = water depth + bow roller height when freeboard is not given apart.
    chain_weight per metre in air ('7.9 kg/m' for 12 mm chain): its weight in water is used."""
    h = units.q(depth, "length", "depth") + units.q(freeboard, "length", "bow height")
    w_air = units.q(chain_weight, "linear_density", "chain weight") * G
    w = w_air * (1 - water_density / steel_density)
    out: dict[str, Any] = {"height_m": h, "chain_weight_in_water_N_m": w}
    if horizontal_load is not None:
        H = units.q(horizontal_load, "force", "horizontal load")
        a = H / w
        s = math.sqrt(h * h + 2 * a * h)
        out.update({"minimum_chain_length_m": s, "scope_ratio": s / h,
                    "horizontal_distance_m": a * math.asinh(s / a), "tension_at_bow_kN": (H + w * h) / 1e3,
                    "angle_at_bow_deg": math.degrees(math.atan(s / a)),
                    "check": {"method": "catenary height a (cosh(x/a) - 1) at the bow equals the height",
                              "agrees": bool(abs(a * (math.cosh(math.asinh(s / a)) - 1) - h) < 1e-6 * h)}})
    if chain_length is not None:
        s = units.q(chain_length, "length", "chain length")
        if s <= h:
            raise NavalError("the chain is shorter than the height: the anchor is pulled upward")
        H = w * (s * s - h * h) / (2 * h)
        out.update({"max_horizontal_load_kN": H / 1e3, "tension_at_bow_kN": (H + w * h) / 1e3})
    out["note"] = "static catenary, chain on a flat bottom, anchor holding power not included (check the anchor " \
                  "maker's table); snubber / nylon rodes add elasticity not modelled here"
    return out


def wind_load(area: Any, wind_speed: Any, drag_coefficient: float = 1.0) -> dict:
    A = units.q(area, "area", "projected area")
    V = units.q(wind_speed, "velocity", "wind speed")
    force = 0.5 * RHO_AIR * drag_coefficient * A * V ** 2
    return {"force_kN": force / 1e3, "force_kgf": force / G, "drag_coefficient": drag_coefficient,
            "note": "Cd = 1.0 is a common assumption for the windage of a boat; tables of design loads (e.g. "
                    "ABYC H-40) give the loads the fittings must take"}


def tonnage(total_volume: Any, cargo_volume: Any = None, moulded_depth: Any = None, moulded_draft: Any = None,
            passengers_cabins: int = 0, passengers_other: int = 0) -> dict:
    """ITC 1969: GT = K1 V, K1 = 0.2 + 0.02 log10 V; NT = K2 Vc (4d / 3D)^2 + K3 (N1 + N2 / 10)."""
    V = units.q(total_volume, "volume", "total enclosed volume")
    k1 = 0.2 + 0.02 * math.log10(V)
    gt = k1 * V
    out: dict[str, Any] = {"K1": k1, "GT": math.floor(gt), "GT_exact": gt,
                           "convention": "International Convention on Tonnage Measurement of Ships, 1969"}
    if cargo_volume is not None and moulded_depth is not None and moulded_draft is not None:
        vc = units.q(cargo_volume, "volume", "cargo volume")
        D = units.q(moulded_depth, "length", "moulded depth")
        d = units.q(moulded_draft, "length", "moulded draft")
        k2 = 0.2 + 0.02 * math.log10(vc) if vc > 0 else 0.0
        factor = min(1.0, (4 * d / (3 * D)) ** 2)
        first = max(k2 * vc * factor, 0.25 * gt)
        n1, n2 = int(passengers_cabins), int(passengers_other)
        k3 = 1.25 * (gt + 10000) / 10000
        second = k3 * (n1 + n2 / 10) if n1 + n2 >= 13 else 0.0
        nt = max(first + second, 0.30 * gt)
        out.update({"K2": k2, "K3": k3, "NT": math.floor(nt), "NT_exact": nt,
                    "rules_applied": "(4d/3D)^2 <= 1, K2 Vc (4d/3D)^2 >= 0.25 GT, passengers counted when N1 + N2 "
                                     ">= 13, NT >= 0.30 GT"})
    return out


def rcd_category(category: str = "") -> dict:
    key = str(category or "").strip().upper()
    if key and key not in RCD_CATEGORIES:
        raise NavalError("design category A, B, C or D")
    table = {key: RCD_CATEGORIES[key]} if key else RCD_CATEGORIES
    return {"directive": "Directive 2013/53/EU (Recreational Craft), Annex I", "categories": table,
            "note": "the category is assigned by the builder with the stability (ISO 12217), buoyancy, freeboard "
                    "and structural (ISO 12215) assessments; CE marking needs the conformity assessment module "
                    "the directive requires for the boat's length and category, with a notified body where it "
                    "applies"}


def weights(items: Sequence[dict], margin: float = 0.0) -> dict:
    if not items:
        raise NavalError("give items [{name, mass, lcg?, vcg?, tcg?, group?}]")
    total, mx, my, mz, groups, rows = 0.0, 0.0, 0.0, 0.0, {}, []
    for item in items:
        mass = units.q(item.get("mass"), "mass", f"{item.get('name') or 'item'} mass")
        x = units.q(item.get("lcg", 0), "length", "lcg")
        y = units.q(item.get("tcg", 0), "length", "tcg")
        z = units.q(item.get("vcg", 0), "length", "vcg")
        total, mx, my, mz = total + mass, mx + mass * x, my + mass * y, mz + mass * z
        group = str(item.get("group") or "other")
        groups[group] = groups.get(group, 0.0) + mass
        rows.append({"name": str(item.get("name") or ""), "mass_kg": mass, "group": group})
    if total <= 0:
        raise NavalError("the total mass must be positive")
    return {"items": rows, "total_kg": total, "with_margin_kg": total * (1 + margin), "margin": margin,
            "LCG_m": mx / total, "TCG_m": my / total, "VCG_m": mz / total,
            "by_group_kg": groups,
            "check": {"method": "sum of the groups equals the total",
                      "agrees": bool(abs(sum(groups.values()) - total) < 1e-9 * total)}}


def ownership(purchase_price: float, years: int, depreciation_rate: float = 0.08, mooring_per_year: float = 0.0,
              insurance_rate: float = 0.015, maintenance_rate: float = 0.05, fuel_per_year: float = 0.0,
              other_per_year: float = 0.0) -> dict:
    """Yearly and total cost of ownership; rates are fractions of the purchase price (depreciation declining
    balance). Amounts in the user's currency."""
    if purchase_price <= 0 or years <= 0:
        raise NavalError("purchase_price and years must be positive")
    value = float(purchase_price)
    rows, total = [], 0.0
    for year in range(1, int(years) + 1):
        loss = value * depreciation_rate
        running = (mooring_per_year + insurance_rate * value + maintenance_rate * purchase_price + fuel_per_year
                   + other_per_year)
        value -= loss
        total += loss + running
        rows.append({"year": year, "depreciation": loss, "running": running, "value_end": value})
    return {"years": rows, "total_cost": total, "per_year": total / years, "resale_value": value,
            "note": "the rates are the user's assumptions (typical: depreciation 5-10 %/year, insurance 1-2 % "
                    "of the value, maintenance about 10 % of the price per year for older boats, less for new ones)"}
