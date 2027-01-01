"""
Circuit calculations, exact and with their formula: the "electronics" agent never computes these in its head.

Every function takes plain numbers (SI units: V, A, Ω, F, H, Hz, W, s; capacities in mAh where said) or component
strings ("4k7", "100n": values.parse_value) and returns a dict with the inputs, the results, the formula used and
notes (assumptions, the standard part to buy, the safety margin). ElectronicsError when inputs are missing / wrong.
"""

from __future__ import annotations

import math

from engine.domains.engineering.electronics import ElectronicsError
from engine.domains.engineering.electronics.values import format_value, nearest, parse_value

COPPER_RESISTIVITY = 1.724e-8          # Ω·m at 20 °C (annealed copper, IEC 60028)
COPPER_TEMPCO = 0.00393                # per K
STANDARD_WATTS = (0.125, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0)


def _num(arguments: dict, key: str, required: bool = True, positive: bool = True) -> float | None:
    raw = arguments.get(key)
    if raw is None or raw == "":
        if required:
            raise ElectronicsError(f"{key} is required")
        return None
    value = parse_value(raw)
    if positive and value <= 0:
        raise ElectronicsError(f"{key} must be greater than zero")
    return value


def _r(value: float, digits: int = 4) -> float:
    return float(f"{value:.{digits}g}")


def resistor_watts(power: float, margin: float = 2.0) -> float:
    """The smallest standard power rating with the margin (2x by default)."""
    return next((w for w in STANDARD_WATTS if w >= power * margin), _r(power * margin))


# --------------------------------------------------------------------------- #
# Basic laws
# --------------------------------------------------------------------------- #

def ohm(arguments: dict) -> dict:
    """Any two of voltage, current, resistance, power -> the other two."""
    v, i, r, p = (_num(arguments, k, False) for k in ("voltage", "current", "resistance", "power"))
    given = [k for k, x in (("voltage", v), ("current", i), ("resistance", r), ("power", p)) if x is not None]
    if len(given) < 2:
        raise ElectronicsError("give two of voltage, current, resistance, power")
    if v is not None and i is not None:
        r, p = v / i, v * i
    elif v is not None and r is not None:
        i = v / r
        p = v * i
    elif i is not None and r is not None:
        v = i * r
        p = v * i
    elif p is not None and i is not None:
        v = p / i
        r = v / i
    elif p is not None and r is not None:
        i = math.sqrt(p / r)
        v = i * r
    else:                                         # p and v
        i = p / v
        r = v / i
    return {"voltage_v": _r(v), "current_a": _r(i), "resistance_ohm": _r(r), "power_w": _r(p),
            "readable": {"voltage": format_value(v, "V"), "current": format_value(i, "A"),
                         "resistance": format_value(r, "Ω"), "power": format_value(p, "W")},
            "formula": "V = I·R, P = V·I", "given": given}


def divider(arguments: dict) -> dict:
    """vin, r1 (top), r2 (bottom) -> vout; or vin, vout (+ r2, or a total resistance) -> the resistors to buy."""
    vin = _num(arguments, "vin")
    r1, r2 = _num(arguments, "r1", False), _num(arguments, "r2", False)
    series = str(arguments.get("series") or "E24")
    load = _num(arguments, "load_resistance", False)
    if r1 is not None and r2 is not None:
        bottom = r2 if load is None else r2 * load / (r2 + load)
        vout = vin * bottom / (r1 + bottom)
        current = vin / (r1 + bottom)
        result = {"vout_v": _r(vout), "current_a": _r(current), "ratio": _r(bottom / (r1 + bottom)),
                  "power_r1_w": _r(current ** 2 * r1), "power_r2_w": _r(current ** 2 * bottom),
                  "output_impedance_ohm": _r(r1 * bottom / (r1 + bottom)),
                  "formula": "Vout = Vin · R2 / (R1 + R2)"}
        if load is not None:
            result["note"] = "R2 in parallel with the load"
        return result
    vout = _num(arguments, "vout")
    if vout >= vin:
        raise ElectronicsError("a divider gives an output below its input: vout must be lower than vin")
    ratio = vout / vin
    if r2 is None:
        total = _num(arguments, "total_resistance", False) or 10_000.0
        r2 = nearest(total * ratio, series)["value"]
    r1_exact = r2 * (1 - ratio) / ratio
    r1_std = nearest(r1_exact, series)["value"]
    vout_std = vin * r2 / (r1_std + r2)
    return {"r1_exact_ohm": _r(r1_exact), "r1_ohm": r1_std, "r2_ohm": r2, "series": series.upper(),
            "vout_with_standard_values_v": _r(vout_std), "error_pct": _r((vout_std - vout) / vout * 100, 3),
            "current_a": _r(vin / (r1_std + r2)), "formula": "R1 = R2 · (Vin - Vout) / Vout",
            "note": "a divider is not a power supply: the load changes Vout (use a regulator for loads)"}


