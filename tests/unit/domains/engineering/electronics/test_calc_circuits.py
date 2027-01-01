"""
L5.3c: the circuit calculations of engine/domains/engineering/electronics/calc.py checked against hand-computed
textbook values (Ohm's law, dividers, RC / LC, 555, op-amp gains, regulators, buck, batteries, solar, zener,
transistor switches, ADC, series / parallel, copper wire) and their error paths.
"""

from __future__ import annotations

import math

import pytest

from engine.domains.engineering.electronics import ElectronicsError
from engine.domains.engineering.electronics import calc


def close(a: float, b: float, rel: float = 2e-3) -> bool:
    return math.isclose(a, b, rel_tol=rel)


# --------------------------------------------------------------------------- #
# Basic laws
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("given", [
    {"voltage": 12, "current": 2},
    {"voltage": 12, "resistance": 6},
    {"current": 2, "resistance": 6},
    {"power": 24, "current": 2},
    {"power": 24, "resistance": 6},
    {"power": 24, "voltage": 12},
])
def test_ohm_any_two_give_the_other_two(given):
    # V = I·R, P = V·I: 12 V, 2 A, 6 Ω, 24 W
    out = calc.ohm(given)
    assert (out["voltage_v"], out["current_a"], out["resistance_ohm"], out["power_w"]) == (12, 2, 6, 24)
    assert sorted(out["given"]) == sorted(given)


def test_ohm_needs_two_values_and_positive_numbers():
    with pytest.raises(ElectronicsError, match="give two"):
        calc.ohm({"voltage": 5})
    with pytest.raises(ElectronicsError, match="greater than zero"):
        calc.ohm({"voltage": -5, "current": 1})


def test_resistor_watts_picks_the_standard_rating_with_margin():
    assert calc.resistor_watts(0.1) == 0.25          # 0.2 W wanted -> 1/4 W
    assert calc.resistor_watts(8.0) == 16.0          # beyond 10 W: the bare doubled value


def test_divider_with_resistors_and_a_load():
    # 10 V, R1 = R2 = 10 k: Vout = 5 V, I = 0.5 mA, Zout = R1 || R2 = 5 k
    out = calc.divider({"vin": 10, "r1": "10k", "r2": "10k"})
    assert out["vout_v"] == 5 and out["current_a"] == 0.0005 and out["output_impedance_ohm"] == 5000
    # a 10 k load in parallel with R2 -> bottom 5 k: Vout = 10·5/15 = 3.333 V
    loaded = calc.divider({"vin": 10, "r1": "10k", "r2": "10k", "load_resistance": "10k"})
    assert close(loaded["vout_v"], 10 / 3) and "parallel" in loaded["note"]


def test_divider_designs_standard_resistors():
    # 12 V -> 3.3 V, R2 = 10 k: R1 = 10k·(12 - 3.3)/3.3 = 26.36 k -> E24 27 k
    out = calc.divider({"vin": 12, "vout": 3.3, "r2": "10k"})
    assert close(out["r1_exact_ohm"], 26363.6) and out["r1_ohm"] == 27000
    assert close(out["vout_with_standard_values_v"], 12 * 10 / 37)
    # without R2: total 10 k by default, R2 near 10k·(5/10) = 5.1 k (E24)
    half = calc.divider({"vin": 10, "vout": 5})
    assert half["r2_ohm"] == 5100 and half["r1_ohm"] == 5100
    with pytest.raises(ElectronicsError, match="lower than vin"):
        calc.divider({"vin": 5, "vout": 6})
    with pytest.raises(ElectronicsError, match="vin is required"):
        calc.divider({"r1": 1, "r2": 1})


