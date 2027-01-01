"""
Design of satellites, spacecraft and space stations: system budgets with margins, the communications link budget,
solar arrays and batteries, a single-node thermal balance, attitude-control disturbances and actuator sizing,
CubeSat form factors, life-support consumables, artificial gravity and ballistic re-entry.

Methods and sources: Wertz, Everett & Puschell, "Space Mission Engineering: The New SMAD" (power, thermal, ADCS);
Larson & Wertz, "Space Mission Analysis and Design" 3rd ed. (power-sizing efficiencies, degradation); the ESA margin
philosophy for science assessment studies (ESA SRE-PA/2011.097: equipment maturity margins 5 / 10 / 20 %, system
margin 20 %; ECSS-E-ST-10C system engineering) — every margin is an input with that default and said in the
result; the Cal Poly CubeSat Design Specification rev. 14.1 (1U-3U); NASA "Baseline Values and Assumptions
Document" (BVAD, NASA/TP-2015-218570) for crew metabolic rates (defaults, replace with the mission's values);
Allen & Eggers (NACA TR-1381) and Sutton & Graves (NASA TR R-376) for re-entry. All numbers are computed by code.
"""

from __future__ import annotations

import math
from typing import Any

from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics.bodies import AU, BODIES, DAY, G0, SOLAR_CONSTANT
from engine.domains.engineering.astronautics.orbits import _eclipse, density
from engine.domains.engineering.astronautics.quantities import deg, qty

BOLTZMANN_DB = -228.6                # 10·log10(k), dBW/(K·Hz)
STEFAN_BOLTZMANN = 5.670374419e-8    # W/(m²·K⁴), CODATA (exact)
LIGHT_SPEED = 299_792_458.0
EARTH_IR = 237.0                     # W/m², mean outgoing long-wave radiation (SMAD)
ALBEDO = 0.30                        # mean Earth albedo (SMAD)
MATURITY_MARGINS = {"off_the_shelf": 0.05, "existing": 0.05, "modified": 0.10, "new": 0.20, "new_design": 0.20,
                    "to_be_developed": 0.20}
MARGIN_SOURCE = ("margins: equipment maturity 5 % (off the shelf) / 10 % (modified) / 20 % (new), system margin "
                 "20 % — ESA margin philosophy (SRE-PA/2011.097), ECSS-E-ST-10C practice; NASA / AIAA S-120 use "
                 "similar growth allowances: use the project's own policy when it has one")