def led_resistor(arguments: dict) -> dict:
    """Supply, LED forward voltage, current (mA), LEDs in series -> the resistor (next standard value up)."""
    supply = _num(arguments, "supply")
    vf = _num(arguments, "vf", False) or 2.0
    current = (_num(arguments, "current_ma", False) or 10.0) / 1000.0
    count = int(arguments.get("count") or 1)
    series = str(arguments.get("series") or "E24")
    drop = supply - vf * count
    if drop <= 0:
        raise ElectronicsError(f"{count} LED(s) of {vf} V need more than the {supply} V supply")
    exact = drop / current
    chosen = nearest(exact, series, "up")["value"]
    actual = drop / chosen
    power = actual ** 2 * chosen
    return {"resistor_exact_ohm": _r(exact), "resistor_ohm": chosen, "series": series.upper(),
            "current_ma": _r(actual * 1000), "resistor_power_w": _r(power), "resistor_rating_w": resistor_watts(power),
            "led_power_w": _r(vf * actual), "formula": "R = (Vsupply - n·Vf) / I",
            "note": "Vf: red ~1.8-2.2 V, green / blue / white ~2.8-3.4 V (see the LED's datasheet); never more "
                    "than the LED's maximum current (often 20 mA) and the pin's current"}


# --------------------------------------------------------------------------- #
# Filters and timing
# --------------------------------------------------------------------------- #

def rc_filter(arguments: dict) -> dict:
    """r + c -> cutoff and time constant; or cutoff + one of r / c -> the other (next standard value)."""
    r, c, fc = (_num(arguments, k, False) for k in ("r", "c", "cutoff_hz"))
    series = str(arguments.get("series") or "E12")
    if r is not None and c is not None:
        fc = 1 / (2 * math.pi * r * c)
    elif fc is not None and c is not None:
        r = nearest(1 / (2 * math.pi * fc * c), series)["value"]
    elif fc is not None and r is not None:
        c = nearest(1 / (2 * math.pi * fc * r), series)["value"]
    else:
        raise ElectronicsError("give r and c, or cutoff_hz and one of r / c")
    actual = 1 / (2 * math.pi * r * c)
    return {"r_ohm": _r(r), "c_f": _r(c), "c": format_value(c, "F"), "cutoff_hz": _r(actual),
            "time_constant_s": _r(r * c), "settling_5tau_s": _r(5 * r * c),
            "formula": "fc = 1 / (2π·R·C), τ = R·C",
            "note": "first order: -3 dB at fc, -20 dB per decade beyond it"}


def rc_time(arguments: dict) -> dict:
    """Time for an RC to charge from 0 to `percent` % (or discharge to it)."""
    r, c = _num(arguments, "r"), _num(arguments, "c")
    percent = _num(arguments, "percent", False) or 63.2
    if percent >= 100:
        raise ElectronicsError("percent must be below 100")
    tau = r * c
    return {"time_constant_s": _r(tau), "charge_time_s": _r(-tau * math.log(1 - percent / 100)),
            "discharge_time_s": _r(-tau * math.log(percent / 100)), "percent": percent,
            "formula": "t = -τ·ln(1 - p) (charge), t = -τ·ln(p) (discharge)"}