def test_led_resistor():
    # (5 - 2) / 10 mA = 300 Ω -> next E24 up 300 Ω; I = 10 mA, P = 30 mW -> 1/8 W
    out = calc.led_resistor({"supply": 5})
    assert out["resistor_exact_ohm"] == 300 and out["resistor_ohm"] == 300 and out["current_ma"] == 10
    assert out["resistor_rating_w"] == 0.125
    # two 3 V LEDs at 20 mA from 9 V: 3 V / 0.02 A = 150 Ω
    assert calc.led_resistor({"supply": 9, "vf": 3, "current_ma": 20, "count": 2})["resistor_ohm"] == 150
    with pytest.raises(ElectronicsError, match="need more"):
        calc.led_resistor({"supply": 5, "vf": 3, "count": 2})


# --------------------------------------------------------------------------- #
# Filters and timing
# --------------------------------------------------------------------------- #

def test_rc_filter_three_ways():
    # fc = 1/(2π·1k·1µ) = 159.15 Hz, τ = 1 ms
    out = calc.rc_filter({"r": "1k", "c": "1u"})
    assert close(out["cutoff_hz"], 159.15) and out["time_constant_s"] == 0.001 and out["settling_5tau_s"] == 0.005
    # 1 kHz with 100 nF: R = 1591.5 Ω -> E12 1.5 k
    assert calc.rc_filter({"cutoff_hz": 1000, "c": "100n"})["r_ohm"] == 1500
    # 1 kHz with 1.5 k: C = 106 nF -> E12 100 nF
    assert close(calc.rc_filter({"cutoff_hz": 1000, "r": 1500})["c_f"], 1e-7)
    with pytest.raises(ElectronicsError):
        calc.rc_filter({"r": 1000})


def test_rc_time():
    # τ = 10k·100µ = 1 s; 63.2 % -> t ≈ τ; 99 % -> t = -ln(0.01) = 4.605 s; discharge to 50 % = ln 2
    assert close(calc.rc_time({"r": "10k", "c": "100u"})["charge_time_s"], 1.0, 1e-2)
    out = calc.rc_time({"r": "10k", "c": "100u", "percent": 99})
    assert close(out["charge_time_s"], 4.605)
    assert close(calc.rc_time({"r": "10k", "c": "100u", "percent": 50})["discharge_time_s"], math.log(2))
    with pytest.raises(ElectronicsError, match="below 100"):
        calc.rc_time({"r": 1, "c": 1, "percent": 100})


def test_lc_resonance_and_q():
    # f0 = 1/(2π√(10µ·100n)) = 159.15 kHz, Z0 = √(L/C) = 10 Ω; R = 1 Ω -> Q = 10, BW = f0/Q
    out = calc.lc_resonance({"l": "10u", "c": "100n", "r": 1})
    assert close(out["resonance_hz"], 159155) and out["characteristic_impedance_ohm"] == 10
    assert out["q_series"] == 10 and close(out["bandwidth_hz"], 15915.5)
    assert "q_series" not in calc.lc_resonance({"l": "10u", "c": "100n"})


def test_timer555():
    # f = 1.44/((R1 + 2·R2)·C) = 1.44/(3k·10µ) ≈ 48.1 Hz (exact ln2 gives 48.09); duty (R1+R2)/(R1+2R2) = 2/3
    out = calc.timer555({"r1": "1k", "r2": "1k", "c": "10u"})
    assert close(out["frequency_hz"], 1 / (math.log(2) * 3e3 * 1e-5)) and close(out["duty_cycle_pct"], 66.67)


# --------------------------------------------------------------------------- #
# Amplifiers
# --------------------------------------------------------------------------- #

