"""
Power plants and generation economics: levelised cost of electricity (discounted costs over discounted energy),
capacity factor, thermal plants (efficiency, heat rate, fuel and CO2 per MWh with the IPCC 2006 default emission
factors), combined cycles, cogeneration and its primary energy saving (Directive 2012/27/EU, Annex II), hydro
plants, wind turbines (power, Betz limit, wind shear, annual energy from a Weibull distribution and a power curve),
merit-order dispatch with the clearing price, nuclear fuel basics.

Money is a plain number in the user's currency (the tool never converts currencies). Checks: the LCOE with the
capital recovery factor when costs and energy are constant; heat rate × efficiency = 3600 kJ/kWh; the combined cycle
energy flows; the Weibull mean recomputed numerically; the dispatched power equal to the demand.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.electrical import ElectricalError
from engine.domains.engineering.electrical.units import q, q_opt

G = 9.80665
RHO_WATER = 1000.0
BETZ = 16 / 27
MEV = 1.602176634e-13            # J
U = 1.66053906660e-27            # kg

# IPCC 2006 Guidelines, Vol. 2, Table 1.4: default CO2 emission factors for combustion, kg CO2 per TJ (net calorific)
IPCC_CO2_KG_PER_TJ = {
    "natural_gas": 56_100, "lpg": 63_100, "diesel": 74_100, "gas_oil": 74_100, "fuel_oil": 77_400,
    "residual_fuel_oil": 77_400, "anthracite": 98_300, "coal": 94_600, "bituminous_coal": 94_600,
    "sub_bituminous_coal": 96_100, "lignite": 101_000, "petroleum_coke": 97_500, "wood": 112_000,
}
BIOGENIC = {"wood"}


def _agree(a: float, b: float, rel: float = 1e-6, absolute: float = 1e-9) -> bool:
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


def _fraction(value: Any, name: str) -> float:
    """0.42, '42 %' -> 0.42."""
    number = q(value, "dimensionless", name)
    if number > 1.5 and not isinstance(value, str):
        raise ElectricalError(f"{name}: a fraction (0.42) or a percentage written '42 %'")
    return number


# --------------------------------------------------------------------------- #
# Economics
# --------------------------------------------------------------------------- #

def lcoe(capex: float, lifetime: int, discount_rate: Any, energy: Any = None, capacity: Any = None,
         capacity_factor: Any = None, fixed_om: float = 0.0, variable_om: float = 0.0, fuel_cost: float = 0.0,
         degradation: Any = 0, decommissioning: float = 0.0) -> dict:
    """
    LCOE = Σ discounted costs / Σ discounted energy. capex at year 0; fixed_om per year; variable_om and fuel_cost
    per MWh; energy of the first year (or capacity × capacity_factor × 8760 h); degradation per year; money in the
    user's currency, result per MWh and per kWh.
    """
    years = int(lifetime)
    if years < 1:
        raise ElectricalError("lifetime in years (≥ 1)")
    r = _fraction(discount_rate, "discount_rate")
    if energy is not None:
        first = q(energy, "energy", "energy") / 3.6e9                  # MWh
    elif capacity is not None and capacity_factor is not None:
        first = q(capacity, "power", "capacity") / 1e6 * _fraction(capacity_factor, "capacity_factor") * 8760
    else:
        raise ElectricalError("give energy per year, or capacity and capacity_factor")
    if first <= 0:
        raise ElectricalError("the yearly energy must be positive")
    d = _fraction(degradation, "degradation")
    costs = float(capex)
    produced = 0.0
    for year in range(1, years + 1):
        e = first * (1 - d) ** (year - 1)
        factor = (1 + r) ** -year
        costs += (float(fixed_om) + e * (float(variable_om) + float(fuel_cost))) * factor
        produced += e * factor
    costs += float(decommissioning) * (1 + r) ** -years
    value = costs / produced
    out: dict[str, Any] = {"LCOE_per_MWh": value, "LCOE_per_kWh": value / 1000, "energy_first_year_MWh": first,
                           "discounted_energy_MWh": produced, "discounted_costs": costs}
    if d == 0 and decommissioning == 0:
        crf = r * (1 + r) ** years / ((1 + r) ** years - 1) if r > 0 else 1 / years
        simple = (float(capex) * crf + float(fixed_om)) / first + float(variable_om) + float(fuel_cost)
        out["check"] = {"method": "capital recovery factor (constant yearly costs and energy)", "LCOE_per_MWh": simple,
                        "agrees": _agree(simple, value)}
    out["notes"] = ["money in the currency of the inputs; taxes, incentives and grid costs excluded unless included "
                    "in the inputs"]
    return out


def capacity_factor(energy: Any, capacity: Any, hours: float = 8760) -> dict:
    """Capacity factor and equivalent full-load hours of a plant over a period."""
    e = q(energy, "energy", "energy") / 3600            # Wh
    p = q(capacity, "power", "capacity")
    cf = e / (p * float(hours))
    out = {"capacity_factor": cf, "full_load_hours": e / p, "period_hours": float(hours)}
    if cf > 1:
        out["warnings"] = ["capacity factor above 1: the energy cannot exceed capacity × hours"]
    return out


# --------------------------------------------------------------------------- #
# Thermal plants
# --------------------------------------------------------------------------- #

def thermal_plant(power: Any, efficiency: Any = None, heat_rate: Any = None, fuel_power: Any = None,
                  fuel: str | None = None, emission_factor: Any = None, hours: float | None = None,
                  fuel_price_per_MWh_th: float | None = None) -> dict:
    """
    Net electric power with efficiency, heat rate (kJ/kWh) or fuel input power: fuel per MWh, CO2 per MWh (IPCC
    2006 default factors by fuel, or emission_factor in kg CO2 per GJ of fuel), yearly totals with hours.
    """
    p = q(power, "power", "power")
    if efficiency is not None:
        eta = _fraction(efficiency, "efficiency")
    elif heat_rate is not None:
        eta = 3600 / float(heat_rate)
    elif fuel_power is not None:
        eta = p / q(fuel_power, "power", "fuel_power")
    else:
        raise ElectricalError("give efficiency, heat_rate (kJ/kWh) or fuel_power")
    if not 0 < eta < 1:
        raise ElectricalError(f"efficiency {eta:.3g} out of (0, 1)")
    hr = 3600 / eta
    out: dict[str, Any] = {"efficiency": eta, "heat_rate_kJ_per_kWh": hr, "heat_rate_BTU_per_kWh": hr / 1.05505585,
                           "fuel_power_W": p / eta, "fuel_per_MWh_e_GJ": 3.6 / eta}
    factor = None
    if emission_factor is not None:
        factor = float(emission_factor)
        out["emission_factor_source"] = "given by the user (kg CO2 / GJ fuel)"
    elif fuel:
        key = fuel.lower().replace(" ", "_").replace("-", "_")
        if key not in IPCC_CO2_KG_PER_TJ:
            raise ElectricalError(f"fuel: one of {', '.join(IPCC_CO2_KG_PER_TJ)} (or give emission_factor)")
        factor = IPCC_CO2_KG_PER_TJ[key] / 1000
        out["emission_factor_source"] = "IPCC 2006 Guidelines Vol. 2 Table 1.4 default (net calorific basis)"
        if key in BIOGENIC:
            out["notes"] = ["biomass CO2 is reported separately as biogenic in national inventories"]
    if factor is not None:
        out["emission_factor_kg_per_GJ"] = factor
        out["CO2_kg_per_MWh_e"] = factor * 3.6 / eta
    if hours:
        energy_mwh = p * float(hours) / 1e6
        out["energy_MWh"] = energy_mwh
        out["fuel_GJ"] = energy_mwh * 3.6 / eta
        if factor is not None:
            out["CO2_t"] = out["fuel_GJ"] * factor / 1000
        if fuel_price_per_MWh_th is not None:
            out["fuel_cost"] = energy_mwh / eta * float(fuel_price_per_MWh_th)
    if fuel_price_per_MWh_th is not None:
        out["fuel_cost_per_MWh_e"] = float(fuel_price_per_MWh_th) / eta
    out["check"] = {"method": "heat rate × efficiency = 3600 kJ/kWh", "agrees": _agree(hr * eta, 3600)}
    return out


def combined_cycle(gas_turbine_efficiency: Any, steam_cycle_efficiency: Any, hrsg_effectiveness: Any = 1.0,
                   fuel_power: Any = None) -> dict:
    """η_cc = η_gt + (1 - η_gt)·η_hrsg·η_st, with the share of each turbine."""
    gt, st = _fraction(gas_turbine_efficiency, "gas_turbine_efficiency"), _fraction(steam_cycle_efficiency,
                                                                                     "steam_cycle_efficiency")
    hr = _fraction(hrsg_effectiveness, "hrsg_effectiveness")
    eta = gt + (1 - gt) * hr * st
    fuel = q(fuel_power, "power", "fuel_power") if fuel_power is not None else 1.0
    w_gt, w_st = gt * fuel, (1 - gt) * hr * st * fuel
    out: dict[str, Any] = {"efficiency": eta, "gas_turbine_share": w_gt / (w_gt + w_st),
                           "steam_turbine_share": w_st / (w_gt + w_st)}
    if fuel_power is not None:
        out.update({"gas_turbine_W": w_gt, "steam_turbine_W": w_st, "total_W": w_gt + w_st,
                    "heat_to_stack_and_condenser_W": fuel - w_gt - w_st})
    out["check"] = {"method": "energy flows: W_gt + W_st = η_cc × fuel", "agrees": _agree(w_gt + w_st, eta * fuel)}
    return out


def cogeneration(electricity: Any, heat: Any, fuel: Any, ref_electric_efficiency: Any, ref_heat_efficiency: Any,
                 electric_capacity: Any = None) -> dict:
    """
    Primary energy saving (Directive 2012/27/EU Annex II): PES = 1 - 1 / (CHPHη/RefHη + CHPEη/RefEη). Energies over
    the same period; the reference efficiencies come from the harmonised values in force (Delegated Regulation (EU)
    2015/2402) for the fuel, year and voltage: the user gives them.
    """
    e, h, f = (q(x, "energy", n) for x, n in ((electricity, "electricity"), (heat, "heat"), (fuel, "fuel")))
    ref_e, ref_h = _fraction(ref_electric_efficiency, "ref_electric_efficiency"), _fraction(ref_heat_efficiency,
                                                                                         "ref_heat_efficiency")
    eta_e, eta_h = e / f, h / f
    pes = 1 - 1 / (eta_h / ref_h + eta_e / ref_e)
    separate = e / ref_e + h / ref_h
    out: dict[str, Any] = {"electric_efficiency": eta_e, "heat_efficiency": eta_h, "overall_efficiency": eta_e + eta_h,
                           "PES": pes, "fuel_saved_vs_separate_production_MWh": (separate - f) / 3.6e9}
    capacity = q_opt(electric_capacity, "power", "electric_capacity")
    if capacity is None or capacity >= 1e6:
        out["high_efficiency"] = pes >= 0.10
        out["criterion"] = "PES ≥ 10 % (units of 1 MWe or more)"
    else:
        out["high_efficiency"] = pes > 0
        out["criterion"] = "PES > 0 (small-scale and micro-cogeneration below 1 MWe)"
    out["check"] = {"method": "PES = 1 - fuel / fuel of separate production", "PES": 1 - f / separate,
                    "agrees": _agree(1 - f / separate, pes)}
    return out


# --------------------------------------------------------------------------- #
# Hydro, wind
# --------------------------------------------------------------------------- #

def hydro(flow: Any, head: Any, efficiency: Any = 0.85, head_loss: Any = 0, hours: float | None = None,
          capacity_factor: Any = None) -> dict:
    """P = ρ·g·Q·(H - losses)·η (water 1000 kg/m³); yearly energy with hours or a capacity factor."""
    flow_si, h = q(flow, "flow", "flow"), q(head, "length", "head")
    net = h - q(head_loss, "length", "head_loss")
    if net <= 0:
        raise ElectricalError("the head losses exceed the gross head")
    eta = _fraction(efficiency, "efficiency")
    p_hydraulic = RHO_WATER * G * flow_si * net
    out: dict[str, Any] = {"net_head_m": net, "hydraulic_power_W": p_hydraulic, "electric_power_W": p_hydraulic * eta,
                           "efficiency": eta}
    if hours:
        out["energy_MWh"] = p_hydraulic * eta * float(hours) / 1e6
    elif capacity_factor is not None:
        out["energy_MWh_per_year"] = p_hydraulic * eta * 8760 * _fraction(capacity_factor, "capacity_factor") / 1e6
    if efficiency == 0.85:
        out["notes"] = ["efficiency 0.85 assumed (turbine × generator × transformer): give the real value"]
    return out


def _air_density(air_density: Any, temperature: Any, pressure: Any, altitude: Any) -> tuple[float, str]:
    if air_density is not None:
        return q(air_density, "density", "air_density"), "given"
    if temperature is not None:
        t = q(temperature, "temperature", "temperature")
        if pressure is not None:
            p = q(pressure, "stress", "pressure")
        else:
            z = q(altitude or 0, "length", "altitude")
            p = 101325 * (1 - 2.25577e-5 * z) ** 5.25588
        return p / (287.058 * t), "ideal gas from temperature and pressure (dry air)"
    return 1.225, "standard sea-level air (15 °C)"


def wind(rotor_diameter: Any, wind_speed: Any = None, cp: float = 0.40, rated_power: Any = None,
         power_curve: Sequence[Sequence[float]] | None = None, mean_speed: Any = None, weibull_k: float = 2.0,
         weibull_c: Any = None, hub_height: Any = None, measurement_height: Any = None, shear_exponent: float = 1 / 7,
         air_density: Any = None, temperature: Any = None, pressure: Any = None, altitude: Any = None,
         cut_in: Any = "3 m/s", cut_out: Any = "25 m/s", losses: Any = 0.0) -> dict:
    """
    Wind turbine: power at a wind speed (½ρAv³Cp, capped at rated power, or the power curve [[m/s, kW], ...]); the
    annual energy over a Weibull distribution (mean_speed with k, or k and c) at hub height (power-law shear from
    the measurement height); capacity factor. Checks the Betz limit.
    """
    d = q(rotor_diameter, "length", "rotor_diameter")
    area = math.pi * d ** 2 / 4
    rho, rho_source = _air_density(air_density, temperature, pressure, altitude)
    rated = q_opt(rated_power, "power", "rated_power")
    v_in, v_out = q(cut_in, "velocity", "cut_in"), q(cut_out, "velocity", "cut_out")
    out: dict[str, Any] = {"swept_area_m2": area, "air_density_kg_m3": rho, "air_density_source": rho_source}
    warnings = []
    if float(cp) > BETZ:
        warnings.append(f"Cp {cp} is above the Betz limit 16/27 = {BETZ:.3f}: physically impossible")
    if power_curve:
        curve = np.asarray(power_curve, dtype=float)
        if curve.ndim != 2 or curve.shape[1] != 2:
            raise ElectricalError("power_curve: [[wind speed m/s, power kW], ...]")
        curve = curve[np.argsort(curve[:, 0])]

        def power_at(v):
            v = np.asarray(v, dtype=float)
            p = np.interp(v, curve[:, 0], curve[:, 1] * 1e3, left=0.0, right=0.0)
            return np.where(v > curve[-1, 0], 0.0, p)
        out["power_source"] = "the given power curve (density as in the curve)"
        rated = rated or float(curve[:, 1].max() * 1e3)
    else:
        def power_at(v):
            v = np.asarray(v, dtype=float)
            p = 0.5 * rho * area * v ** 3 * float(cp)
            if rated:
                p = np.minimum(p, rated)
            return np.where((v >= v_in) & (v <= v_out), p, 0.0)
        out["power_source"] = f"½·ρ·A·v³·Cp with Cp = {cp} (assumed constant), cut-in / cut-out speeds"
    scale = 1.0
    if hub_height is not None and measurement_height is not None:
        scale = (q(hub_height, "length", "hub_height") / q(measurement_height, "length", "measurement_height")) \
            ** float(shear_exponent)
        out["shear_factor"] = scale
    if wind_speed is not None:
        v = q(wind_speed, "velocity", "wind_speed") * scale
        out["at_speed"] = {"wind_speed_m_s": v, "power_W": float(power_at(v)),
                           "power_in_wind_W": 0.5 * rho * area * v ** 3}
    if mean_speed is not None or weibull_c is not None:
        k = float(weibull_k)
        if weibull_c is not None:
            c = q(weibull_c, "velocity", "weibull_c") * scale
        else:
            c = q(mean_speed, "velocity", "mean_speed") * scale / math.gamma(1 + 1 / k)
        v = np.linspace(0, max(40.0, 4 * c), 8001)
        pdf = (k / c) * (v / c) ** (k - 1) * np.exp(-(v / c) ** k)
        mean_power = float(np.trapezoid(power_at(v) * pdf, v))
        loss = _fraction(losses, "losses")
        aep = mean_power * 8760 * (1 - loss) / 1e6
        mean_numeric = float(np.trapezoid(v * pdf, v))
        out["annual"] = {"weibull_k": k, "weibull_c_m_s": c, "mean_speed_hub_m_s": c * math.gamma(1 + 1 / k),
                         "mean_power_W": mean_power, "energy_MWh": aep, "losses": loss}
        if rated:
            out["annual"]["capacity_factor"] = mean_power * (1 - loss) / rated
        out["check"] = {"method": "Weibull mean speed integrated numerically vs c·Γ(1+1/k)",
                        "agrees": _agree(mean_numeric, c * math.gamma(1 + 1 / k), rel=1e-3)}
    if warnings:
        out["warnings"] = warnings
    return out


# --------------------------------------------------------------------------- #
# Dispatch, nuclear
# --------------------------------------------------------------------------- #

def merit_order(plants: Sequence[dict], demand: Any) -> dict:
    """
    Economic dispatch by merit order: plants [{name, capacity (MW or with unit), marginal_cost per MWh}] sorted by
    cost; demand one value or a list (e.g. hourly MW). The clearing price is the marginal cost of the last unit used.
    """
    if not plants:
        raise ElectricalError("give the plants")
    units_ = []
    for i, plant in enumerate(plants):
        capacity = plant.get("capacity")
        mw = q(capacity, "power", f"capacity {i + 1}") / 1e6 if isinstance(capacity, str) else float(capacity)
        units_.append({"name": str(plant.get("name") or f"plant {i + 1}"), "capacity_MW": mw,
                       "marginal_cost": float(plant.get("marginal_cost", 0))})
    units_.sort(key=lambda u: u["marginal_cost"])
    demands = demand if isinstance(demand, (list, tuple)) else [demand]
    hours = []
    total_cost = 0.0
    for value in demands:
        mw = q(value, "power", "demand") / 1e6 if isinstance(value, str) else float(value)
        left, dispatch, price = mw, [], None
        for unit in units_:
            used = min(unit["capacity_MW"], max(left, 0.0))
            if used > 0:
                dispatch.append({"name": unit["name"], "MW": used})
                price = unit["marginal_cost"]
                total_cost += used * unit["marginal_cost"]
            left -= used
        hour = {"demand_MW": mw, "dispatch": dispatch, "clearing_price": price,
                "check": {"method": "dispatched = demand", "agrees": left <= 1e-9 or not dispatch}}
        if left > 1e-9:
            hour["unserved_MW"] = left
            hour["check"]["agrees"] = False
            hour["warnings"] = ["the demand exceeds the total capacity"]
        hours.append(hour)
    out: dict[str, Any] = {"merit_order": units_, "periods": hours if len(hours) > 1 else hours[0],
                           "variable_cost_total": total_cost}
    out["notes"] = ["variable_cost_total = Σ MW × marginal cost over the periods (one hour each: currency)",
                    "pay-as-clear: every dispatched plant receives the clearing price; network constraints, "
                    "ramping and start-up costs not modelled (PyPSA / oemof in run_python for those)"]
    return out


def fission_fuel(electric_energy: Any, efficiency: Any = 0.33, burnup: Any = None,
                 energy_per_fission_MeV: float = 200.0) -> dict:
    """Thermal energy, U-235 fissioned (≈200 MeV per fission) and, with a burnup (MWd/kgHM), the heavy metal used."""
    e = q(electric_energy, "energy", "electric_energy")
    eta = _fraction(efficiency, "efficiency")
    thermal = e / eta
    fissions = thermal / (energy_per_fission_MeV * MEV)
    mass_fissioned = fissions * 235.0439299 * U
    out: dict[str, Any] = {"thermal_energy_J": thermal, "thermal_energy_MWd": thermal / 86400e6,
                           "fissions": fissions, "U235_fissioned_kg": mass_fissioned,
                           "notes": ["energy recoverable per fission ≈ 200 MeV (about 1 g of U-235 fissioned per "
                                     "MWd thermal); plutonium fissions in real fuel are included in the burnup"]}
    if burnup is not None:
        out["heavy_metal_kg"] = (thermal / 86400e6) / float(burnup)
        out["burnup_MWd_per_kgHM"] = float(burnup)
    out["check"] = {"method": "plausibility: about 1.05 g fissioned per MWd thermal", "grams_per_MWd": mass_fissioned * 1e3 /
                    (thermal / 86400e6), "agrees": 0.95 < mass_fissioned * 1e3 / (thermal / 86400e6) < 1.15}
    return out