def lc_resonance(arguments: dict) -> dict:
    l_h, c = _num(arguments, "l"), _num(arguments, "c")
    f0 = 1 / (2 * math.pi * math.sqrt(l_h * c))
    result = {"resonance_hz": _r(f0), "characteristic_impedance_ohm": _r(math.sqrt(l_h / c)),
              "formula": "f0 = 1 / (2π·√(L·C))"}
    r = _num(arguments, "r", False)
    if r is not None:
        result["q_series"] = _r(math.sqrt(l_h / c) / r)
        result["bandwidth_hz"] = _r(f0 / result["q_series"])
    return result


def timer555(arguments: dict) -> dict:
    """555 astable: r1, r2, c -> frequency, duty cycle, high / low times (standard datasheet formulas)."""
    r1, r2, c = _num(arguments, "r1"), _num(arguments, "r2"), _num(arguments, "c")
    high = math.log(2) * (r1 + r2) * c
    low = math.log(2) * r2 * c
    return {"frequency_hz": _r(1 / (high + low)), "duty_cycle_pct": _r(high / (high + low) * 100),
            "high_s": _r(high), "low_s": _r(low), "formula": "f = 1.44 / ((R1 + 2·R2)·C)",
            "note": "duty cycle above 50 % with this circuit; a diode across R2 allows lower duty cycles"}


# --------------------------------------------------------------------------- #
# Amplifiers
# --------------------------------------------------------------------------- #

def opamp(arguments: dict) -> dict:
    """inverting / non_inverting / differential / follower gain; bandwidth from the gain-bandwidth product."""
    kind = str(arguments.get("kind") or "non_inverting")
    rf = _num(arguments, "rf", kind != "follower")
    rin = _num(arguments, "rin", kind != "follower")
    if kind == "inverting":
        gain, formula = -rf / rin, "G = -Rf / Rin"
    elif kind == "non_inverting":
        gain, formula = 1 + rf / rin, "G = 1 + Rf / Rin"
    elif kind == "differential":
        gain, formula = rf / rin, "G = Rf / Rin (with matched resistor pairs)"
    elif kind == "follower":
        gain, formula = 1.0, "G = 1"
    else:
        raise ElectronicsError("kind: inverting, non_inverting, differential or follower")
    result = {"kind": kind, "gain": _r(gain), "gain_db": _r(20 * math.log10(abs(gain))), "formula": formula}
    gbw = _num(arguments, "gbw_hz", False)
    if gbw is not None:
        # the noise gain 1 + Rf/Rin sets the bandwidth: for the inverting AND the differential stage
        noise_gain = 1 + rf / rin if kind in ("inverting", "differential") else abs(gain)
        result["bandwidth_hz"] = _r(gbw / max(noise_gain, 1.0))
    vin = _num(arguments, "vin", False, positive=False)
    if vin is not None:
        result["vout_v"] = _r(vin * gain)
        rail = _num(arguments, "supply", False)
        if rail is not None and abs(vin * gain) > rail:
            result["warning"] = "the output would exceed the supply: it clips (rail-to-rail outputs reach the rails " \
                                "at best)"
    return result


# --------------------------------------------------------------------------- #
# Power
# --------------------------------------------------------------------------- #

def linear_regulator(arguments: dict) -> dict:
    """Dissipation and junction temperature of a linear regulator (7805, AMS1117, LDOs)."""
    vin, vout, load = _num(arguments, "vin"), _num(arguments, "vout"), _num(arguments, "current")
    dropout = _num(arguments, "dropout", False) or 0.0
    quiescent = _num(arguments, "quiescent", False) or 0.0
    if vin < vout + dropout:
        raise ElectronicsError(f"input too low: needs at least {_r(vout + dropout)} V (vout + dropout)")
    power = (vin - vout) * load + vin * quiescent
    result = {"dissipation_w": _r(power), "efficiency_pct": _r(vout * load / (vin * (load + quiescent)) * 100),
              "formula": "P = (Vin - Vout)·I + Vin·Iq"}
    theta = _num(arguments, "theta_ja", False)
    if theta is not None:
        ambient = _num(arguments, "ambient_c", False, positive=False)
        ambient = 25.0 if ambient is None else ambient
        tj = ambient + power * theta
        result["junction_c"] = _r(tj)
        result["warning" if tj > 125 else "note"] = (
            "over 125 °C: it will shut down or fail; use a heatsink or a switching (buck) converter"
            if tj > 125 else "below the usual 125 °C limit (check the datasheet's maximum)")
    elif power > 1.0:
        result["warning"] = "more than 1 W in a linear regulator needs a heatsink (give theta_ja) or a buck converter"
    return result