def test_opamp_gains_and_bandwidth():
    # inverting -Rf/Rin = -10 (20 dB), noise gain 11 -> BW = 1 MHz / 11
    inv = calc.opamp({"kind": "inverting", "rf": "10k", "rin": "1k", "gbw_hz": "1M"})
    assert inv["gain"] == -10 and inv["gain_db"] == 20 and close(inv["bandwidth_hz"], 1e6 / 11)
    # non-inverting 1 + Rf/Rin = 11, BW = 1 MHz / 11
    non = calc.opamp({"rf": "10k", "rin": "1k", "gbw_hz": "1M"})
    assert non["gain"] == 11 and close(non["bandwidth_hz"], 1e6 / 11)
    assert calc.opamp({"kind": "differential", "rf": "20k", "rin": "10k"})["gain"] == 2
    follower = calc.opamp({"kind": "follower", "gbw_hz": "1M"})
    assert follower["gain"] == 1 and follower["gain_db"] == 0 and follower["bandwidth_hz"] == 1e6
    with pytest.raises(ElectronicsError, match="kind"):
        calc.opamp({"kind": "magic", "rf": 1, "rin": 1})


def test_opamp_output_and_clipping():
    # 0.5 V · 11 = 5.5 V > 5 V supply -> clipping warning; negative input allowed
    out = calc.opamp({"rf": "10k", "rin": "1k", "vin": 0.5, "supply": 5})
    assert out["vout_v"] == 5.5 and "clips" in out["warning"]
    neg = calc.opamp({"kind": "inverting", "rf": "10k", "rin": "1k", "vin": -0.1, "supply": 5})
    assert neg["vout_v"] == 1 and "warning" not in neg


# --------------------------------------------------------------------------- #
# Power
# --------------------------------------------------------------------------- #

def test_linear_regulator_heat():
    # 7805 from 12 V at 0.5 A: P = 7·0.5 = 3.5 W; θja 50 °C/W at 25 °C -> Tj = 200 °C (too hot)
    hot = calc.linear_regulator({"vin": 12, "vout": 5, "current": 0.5, "theta_ja": 50})
    assert hot["dissipation_w"] == 3.5 and hot["junction_c"] == 200 and "125" in hot["warning"]
    assert close(hot["efficiency_pct"], 5 / 12 * 100)
    # 0.1 A at 40 °C ambient: P = 0.7 W, Tj = 40 + 35 = 75 °C
    cool = calc.linear_regulator({"vin": 12, "vout": 5, "current": 0.1, "theta_ja": 50, "ambient_c": 40})
    assert cool["junction_c"] == 75 and "note" in cool
    assert "heatsink" in calc.linear_regulator({"vin": 12, "vout": 5, "current": 0.5})["warning"]
    # Iq adds Vin·Iq: 7·0.1 + 12·0.005 = 0.76 W
    assert calc.linear_regulator({"vin": 12, "vout": 5, "current": 0.1, "quiescent": 0.005})["dissipation_w"] == 0.76
    with pytest.raises(ElectronicsError, match="input too low"):
        calc.linear_regulator({"vin": 5, "vout": 5, "current": 0.1, "dropout": 1.1})


def test_buck_converter():
    # 12 -> 5 V at 2 A, η 90 %: D = 5/(12·0.9) = 46.3 %, Iin = 10/(10.8) = 0.926 A, loss = 10·(1/0.9 - 1) = 1.111 W
    out = calc.buck({"vin": 12, "vout": 5, "current": 2, "frequency_hz": "500k"})
    assert close(out["duty_cycle_pct"], 46.30) and close(out["input_current_a"], 0.9259)
    assert close(out["loss_w"], 1.111)
    # L = (Vin - Vout)·(Vout/Vin) / (f·ΔI), ΔI = 30 % of 2 A = 0.6 A: 7·0.41667/(5e5·0.6) = 9.72 µH; peak 2.3 A
    assert close(out["inductor_h"], 9.722e-6) and out["peak_current_a"] == 2.3
    assert "inductor_h" not in calc.buck({"vin": 12, "vout": 5, "current": 2})
    with pytest.raises(ElectronicsError, match="steps down"):
        calc.buck({"vin": 5, "vout": 12, "current": 1})