def _minutes(value: Any, name: str) -> float:
    """Seconds from a duration: a bare number is in MINUTES here (eclipse and daylight times)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return qty(f"{float(value)!r} min", "time", name)
    return qty(value, "time", name)


def _margin(value: Any) -> float:
    if value is None or value == "":
        return MATURITY_MARGINS["new"]
    if isinstance(value, (int, float)):
        return float(value) / 100 if value > 1 else float(value)
    text = str(value).strip().lower()
    if text.endswith("%"):
        return float(text[:-1].strip().replace(",", ".")) / 100
    text = text.replace(" ", "_").replace("-", "_")
    if text in MATURITY_MARGINS:
        return MATURITY_MARGINS[text]
    raise AstronauticsError(f"maturity {value!r}: one of off_the_shelf, modified, new, or a percentage")


def budget(items: list[dict], kind: str = "mass", unit: str = "", system_margin: Any = 0.20,
           limit: Any = None, name: str = "") -> dict:
    """
    A system budget (mass, power, data, cost, pointing...): items [{name, value, quantity?, maturity
    (off_the_shelf | modified | new | '15 %'), subsystem?}], maturity margins per item, then the system margin,
    compared with the limit (launcher capacity, array power, downlink volume...).
    """
    if not items:
        raise AstronauticsError("give items [{name, value, maturity?, quantity?, subsystem?}]")
    known = {"mass": ("mass", "kg", 1.0), "power": ("power", "W", 1.0)}
    rows, subsystems = [], {}
    total_basic = total_with = 0.0
    for k, item in enumerate(items, 1):
        label = str(item.get("name") or f"item {k}")
        if kind in known:
            value = qty(item.get("value"), known[kind][0], label) / known[kind][2]
        else:
            value = float(str(item.get("value")).split()[0])
        count = float(item.get("quantity") or 1)
        margin = _margin(item.get("maturity", item.get("margin")))
        basic = value * count
        rows.append({"name": label, "subsystem": str(item.get("subsystem") or ""), "unit_value": value,
                     "quantity": count, "basic": basic, "margin_pct": margin * 100, "with_margin": basic * (1 + margin)})
        sub = subsystems.setdefault(str(item.get("subsystem") or "other"), {"basic": 0.0, "with_margin": 0.0})
        sub["basic"] += basic
        sub["with_margin"] += basic * (1 + margin)
        total_basic += basic
        total_with += basic * (1 + margin)
    sys_margin = _margin(system_margin)
    total = total_with * (1 + sys_margin)
    shown_unit = known[kind][1] if kind in known else unit
    data = {"budget": name or kind, "unit": shown_unit, "items": rows, "subsystems": subsystems,
            "total_basic": total_basic, "total_with_maturity_margins": total_with,
            "system_margin_pct": sys_margin * 100, "total_with_system_margin": total,
            "overall_margin_pct": (total / total_basic - 1) * 100 if total_basic else 0.0, "margins": MARGIN_SOURCE,
            "check": {"method": "sum of the subsystem totals", "total_with_maturity_margins":
                      sum(s["with_margin"] for s in subsystems.values()),
                      "agrees": math.isclose(sum(s["with_margin"] for s in subsystems.values()), total_with,
                                             rel_tol=1e-9)}}
    if limit is not None:
        cap = qty(limit, known[kind][0], "limit") if kind in known else float(str(limit).split()[0])
        data["limit"] = cap
        data["remaining"] = cap - total
        if total > cap:
            data["warnings"] = [f"the {kind} budget EXCEEDS the limit by {total - cap:.4g} {shown_unit} with "
                                "margins: redesign or descope"]
    return data


def delta_v_budget(maneuvers: list[dict], dry_mass: Any, isp: Any, system_margin: Any = 0.05,
                   residuals: Any = 0.02) -> dict:
    """Δv budget of a mission: manoeuvres [{name, dv, margin?}] in order, then the propellant (rocket equation)."""
    if not maneuvers:
        raise AstronauticsError("give maneuvers [{name, dv, margin?}]")
    dry = qty(dry_mass, "mass", "dry_mass")
    ve = qty(isp, "time", "isp") * G0
    rows, total = [], 0.0
    for k, man in enumerate(maneuvers, 1):
        label = str(man.get("name") or f"manoeuvre {k}")
        dv = qty(man.get("dv"), "velocity_m", label)
        margin = _margin(man.get("margin", 0.05))
        rows.append({"name": label, "dv_m_s": dv, "margin_pct": margin * 100, "dv_with_margin_m_s": dv * (1 + margin)})
        total += dv * (1 + margin)
    sys_margin = _margin(system_margin)
    total_all = total * (1 + sys_margin)
    # propellant backwards from the end of the mission (the last burn pushes the dry mass only)
    mass = dry
    for row in reversed(rows):
        before = mass * math.exp(row["dv_with_margin_m_s"] * (1 + sys_margin) / ve)
        row["propellant_kg"] = before - mass
        mass = before
    used = mass - dry
    reserve = used * _margin(residuals)
    return {"maneuvers": rows, "dv_total_with_margins_m_s": total_all, "system_margin_pct": sys_margin * 100,
            "propellant_kg": used, "residuals_kg": reserve, "propellant_loaded_kg": used + reserve,
            "wet_mass_kg": dry + used + reserve, "margins": MARGIN_SOURCE + "; Δv margins 5 % per manoeuvre "
            "by default (deterministic burns), residuals 2 % of the propellant",
            "check": {"method": "single rocket equation on the total Δv", "propellant_kg":
                      dry * (math.exp(total_all / ve) - 1), "agrees": math.isclose(dry * (math.exp(total_all / ve) - 1),
                                                                                  used, rel_tol=1e-6)}}


def antenna_gain(diameter: float, frequency: float, efficiency: float = 0.55) -> float:
    """Parabolic antenna gain in dBi."""
    wavelength = LIGHT_SPEED / frequency
    return 10 * math.log10(efficiency * (math.pi * diameter / wavelength) ** 2)


def link_budget(frequency: Any, data_rate: Any, tx_power: Any, distance: Any = None, altitude: Any = None,
                elevation: Any = 10.0, tx_gain_dbi: float | None = None, tx_antenna_diameter: Any = None,
                rx_gain_dbi: float | None = None, rx_antenna_diameter: Any = None, antenna_efficiency: float = 0.55,
                system_noise_temperature: Any = None, rx_g_over_t_db: float | None = None, tx_losses_db: float = 1.0,
                rx_losses_db: float = 1.0, atmospheric_loss_db: float = 0.5, pointing_loss_db: float = 0.5,
                polarization_loss_db: float = 0.2, required_eb_n0_db: float = 9.6, implementation_loss_db: float = 1.0,
                body: str = "earth") -> dict:
    """
    Communications link budget: EIRP, free-space loss, received C/N0, Eb/N0 and the margin over the required
    Eb/N0 (default 9.6 dB = BPSK uncoded at BER 1e-5). Distance directly, or the slant range from the altitude
    and the minimum elevation.
    """
    f = qty(frequency, "radio_frequency", "frequency")
    rate = qty(data_rate, "data_rate", "data_rate")
    p = qty(tx_power, "power", "tx_power")
    if distance is not None:
        d = qty(distance, "length", "distance")
    elif altitude is not None:
        from engine.domains.engineering.astronautics.bodies import body as find_body
        planet = find_body(body)
        r = planet.radius + qty(altitude, "length", "altitude")
        eps = deg(elevation, "elevation")
        d = math.sqrt(r * r - (planet.radius * math.cos(eps)) ** 2) - planet.radius * math.sin(eps)
    else:
        raise AstronauticsError("give distance, or altitude and elevation")
    gt = (float(tx_gain_dbi) if tx_gain_dbi is not None else
          antenna_gain(qty(tx_antenna_diameter, "length_m", "tx_antenna_diameter"), f, float(antenna_efficiency))
          if tx_antenna_diameter is not None else 0.0)
    gr = (float(rx_gain_dbi) if rx_gain_dbi is not None else
          antenna_gain(qty(rx_antenna_diameter, "length_m", "rx_antenna_diameter"), f, float(antenna_efficiency))
          if rx_antenna_diameter is not None else 0.0)
    eirp = 10 * math.log10(p) + gt - float(tx_losses_db)
    wavelength = LIGHT_SPEED / f
    fspl = 20 * math.log10(4 * math.pi * d / wavelength)
    path = fspl + float(atmospheric_loss_db) + float(pointing_loss_db) + float(polarization_loss_db)
    if rx_g_over_t_db is not None:
        g_over_t = float(rx_g_over_t_db)
        ts = None
    else:
        ts = qty(system_noise_temperature, "temperature", "system_noise_temperature") \
            if system_noise_temperature is not None else 500.0
        g_over_t = gr - float(rx_losses_db) - 10 * math.log10(ts)
    c_n0 = eirp - path + g_over_t - BOLTZMANN_DB
    eb_n0 = c_n0 - 10 * math.log10(rate)
    margin = eb_n0 - float(required_eb_n0_db) - float(implementation_loss_db)
    received = eirp - path + gr - float(rx_losses_db)
    data = {"distance_km": d / 1e3, "wavelength_m": wavelength, "eirp_dBW": eirp, "tx_gain_dBi": gt,
            "rx_gain_dBi": gr, "free_space_loss_dB": fspl, "total_path_loss_dB": path, "g_over_t_dB_K": g_over_t,
            "received_power_dBW": received, "c_over_n0_dBHz": c_n0, "eb_over_n0_dB": eb_n0,
            "required_eb_over_n0_dB": float(required_eb_n0_db), "margin_dB": margin,
            "max_data_rate_at_3dB_margin_bps": rate * 10 ** ((margin - 3) / 10),
            "check": {"method": "FSPL = 92.45 + 20 log f(GHz) + 20 log d(km)",
                      "free_space_loss_dB": 92.45 + 20 * math.log10(f / 1e9) + 20 * math.log10(d / 1e3),
                      "agrees": abs(92.45 + 20 * math.log10(f / 1e9) + 20 * math.log10(d / 1e3) - fspl) < 0.01}}
    if ts is not None and system_noise_temperature is None:
        data["note"] = "system noise temperature not given: 500 K assumed"
    if margin < 3:
        data["warnings"] = [f"link margin {margin:.1f} dB is below the usual 3 dB minimum"]
    return data


def solar_array(daylight_load: Any, eclipse_load: Any = None, altitude: Any = None, daylight_min: Any = None,
                eclipse_min: Any = None, cell_efficiency: float = 0.30, inherent_degradation: float = 0.77,
                degradation_per_year: float = 0.0275, years: float = 5.0, sun_angle: Any = 0.0,
                regulation: str = "direct", distance_au: float = 1.0, specific_power: Any = None,
                beta: Any = 0.0) -> dict:
    """
    Solar array sizing (SMAD method): power to collect in daylight for the daylight load and to recharge the
    battery for the eclipse load, BOL / EOL power per m², array area (and mass if specific_power W/kg is given).
    Defaults: triple-junction GaAs (30 %, 2.75 %/year); regulation direct (X 0.65 / 0.85) or ppt (0.60 / 0.80).
    """
    pd = qty(daylight_load, "power", "daylight_load")
    pe = qty(eclipse_load, "power", "eclipse_load") if eclipse_load is not None else pd
    if daylight_min is None or eclipse_min is None:
        if altitude is None:
            raise AstronauticsError("give altitude (Earth, circular) or daylight_min and eclipse_min")
        ecl = _eclipse(BODIES["earth"], BODIES["earth"].radius + qty(altitude, "length", "altitude"),
                       deg(beta, "beta"))
        td, te = ecl["sunlit_min"] * 60, ecl["eclipse_min"] * 60
    else:
        td, te = _minutes(daylight_min, "daylight_min"), _minutes(eclipse_min, "eclipse_min")
    xe, xd = (0.65, 0.85) if str(regulation).lower().startswith("direct") else (0.60, 0.80)
    p_sa = (pe * te / xe + pd * td / xd) / td
    flux = SOLAR_CONSTANT / float(distance_au) ** 2
    p0 = flux * float(cell_efficiency)
    theta = deg(sun_angle, "sun_angle")
    p_bol = p0 * float(inherent_degradation) * math.cos(theta)
    life = (1 - float(degradation_per_year)) ** float(years)
    p_eol = p_bol * life
    area = p_sa / p_eol
    data = {"array_power_required_W": p_sa, "daylight_s": td, "eclipse_s": te, "bol_W_m2": p_bol, "eol_W_m2": p_eol,
            "lifetime_degradation": life, "array_area_m2": area, "bol_power_W": p_bol * area,
            "path_efficiencies": {"eclipse": xe, "daylight": xd},
            "method": "SMAD solar-array sizing (Larson & Wertz ch. 11): inherent degradation 0.77, GaAs 2.75 %/year, "
                      "Si 3.75 %/year by default",
            "check": {"method": "energy over one orbit", "collected_Wh": p_sa * td / 3600,
                      "needed_Wh": (pe * te / xe + pd * td / xd) / 3600,
                      "agrees": math.isclose(p_sa * td, pe * te / xe + pd * td / xd, rel_tol=1e-9)}}
    if specific_power is not None:
        data["array_mass_kg"] = p_sa / qty(specific_power, "specific_power", "specific_power")
    return data


def battery(eclipse_load: Any, eclipse_min: Any = None, altitude: Any = None, depth_of_discharge: float = 0.3,
            efficiency: float = 0.9, bus_voltage: Any = 28.0, years: float = 5.0, specific_energy: Any = None,
            beta: Any = 0.0) -> dict:
    """Battery capacity for the longest eclipse, with depth of discharge and transfer efficiency (Li-ion)."""
    pe = qty(eclipse_load, "power", "eclipse_load")
    if eclipse_min is not None:
        te = _minutes(eclipse_min, "eclipse_min")
        period = None
    elif altitude is not None:
        ecl = _eclipse(BODIES["earth"], BODIES["earth"].radius + qty(altitude, "length", "altitude"),
                       deg(beta, "beta"))
        te, period = ecl["eclipse_min"] * 60, (ecl["eclipse_min"] + ecl["sunlit_min"]) * 60
    else:
        raise AstronauticsError("give eclipse_min or altitude")
    dod = float(depth_of_discharge)
    if not 0 < dod <= 1:
        raise AstronauticsError("depth_of_discharge is a fraction (0..1)")
    energy = pe * te / 3600
    capacity = energy / (dod * float(efficiency))
    volts = float(str(bus_voltage).split()[0])
    data = {"eclipse_energy_Wh": energy, "capacity_Wh": capacity, "capacity_Ah": capacity / volts,
            "depth_of_discharge": dod, "method": "C = P·t / (DoD·η) (SMAD)"}
    if period:
        cycles = float(years) * 365.25 * DAY / period
        data["charge_cycles"] = cycles
        if cycles > 20000 and dod > 0.4:
            data["warnings"] = [f"{cycles:.0f} LEO cycles at {dod:.0%} depth of discharge: Li-ion cells usually "
                                "need 20-30 % DoD for this many cycles (check the cell's cycle-life data)"]
    if specific_energy is not None:
        data["battery_mass_kg"] = capacity * 3600 / qty(specific_energy, "energy_density", "specific_energy")
    return data


def thermal_balance(area: Any, absorptivity: float, emissivity: float, internal_power: Any = 0,
                    sun_area: Any = None, earth_area: Any = None, altitude: Any = None, albedo: float = ALBEDO,
                    earth_ir: float = EARTH_IR, distance_au: float = 1.0) -> dict:
    """
    Single-node equilibrium temperature, hot case (Sun + albedo + Earth IR + internal) and cold case (eclipse:
    Earth IR + internal). area = radiating area; sun_area / earth_area = projected areas facing the Sun / Earth.
    """
    a_rad = qty(area, "area", "area")
    a_sun = qty(sun_area, "area", "sun_area") if sun_area is not None else a_rad / 4
    a_earth = qty(earth_area, "area", "earth_area") if earth_area is not None else a_rad / 4
    q_int = qty(internal_power, "power", "internal_power")
    alpha, eps = float(absorptivity), float(emissivity)
    flux = SOLAR_CONSTANT / float(distance_au) ** 2
    view = 0.0
    if altitude is not None:
        earth = BODIES["earth"]
        h = qty(altitude, "length", "altitude")
        view = (earth.radius / (earth.radius + h)) ** 2          # flat plate facing nadir, simple view factor
    q_sun = alpha * flux * a_sun
    q_alb = alpha * flux * float(albedo) * view * a_earth
    q_ir = eps * float(earth_ir) * view * a_earth
    hot = ((q_sun + q_alb + q_ir + q_int) / (eps * STEFAN_BOLTZMANN * a_rad)) ** 0.25
    cold = ((q_ir + q_int) / (eps * STEFAN_BOLTZMANN * a_rad)) ** 0.25 if q_ir + q_int > 0 else 0.0
    residual = q_sun + q_alb + q_ir + q_int - eps * STEFAN_BOLTZMANN * a_rad * hot ** 4
    data = {"hot_case_C": hot - 273.15, "cold_case_C": cold - 273.15, "hot_case_K": hot, "cold_case_K": cold,
            "absorbed_W": {"sun": q_sun, "albedo": q_alb, "earth_ir": q_ir, "internal": q_int},
            "alpha_over_epsilon": alpha / eps, "view_factor_earth": view,
            "method": "single isothermal node, steady state (SMAD ch. 11); real designs need a multi-node model "
                      "(e.g. ESATAN-TMS, Thermal Desktop, or a lumped network in run_python)",
            "check": {"method": "energy balance residual at the hot temperature", "residual_W": residual,
                      "agrees": abs(residual) < 1e-6 * max(1.0, q_sun + q_int)}}
    if hot - 273.15 > 60 or cold - 273.15 < -40:
        data["warnings"] = ["outside the typical -20..+50 °C operating range of electronics: change the coatings "
                            "(α/ε), add radiators or heaters"]
    return data


def adcs(altitude: Any, inertia: list, max_deviation: Any = 1.0, area: Any = 1.0, cp_cg_offset: Any = "0.1 m",
         reflectivity: float = 0.6, residual_dipole: float = 1.0, cd: float = 2.2, slew_angle: Any = None,
         slew_time: Any = None, margin: float = 2.0) -> dict:
    """
    Attitude control: worst-case disturbance torques (gravity gradient, solar pressure, aerodynamic, magnetic) for
    an Earth orbit, reaction-wheel momentum per orbit, magnetorquer dipole, slew torque (SMAD ch. 19 method).
    inertia [Ix, Iy, Iz] in kg·m²; residual_dipole in A·m².
    """
    earth = BODIES["earth"]
    r = earth.radius + qty(altitude, "length", "altitude")
    ix, iy, iz = (float(str(v).split()[0]) for v in inertia)
    theta = deg(max_deviation, "max_deviation")
    a_s = qty(area, "area", "area")
    arm = qty(cp_cg_offset, "length_m", "cp_cg_offset")
    t_gg = 3 * earth.gm / (2 * r ** 3) * abs(max(ix, iy, iz) - min(ix, iy, iz)) * abs(math.sin(2 * theta))
    t_sp = SOLAR_CONSTANT / LIGHT_SPEED * a_s * (1 + float(reflectivity)) * arm
    v = math.sqrt(earth.gm / r)
    t_aero = 0.5 * density(r - earth.radius) * float(cd) * a_s * v * v * arm
    b_field = 2 * 7.8e15 / r ** 3                 # T, polar dipole field (Earth dipole moment 7.8e15 T·m³)
    t_mag = float(residual_dipole) * b_field
    worst = max(t_gg, t_sp, t_aero, t_mag)
    period = 2 * math.pi * math.sqrt(r ** 3 / earth.gm)
    momentum = worst * period / 4 * 0.707
    data = {"torques_Nm": {"gravity_gradient": t_gg, "solar_pressure": t_sp, "aerodynamic": t_aero,
                           "magnetic": t_mag}, "worst_disturbance_Nm": worst,
            "wheel_momentum_per_orbit_Nms": momentum, "wheel_momentum_with_margin_Nms": momentum * float(margin),
            "magnetorquer_dipole_Am2": worst / (b_field / 2) * float(margin),
            "magnetic_field_T": {"polar": b_field, "equatorial": b_field / 2},
            "method": "SMAD worst-case disturbance torques; Earth dipole field; margin factor %g" % float(margin)}
    if slew_angle is not None and slew_time is not None:
        angle = deg(slew_angle, "slew_angle")
        t = qty(slew_time, "time", "slew_time")
        data["slew_torque_Nm"] = 4 * angle * max(ix, iy, iz) / t ** 2
    return data


CUBESAT = {   # Cal Poly CubeSat Design Specification rev. 14.1 (envelope without rails' extra; mass maximum)
    "1U": {"size_mm": [100.0, 100.0, 113.5], "max_mass_kg": 2.00},
    "1.5U": {"size_mm": [100.0, 100.0, 170.2], "max_mass_kg": 3.00},
    "2U": {"size_mm": [100.0, 100.0, 227.0], "max_mass_kg": 4.00},
    "3U": {"size_mm": [100.0, 100.0, 340.5], "max_mass_kg": 6.00},
    "6U": {"size_mm": [100.0, 226.3, 366.0], "max_mass_kg": None},
    "12U": {"size_mm": [226.3, 226.3, 366.0], "max_mass_kg": None},
}


def cubesat(units: str = "3U", mass: Any = None) -> dict:
    """Envelope and mass limit of a CubeSat form factor, and whether a mass fits."""
    key = str(units).upper().replace(" ", "")
    if not key.endswith("U"):
        key += "U"
    if key not in CUBESAT:
        raise AstronauticsError(f"form factor one of {', '.join(CUBESAT)}")
    spec = CUBESAT[key]
    data = {"form_factor": key, **spec, "source": "CubeSat Design Specification rev. 14.1 (Cal Poly) for 1U-3U; "
            "6U / 12U envelopes from the common dispensers"}
    if spec["max_mass_kg"] is None:
        data["note"] = ("mass limit set by the deployer's interface control document (commonly 12-14 kg for 6U, "
                        "about 24 kg for 12U): check the chosen dispenser")
    if mass is not None:
        m = qty(mass, "mass", "mass")
        data["mass_kg"] = m
        if spec["max_mass_kg"] is not None:
            data["fits"] = m <= spec["max_mass_kg"]
            if m > spec["max_mass_kg"]:
                data["warnings"] = [f"{m:g} kg exceeds the {key} limit of {spec['max_mass_kg']} kg"]
    return data


# NASA BVAD (NASA/TP-2015-218570) nominal crew values per crew-member-day: planning defaults, replace with the
# mission's own values
CREW_RATES = {"oxygen_kg": 0.82, "co2_kg": 1.04, "drinking_and_food_water_kg": 2.5, "hygiene_water_kg": 0.4,
              "food_kg": 1.8}


def life_support(crew: int, days: float, water_recovery: float = 0.0, oxygen_from_water: bool = False,
                 rates: dict | None = None) -> dict:
    """ECLSS consumables of a crewed mission: oxygen, water, food, CO2 to remove; with water recovery and
    electrolysis (oxygen from recovered water) the resupply drops."""
    n, d = int(crew), float(days)
    if n <= 0 or d <= 0:
        raise AstronauticsError("crew and days must be positive")
    per_day = {**CREW_RATES, **{k: float(v) for k, v in (rates or {}).items() if k in CREW_RATES}}
    crew_days = n * d
    water_use = (per_day["drinking_and_food_water_kg"] + per_day["hygiene_water_kg"]) * crew_days
    recovery = max(0.0, min(0.99, float(water_recovery)))
    water_supply = water_use * (1 - recovery)
    oxygen = per_day["oxygen_kg"] * crew_days
    electrolysis_water = oxygen * 18.015 / 15.999 if oxygen_from_water else 0.0
    data = {"crew_days": crew_days, "oxygen_kg": oxygen, "co2_to_remove_kg": per_day["co2_kg"] * crew_days,
            "water_used_kg": water_use, "water_to_supply_kg": water_supply + electrolysis_water,
            "food_kg": per_day["food_kg"] * crew_days,
            "oxygen_to_supply_kg": 0.0 if oxygen_from_water else oxygen,
            "total_resupply_kg": water_supply + electrolysis_water + per_day["food_kg"] * crew_days +
            (0.0 if oxygen_from_water else oxygen),
            "rates_per_crew_day": per_day, "source": "NASA BVAD (NASA/TP-2015-218570) nominal rates as defaults; "
            "tanks, spares, packaging and contingency are NOT included",
            "note": "ISS water recovery reached ~98 % (2023); the CO2 can be reduced to water (Sabatier) to "
                    "close the oxygen loop further"}
    return data


def artificial_gravity(g_level: float = 1.0, radius: Any = None, rpm: float | None = None,
                       height: Any = "1.8 m", walking_speed: Any = "1 m/s") -> dict:
    """Rotating habitat: radius or spin rate for a gravity level, gradient head-to-foot, Coriolis ratio."""
    g = float(g_level) * G0
    if radius is not None:
        r = qty(radius, "length_m", "radius")
        omega = math.sqrt(g / r)
    elif rpm is not None:
        omega = float(rpm) * 2 * math.pi / 60
        r = g / omega ** 2
    else:
        raise AstronauticsError("give radius or rpm")
    h = qty(height, "length_m", "height")
    walk = qty(walking_speed, "velocity_m", "walking_speed")
    spin = omega * 60 / (2 * math.pi)
    data = {"radius_m": r, "rpm": spin, "rim_speed_m_s": omega * r, "gravity_at_rim_g": omega ** 2 * r / G0,
            "gravity_at_head_g": omega ** 2 * max(r - h, 0) / G0, "gradient_head_to_foot_pct": min(h / r, 1) * 100,
            "coriolis_walking_ratio": 2 * omega * walk / g,
            "comfort": "guidelines (Hall 1997, Clément & Bukley 2007): up to ~2 rpm comfortable, ~4 rpm with "
                       "adaptation, above ~6 rpm motion sickness for most people; gradient below ~15 %"}
    warnings = []
    if spin > 4:
        warnings.append(f"{spin:.1f} rpm is above the ~4 rpm the literature considers adaptable")
    if h / r > 0.15:
        warnings.append("head-to-foot gravity gradient above 15 %")
    data["warnings"] = warnings
    return data


def reentry(entry_speed: Any, entry_angle: Any, mass: Any = None, area: Any = None, cd: float = 1.3,
            ballistic_coefficient: float | None = None, nose_radius: Any = "1 m", entry_altitude: Any = 120,
            step: float = 0.05) -> dict:
    """
    Ballistic re-entry into the Earth's atmosphere (no lift, non-rotating spherical Earth, exponential
    atmosphere): peak deceleration and its altitude, peak stagnation heat flux (Sutton-Graves), integrated heat
    load, speed when reaching 30 km. Checked by a half-step run; Allen-Eggers' analytic peak deceleration is given
    as a reference for steep entries (20° or more), where it applies.
    """
    earth = BODIES["earth"]
    v0 = qty(entry_speed, "velocity", "entry_speed")
    angle = abs(deg(entry_angle, "entry_angle"))
    if ballistic_coefficient is not None:
        beta = float(ballistic_coefficient)
    else:
        if mass is None or area is None:
            raise AstronauticsError("give mass and area (and cd) or ballistic_coefficient m/(Cd·A) in kg/m²")
        beta = qty(mass, "mass", "mass") / (float(cd) * qty(area, "area", "area"))
    rn = qty(nose_radius, "length_m", "nose_radius")
    h0 = qty(entry_altitude, "length", "entry_altitude")
    k_sg = 1.7415e-4                    # Sutton-Graves constant for air, kg^0.5/m (SI)

    def fly(dt: float) -> dict:
        v, gamma, h = v0, -angle, h0
        t = heat = peak_g = peak_q = peak_g_alt = peak_q_alt = 0.0
        speed_30 = None
        skipped = False
        track: list[dict] = []
        while h > 0 and t < 3600:
            r = earth.radius + h
            g = earth.gm / r ** 2
            rho = density(h)
            decel = rho * v * v / (2 * beta)
            q = k_sg * math.sqrt(rho / rn) * v ** 3
            if decel / G0 > peak_g:
                peak_g, peak_g_alt = decel / G0, h
            if q > peak_q:
                peak_q, peak_q_alt = q, h
            heat += q * dt
            dgamma = -(g / v - v / r) * math.cos(gamma) if v > 1 else 0.0
            v += (-decel - g * math.sin(gamma)) * dt
            gamma += dgamma * dt
            h += v * math.sin(gamma) * dt
            t += dt
            if speed_30 is None and h <= 30e3:
                speed_30 = v
            if not track or t - track[-1]["t_s"] >= 2:
                track.append({"t_s": t, "altitude_km": h / 1e3, "speed_km_s": v / 1e3,
                              "deceleration_g": decel / G0, "heat_flux_kW_m2": q / 1e3})
            if v < 50:
                break
            if h > h0 + 1e3 and gamma > 0:
                skipped = True
                break
        return {"skipped": skipped, "peak_g": peak_g, "peak_g_alt": peak_g_alt, "peak_q": peak_q, "peak_q_alt": peak_q_alt,
                "heat": heat, "speed_30": speed_30, "t": t, "track": track}

    run = fly(float(step))
    finer = fly(float(step) / 2)
    data = {"peak_deceleration_g": run["peak_g"], "peak_deceleration_altitude_km": run["peak_g_alt"] / 1e3,
            "peak_heat_flux_MW_m2": run["peak_q"] / 1e6, "peak_heat_flux_altitude_km": run["peak_q_alt"] / 1e3,
            "heat_load_MJ_m2": run["heat"] / 1e6, "speed_at_30_km_m_s": run["speed_30"],
            "ballistic_coefficient_kg_m2": beta, "flight_time_s": run["t"],
            "track_sample": run["track"][:: max(1, len(run["track"]) // 30)], "_track": run["track"],
            "method": "ballistic entry (no lift), exponential atmosphere, Sutton-Graves stagnation heating (convective "
                      "only: radiative heating matters above ~10 km/s)",
            "check": {"method": "same entry with half the time step", "peak_g": finer["peak_g"],
                      "agrees": math.isclose(finer["peak_g"], run["peak_g"], rel_tol=0.01)}}
    if math.degrees(angle) >= 20:
        data["allen_eggers_peak_g"] = v0 * v0 * math.sin(angle) / (2 * math.e * 7200) / G0
        data["allen_eggers_note"] = "analytic steep-entry approximation (gravity neglected), for comparison"
    if run["skipped"]:
        data["warnings"] = ["the vehicle SKIPS OUT of the atmosphere (entry too shallow for this speed): the "
                            "peaks above are of the first pass only; steepen the entry"]
    if run["peak_g"] > 12:
        data.setdefault("warnings", []).append(f"peak deceleration {run['peak_g']:.0f} g: above what a crew tolerates (~10-12 g "
                            "briefly, eyeballs-in); use a shallower entry or lift")
    return data


def solar_flux(distance: Any) -> dict:
    d = qty(distance, "length", "distance") / AU
    return {"distance_AU": d, "flux_W_m2": SOLAR_CONSTANT / d ** 2, "fraction_of_earth": 1 / d ** 2}