def buck(arguments: dict) -> dict:
    """Ideal buck converter: duty cycle, inductor for a ripple, input current at an efficiency."""
    vin, vout, load = _num(arguments, "vin"), _num(arguments, "vout"), _num(arguments, "current")
    if vout >= vin:
        raise ElectronicsError("a buck converter steps down: vout must be lower than vin")
    efficiency = (_num(arguments, "efficiency", False) or 90.0) / 100.0
    frequency = _num(arguments, "frequency_hz", False)
    ripple = (_num(arguments, "ripple_pct", False) or 30.0) / 100.0
    duty = vout / (vin * efficiency)
    result = {"duty_cycle_pct": _r(duty * 100), "input_current_a": _r(vout * load / (vin * efficiency)),
              "output_power_w": _r(vout * load), "loss_w": _r(vout * load * (1 / efficiency - 1)),
              "formula": "D = Vout / (Vin·η), L = (Vin - Vout)·D / (f·ΔI)"}
    if frequency is not None:
        delta = ripple * load
        result["inductor_h"] = _r((vin - vout) * (vout / vin) / (frequency * delta))
        result["inductor"] = format_value(result["inductor_h"], "H")
        result["peak_current_a"] = _r(load + delta / 2)
    return result


def battery_life(arguments: dict) -> dict:
    """Capacity (mAh) and average current (active / sleep duty cycle) -> hours, with a derating."""
    capacity = _num(arguments, "capacity_mah")
    active = _num(arguments, "current_ma")
    sleep = _num(arguments, "sleep_ma", False) or 0.0
    duty = _num(arguments, "active_pct", False)
    duty = 100.0 if duty is None else duty
    derating = (_num(arguments, "usable_pct", False) or 80.0) / 100.0
    average = active * duty / 100 + sleep * (1 - duty / 100)
    hours = capacity * derating / average
    return {"average_current_ma": _r(average), "hours": _r(hours), "days": _r(hours / 24),
            "usable_pct": derating * 100, "formula": "t = C·usable / I_average",
            "note": "the usable share covers self-discharge, cut-off voltage and temperature; measure the real "
                    "currents (a multimeter in series, or a USB meter) to confirm"}


def lipo(arguments: dict) -> dict:
    """LiPo / Li-ion pack: voltages per state, energy, 1C charge current."""
    cells = int(arguments.get("cells") or 1)
    capacity = _num(arguments, "capacity_mah", False)
    result = {"cells": cells, "nominal_v": _r(3.7 * cells), "full_v": _r(4.2 * cells),
              "storage_v": _r(3.8 * cells), "empty_v": _r(3.3 * cells), "never_below_v": _r(3.0 * cells),
              "rules": ["charge with a LiPo charger (CC/CV to 4.20 V per cell), balance multi-cell packs",
                        "never charge unattended, on a non-flammable surface or in a LiPo bag",
                        "a swollen, punctured or hot cell is never used or charged again",
                        "store at about 3.8 V per cell; protect from short circuits (fuse / BMS)"]}
    if capacity is not None:
        result["energy_wh"] = _r(3.7 * cells * capacity / 1000)
        result["charge_current_1c_a"] = _r(capacity / 1000)
    return result


def solar(arguments: dict) -> dict:
    """Panel watts, sun hours, daily load -> energy balance and the battery for N days of autonomy."""
    panel = _num(arguments, "panel_w")
    sun = _num(arguments, "sun_hours")
    load_wh = _num(arguments, "load_wh_day")
    efficiency = (_num(arguments, "efficiency", False) or 75.0) / 100.0
    days = _num(arguments, "autonomy_days", False) or 2.0
    voltage = _num(arguments, "battery_v", False) or 12.0
    depth = (_num(arguments, "depth_of_discharge", False) or 80.0) / 100.0
    produced = panel * sun * efficiency
    battery_wh = load_wh * days / depth
    return {"produced_wh_day": _r(produced), "balance_wh_day": _r(produced - load_wh),
            "enough": produced >= load_wh, "battery_wh": _r(battery_wh),
            "battery_ah": _r(battery_wh / voltage), "panel_needed_w": _r(load_wh / (sun * efficiency)),
            "formula": "E = P·h·η; battery = E_load·days / DoD",
            "note": "sun hours = peak-sun hours of the worst month of the place; efficiency covers controller, "
                    "wiring, temperature and dirt"}