def test_battery_life_and_lipo():
    # 2000 mAh, 80 % usable, 10 % at 50 mA + 90 % at 0.1 mA: Iavg = 5.09 mA, t = 1600/5.09 = 314.3 h
    out = calc.battery_life({"capacity_mah": 2000, "current_ma": 50, "sleep_ma": 0.1, "active_pct": 10})
    assert close(out["average_current_ma"], 5.09) and close(out["hours"], 314.34) and close(out["days"], 13.1)
    assert calc.battery_life({"capacity_mah": 1000, "current_ma": 100})["hours"] == 8
    # 3S 2200 mAh: 11.1 V nominal, 12.6 V full, 24.42 Wh, 1C 2.2 A
    pack = calc.lipo({"cells": 3, "capacity_mah": 2200})
    assert (pack["nominal_v"], pack["full_v"], pack["never_below_v"]) == (11.1, 12.6, 9.0)
    assert pack["energy_wh"] == 24.42 and pack["charge_current_1c_a"] == 2.2
    assert "energy_wh" not in calc.lipo({})


def test_solar_balance():
    # 100 W · 4 h · 75 % = 300 Wh/day vs 200: enough; battery 200·2/0.8 = 500 Wh = 41.67 Ah at 12 V
    out = calc.solar({"panel_w": 100, "sun_hours": 4, "load_wh_day": 200})
    assert out["produced_wh_day"] == 300 and out["balance_wh_day"] == 100 and out["enough"] is True
    assert out["battery_wh"] == 500 and close(out["battery_ah"], 41.67) and close(out["panel_needed_w"], 66.67)
    assert calc.solar({"panel_w": 10, "sun_hours": 4, "load_wh_day": 200})["enough"] is False


def test_zener_regulator():
    # 12 V -> 5.1 V, 10 mA load + 5 mA zener: R = 6.9/0.015 = 460 Ω -> E24 down 430 Ω
    out = calc.zener({"vin": 12, "vz": 5.1, "load_ma": 10})
    assert out["resistor_exact_ohm"] == 460 and out["resistor_ohm"] == 430
    current = 6.9 / 430
    assert close(out["resistor_power_w"], current ** 2 * 430) and close(out["zener_power_no_load_w"], 5.1 * current)
    with pytest.raises(ElectronicsError, match="higher"):
        calc.zener({"vin": 5, "vz": 5.1})


def test_transistor_switch_npn_and_mosfet():
    # 100 mA, hFE 100, overdrive 5: Ib = 5 mA, Rb = (5 - 0.7)/5 mA = 860 Ω -> E12 down 820 Ω
    npn = calc.transistor_switch({"load_current": 0.1, "drive_voltage": 5})
    assert npn["base_current_ma"] == 5 and npn["base_resistor_exact_ohm"] == 860 and npn["base_resistor_ohm"] == 820
    assert close(npn["pin_current_ma"], 4.3 / 820 * 1000)
    # MOSFET: 2 A² · 0.05 Ω = 0.2 W; 3.3 V drive < 2.5·2 V threshold -> warning
    fet = calc.transistor_switch({"kind": "mosfet", "load_current": 2, "drive_voltage": 3.3, "rds_on": 0.05,
                                  "vgs_th": 2})
    assert fet["dissipation_w"] == 0.2 and "not fully turn on" in fet["warning"]
    assert "warning" not in calc.transistor_switch({"kind": "mosfet", "load_current": 1, "drive_voltage": 10,
                                                    "vgs_th": 2})


def test_adc_conversions():
    # 10 bit at 5 V: LSB = 5/1024 = 4.883 mV; raw 512 -> 2.5 V; 3.3 V -> round(3.3/5·1024) = 676
    out = calc.adc({"raw": 512, "voltage": 3.3})
    assert out["lsb_mv"] == 4.883 and out["voltage_v"] == 2.5 and out["raw"] == 676
    assert calc.adc({"bits": 12, "vref": 3.3, "voltage": 10})["raw"] == 4095      # clamped to the top
    with pytest.raises(ElectronicsError, match="between 0 and 1023"):
        calc.adc({"raw": 1024})