def zener(arguments: dict) -> dict:
    vin, vz = _num(arguments, "vin"), _num(arguments, "vz")
    load = (_num(arguments, "load_ma", False) or 0.0) / 1000.0
    iz = (_num(arguments, "iz_ma", False) or 5.0) / 1000.0
    if vin <= vz:
        raise ElectronicsError("vin must be higher than the zener voltage")
    r = (vin - vz) / (iz + load)
    chosen = nearest(r, "E24", "down")["value"]
    current = (vin - vz) / chosen
    return {"resistor_exact_ohm": _r(r), "resistor_ohm": chosen, "resistor_power_w": _r(current ** 2 * chosen),
            "zener_power_no_load_w": _r(vz * current), "formula": "R = (Vin - Vz) / (Iz + Iload)",
            "note": "size the zener for the no-load case (all the current flows in it)"}


def transistor_switch(arguments: dict) -> dict:
    """Base resistor of an NPN switch (saturated, overdrive factor) or the gate notes of a MOSFET."""
    kind = str(arguments.get("kind") or "npn")
    load = _num(arguments, "load_current")
    drive = _num(arguments, "drive_voltage")
    if kind == "mosfet":
        vgs_th = _num(arguments, "vgs_th", False)
        result = {"kind": "mosfet", "gate_resistor_ohm": 220.0, "pulldown_ohm": 100_000.0,
                  "note": "use a LOGIC-LEVEL MOSFET whose Rds(on) is specified at your drive voltage; the gate "
                          "resistor limits the pin's inrush current, the pull-down keeps it off at reset"}
        rds = _num(arguments, "rds_on", False)
        if rds is not None:
            result["dissipation_w"] = _r(load ** 2 * rds)
        if vgs_th is not None and drive < 2.5 * vgs_th:
            result["warning"] = f"{drive} V drive is low for Vgs(th) {vgs_th} V: the MOSFET will not fully turn on"
        return result
    hfe = _num(arguments, "hfe", False) or 100.0
    vbe = _num(arguments, "vbe", False) or 0.7
    overdrive = _num(arguments, "overdrive", False) or 5.0
    base = load / hfe * overdrive
    r = (drive - vbe) / base
    chosen = nearest(r, "E12", "down")["value"]
    return {"kind": "npn", "base_current_ma": _r(base * 1000), "base_resistor_exact_ohm": _r(r),
            "base_resistor_ohm": chosen, "pin_current_ma": _r((drive - vbe) / chosen * 1000),
            "formula": "Rb = (Vdrive - Vbe) / (Ic / hFE · overdrive)",
            "note": "an inductive load (relay, motor, solenoid) needs a flyback diode across it"}


def adc(arguments: dict) -> dict:
    """Raw ADC reading <-> voltage (bits, reference) and the resolution."""
    bits = int(arguments.get("bits") or 10)
    vref = _num(arguments, "vref", False) or 5.0
    top = 2 ** bits - 1
    result = {"bits": bits, "vref_v": vref, "lsb_mv": _r(vref / (top + 1) * 1000),
              "formula": "V = raw · Vref / 2^bits (Arduino AVR convention)"}
    raw = arguments.get("raw")
    if raw not in (None, ""):
        value = float(raw)
        if not 0 <= value <= top:
            raise ElectronicsError(f"raw must be between 0 and {top}")
        result["voltage_v"] = _r(value * vref / (top + 1))
    voltage = _num(arguments, "voltage", False, positive=False)
    if voltage is not None:
        result["raw"] = min(top, max(0, round(voltage / vref * (top + 1))))
    return result


def series_parallel(arguments: dict) -> dict:
    """Resistors / inductors (or capacitors, swapped rules) in series and in parallel."""
    kind = str(arguments.get("component") or "resistor")
    values = [parse_value(v) for v in (arguments.get("values") or [])]
    if len(values) < 2 or any(v <= 0 for v in values):
        raise ElectronicsError("values: at least two positive values")
    total_series = sum(values)
    total_parallel = 1 / sum(1 / v for v in values)
    if kind == "capacitor":
        total_series, total_parallel = total_parallel, total_series
    unit = {"resistor": "Ω", "capacitor": "F", "inductor": "H"}.get(kind, "")
    return {"component": kind, "series": _r(total_series), "parallel": _r(total_parallel),
            "series_readable": format_value(total_series, unit), "parallel_readable": format_value(total_parallel, unit)}


# --------------------------------------------------------------------------- #
# Wires
# --------------------------------------------------------------------------- #

def awg_diameter_mm(gauge: int) -> float:
    return 0.127 * 92 ** ((36 - gauge) / 39)


def wire(arguments: dict) -> dict:
    """
    AWG <-> diameter / section, resistance, voltage drop and loss for a length (there and back) and a current; or
    the smallest AWG / metric section for a maximum drop.
    """
    temperature = _num(arguments, "temperature_c", False, positive=False)
    temperature = 20.0 if temperature is None else temperature
    rho = COPPER_RESISTIVITY * (1 + COPPER_TEMPCO * (temperature - 20))
    length = _num(arguments, "length_m", False)
    current = _num(arguments, "current", False)
    voltage = _num(arguments, "voltage", False)
    max_drop = _num(arguments, "max_drop_pct", False)
    if max_drop is not None:
        if None in (length, current, voltage):
            raise ElectronicsError("max_drop_pct needs length_m, current and voltage")
        area_needed = rho * 2 * length * current / (voltage * max_drop / 100) * 1e6
        gauge = next((g for g in range(40, -4, -1) if math.pi * (awg_diameter_mm(g) / 2) ** 2 >= area_needed), None)
        metric = next((s for s in (0.14, 0.25, 0.34, 0.5, 0.75, 1.0, 1.5, 2.5, 4.0, 6.0, 10.0, 16.0, 25.0)
                       if s >= area_needed), None)
        return {"minimum_section_mm2": _r(area_needed), "awg": gauge, "metric_section_mm2": metric,
                "formula": "A = ρ·2L·I / ΔV", "note": "the drop limit only: also check the cable's current rating "
                "(insulation, bundling, ambient temperature) in its datasheet"}
    gauge = arguments.get("awg")
    area = _num(arguments, "section_mm2", False)
    if gauge not in (None, ""):
        diameter = awg_diameter_mm(int(gauge))
        area = math.pi * (diameter / 2) ** 2
    elif area is not None:
        diameter = 2 * math.sqrt(area / math.pi)
        gauge = round(36 - 39 * math.log(diameter / 0.127, 92))
    else:
        raise ElectronicsError("give awg, section_mm2, or max_drop_pct with length_m, current and voltage")
    per_m = rho / (area * 1e-6)
    result = {"awg": int(gauge), "diameter_mm": _r(diameter), "section_mm2": _r(area),
              "resistance_ohm_per_m": _r(per_m), "temperature_c": temperature}
    if length is not None:
        loop = per_m * 2 * length
        result["loop_resistance_ohm"] = _r(loop)
        if current is not None:
            result["drop_v"] = _r(loop * current)
            result["loss_w"] = _r(loop * current ** 2)
            result["current_density_a_mm2"] = _r(current / area)
            if voltage is not None:
                result["drop_pct"] = _r(loop * current / voltage * 100)
    result["formula"] = "R = ρ·L / A (copper), drop over the wire there and back"
    return result


ACTIONS = {"ohm": ohm, "divider": divider, "led_resistor": led_resistor, "rc_filter": rc_filter, "rc_time": rc_time,
           "lc_resonance": lc_resonance, "timer555": timer555, "opamp": opamp, "linear_regulator": linear_regulator,
           "buck": buck, "battery_life": battery_life, "lipo": lipo, "solar": solar, "zener": zener,
           "transistor_switch": transistor_switch, "adc": adc, "series_parallel": series_parallel, "wire": wire}