def test_series_parallel():
    # 100 + 100 = 200 Ω, 100 || 100 = 50 Ω; capacitors swap: 1µ + 1µ in parallel = 2 µF, series 0.5 µF
    res = calc.series_parallel({"values": ["100", "100"]})
    assert res["series"] == 200 and res["parallel"] == 50
    caps = calc.series_parallel({"component": "capacitor", "values": ["1u", "1u"]})
    assert caps["series"] == 5e-7 and caps["parallel"] == 2e-6 and caps["parallel_readable"].endswith("F")
    with pytest.raises(ElectronicsError, match="at least two"):
        calc.series_parallel({"values": ["100"]})


# --------------------------------------------------------------------------- #
# Wires
# --------------------------------------------------------------------------- #

def test_awg_diameter_textbook_values():
    # AWG 36 = 0.127 mm by definition, AWG 0 ≈ 8.25 mm, AWG 10 ≈ 2.588 mm, AWG 20 ≈ 0.812 mm
    assert close(calc.awg_diameter_mm(36), 0.127) and close(calc.awg_diameter_mm(10), 2.588)
    assert close(calc.awg_diameter_mm(20), 0.8118) and close(calc.awg_diameter_mm(0), 8.252)


def test_wire_from_awg_with_drop():
    # AWG 18: d = 1.024 mm, A = 0.8231 mm², R = 1.724e-8/0.8231e-6 = 0.02095 Ω/m;
    # 5 m there and back at 2 A on 12 V: loop 0.2095 Ω, drop 0.419 V = 3.49 %, loss 0.838 W
    out = calc.wire({"awg": 18, "length_m": 5, "current": 2, "voltage": 12})
    assert out["awg"] == 18 and close(out["diameter_mm"], 1.024) and close(out["section_mm2"], 0.8231)
    assert close(out["resistance_ohm_per_m"], 0.02095) and close(out["drop_v"], 0.419)
    assert close(out["drop_pct"], 3.49) and close(out["loss_w"], 0.838) and close(out["current_density_a_mm2"], 2.43)


def test_wire_from_section_and_temperature():
    # 1.5 mm² -> d = 1.382 mm ≈ AWG 15; at 70 °C ρ rises by 0.00393·50 = 19.65 %
    cold = calc.wire({"section_mm2": 1.5})
    hot = calc.wire({"section_mm2": 1.5, "temperature_c": 70})
    assert cold["awg"] == 15 and close(cold["diameter_mm"], 1.382)
    assert close(hot["resistance_ohm_per_m"] / cold["resistance_ohm_per_m"], 1.1965)
    assert calc.wire({"section_mm2": 1.5, "length_m": 1})["loop_resistance_ohm"] == _r4(2 * 1.724e-8 / 1.5e-6)
    with pytest.raises(ElectronicsError, match="give awg"):
        calc.wire({})


def test_wire_for_a_maximum_drop():
    # 10 m, 5 A, 12 V, 3 %: A = ρ·2L·I/ΔV = 1.724e-8·100/0.36 = 4.789 mm² -> metric 6 mm², AWG 10 (5.26 mm²)
    out = calc.wire({"max_drop_pct": 3, "length_m": 10, "current": 5, "voltage": 12})
    assert close(out["minimum_section_mm2"], 4.789) and out["metric_section_mm2"] == 6.0 and out["awg"] == 10
    with pytest.raises(ElectronicsError, match="needs length_m"):
        calc.wire({"max_drop_pct": 3, "length_m": 10})


def _r4(value: float) -> float:
    return float(f"{value:.4g}")


def test_actions_table_is_complete():
    assert set(calc.ACTIONS) >= {"ohm", "divider", "wire", "adc", "zener"}
    assert all(callable(fn) for fn in calc.ACTIONS.values())
