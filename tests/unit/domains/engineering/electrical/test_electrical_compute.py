"""
Computations of the Electrical & Energy agent (engine/domains/engineering/electrical), each checked against values computed here
independently (closed forms, textbook cases, reference values of the standards) — no model, no network:

  units (electrical kinds added without changing the mechanics ones), circuits, machines, power electronics, LV
  installations, grids (per unit, line parameters, load flow, faults, droop, stability), plants and economics,
  home energy (bands with Italian holidays, consumption, offers, PV, battery, payback, EV, heat pump), solar
  position against reference values, and the file readers (meter / Home Assistant CSV, EPW, PVGIS, MATPOWER, .qet).
"""

from __future__ import annotations

import cmath
import json
import math
from datetime import date, datetime, timedelta

import numpy as np
import pytest

SQRT3 = math.sqrt(3)


def close(a, b, rel=1e-6, absolute=1e-9):
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


# --------------------------------------------------------------------------- #
# Units
# --------------------------------------------------------------------------- #

def test_electrical_units_added_without_changing_the_shared_ones():
    from engine.domains.engineering.electrical import units
    from engine.domains.engineering.mechanics import units as shared

    assert units.q("25 kVA", "apparent_power") == 25_000 and units.q("10 mH", "inductance") == 0.01
    assert units.q("100 uF", "capacitance") == pytest.approx(1e-4) and units.q("3 MWh", "energy") == 1.08e10
    assert units.q("0.08 ohm/km", "resistance_per_length") == pytest.approx(8e-5)
    assert shared.q("12 kN", "force") == 12_000 and shared.q("1 kWh", "energy") == 3.6e6     # unchanged
    assert shared.KINDS["power"][1]["kW"] == 1e3 and shared.KINDS["energy"][1]["Wh"] == 3600
    with pytest.raises(units.UnitError, match="expected a voltage"):
        units.q("10 kg", "voltage")
    assert units.phasor("3+4j ohm", "resistance") == complex(3, 4)
    assert units.phasor("3 - j4 Ω", "resistance") == complex(3, -4)
    assert cmath.isclose(units.phasor({"magnitude": "400 V", "angle": -30}), cmath.rect(400, math.radians(-30)))
    assert cmath.isclose(units.impedance({"R": "3 ohm", "L": "10 mH"}, 50), complex(3, 2 * math.pi * 50 * 0.01))


# --------------------------------------------------------------------------- #
# Circuits
# --------------------------------------------------------------------------- #

def test_power_correction_and_three_phase():
    from engine.domains.engineering.electrical import circuits

    power = circuits.ac_power(V="230 V", I="10 A", pf=0.8)
    assert close(power["P_W"], 1840) and close(power["Q_var"], 1380) and power["check"]["agrees"]
    three = circuits.ac_power(V="400 V", P="10 kW", pf=0.8, phases=3)
    assert close(three["I_A"], 10_000 / (SQRT3 * 400 * 0.8))
    correction = circuits.pf_correction("100 kW", 0.7, 0.95, V="400 V")
    expected = 100e3 * (math.tan(math.acos(0.7)) - math.tan(math.acos(0.95)))
    assert close(correction["Qc_var"], expected) and correction["check"]["agrees"]
    assert close(correction["C_per_phase_uF"], expected / (3 * 2 * math.pi * 50 * 400 ** 2) * 1e6)
    delta = circuits.three_phase("400 V", "delta", Z_phase="30+40j ohm")
    assert close(delta["I_phase_A"], 8) and close(delta["I_line_A"], 8 * SQRT3) and close(delta["P_W"], 5760)
    back = circuits.star_delta(Z_delta=["30 ohm", "30 ohm", "30 ohm"])
    assert close(back["Z_star_ohm"]["a"]["magnitude"], 10) and back["check"]["agrees"]


def test_unbalanced_star_neutral_current():
    from engine.domains.engineering.electrical import circuits

    result = circuits.unbalanced_star("400 V", ["10 ohm", "20 ohm", "10 ohm"], neutral=True)
    v = 400 / SQRT3
    expected = v / 10 + v / 20 * cmath.rect(1, -2 * math.pi / 3) + v / 10 * cmath.rect(1, 2 * math.pi / 3)
    assert close(result["I_neutral_A"]["magnitude"], abs(expected)) and result["check"]["agrees"]
    balanced = circuits.unbalanced_star("400 V", ["10 ohm"] * 3, neutral=False)
    assert balanced["star_point_shift_V"]["magnitude"] < 1e-9


def test_network_dc_and_ac():
    from engine.domains.engineering.electrical import circuits

    dc = circuits.network([{"from": "a", "to": 0, "V": "10 V"}, {"from": "a", "to": "b", "R": "1 ohm"},
                           {"from": "b", "to": 0, "R": "1 ohm"}], frequency=0)
    assert close(dc["node_voltages_V"]["b"]["magnitude"], 5) and dc["check"]["agrees"]
    r, c = 1000.0, 1e-6
    corner = 1 / (2 * math.pi * r * c)
    ac = circuits.network([{"from": "in", "to": "0", "V": "10 V"}, {"from": "in", "to": "out", "R": r},
                           {"from": "out", "to": "0", "C": c}], frequency=corner)
    out = ac["node_voltages_V"]["out"]
    assert close(out["magnitude"], 10 / math.sqrt(2)) and close(out["angle_deg"], -45) and ac["check"]["agrees"]
    with pytest.raises(ValueError, match="no unique solution"):
        circuits.network([{"from": "a", "to": "b", "R": 1}, {"from": "c", "to": 0, "R": 1}], frequency=0)


def test_harmonics_list_and_samples():
    from engine.domains.engineering.electrical import circuits

    listed = circuits.harmonics(fundamental="10 A", harmonics=[[3, "20%"], [5, 1]])
    assert close(listed["THD_F_pct"], math.sqrt(2 ** 2 + 1) / 10 * 100)
    t = np.arange(1000) / 50_000
    wave = 10 * math.sqrt(2) * np.sin(2 * np.pi * 50 * t) + 2 * math.sqrt(2) * np.sin(2 * np.pi * 150 * t)
    sampled = circuits.harmonics(samples=list(wave), sample_rate="50000 Hz")
    assert close(sampled["THD_F_pct"], 20, rel=1e-6) and sampled["check"]["agrees"]


# --------------------------------------------------------------------------- #
# Machines, power electronics
# --------------------------------------------------------------------------- #

def test_transformer_motor_and_dc_machine():
    from engine.domains.engineering.electrical import machines

    tr = machines.transformer("630 kVA", "20 kV", "400 V", "1.1 kW", "6.5 kW", "6 %", i0="1.5 %", load=0.75, pf=0.9)
    p_out = 0.75 * 630e3 * 0.9
    assert close(tr["at_load"]["efficiency"], p_out / (p_out + 1100 + 0.75 ** 2 * 6500))
    assert close(tr["I_short_circuit_secondary_A"], 630e3 / (SQRT3 * 400) / 0.06)
    assert close(tr["max_efficiency_load_fraction"], math.sqrt(1100 / 6500)) and tr["check"]["agrees"]
    plate = machines.motor_nameplate("7.5 kW", "400 V", 0.9, 0.85, poles=4, speed="1450 rpm",
                                     starting_current_ratio=7)
    assert close(plate["I_rated_A"], 7500 / (0.9 * SQRT3 * 400 * 0.85))
    assert close(plate["torque_rated_Nm"], 7500 / (2 * math.pi * 1450 / 60)) and close(plate["slip"], 50 / 1500)
    assert close(plate["starting_current_A"]["star_delta"], plate["starting_current_A"]["direct_on_line"] / 3)
    # Chapman, Electric Machinery Fundamentals, example 6-5 (460 V, 4 poles, 60 Hz, s = 2.2 %)
    motor = machines.induction_motor("460 V", "0.641 ohm", "1.106 ohm", "0.332 ohm", "0.464 ohm", "26.3 ohm",
                                     poles=4, frequency="60 Hz", slip=0.022, mechanical_losses="1100 W")
    assert motor["I_line_A"] == pytest.approx(18.88, abs=0.05) and motor["power_factor"] == pytest.approx(0.833,
                                                                                                         abs=2e-3)
    assert motor["P_in_W"] == pytest.approx(12_530, rel=2e-3) and motor["check"]["agrees"]
    assert motor["efficiency"] == pytest.approx(0.837, abs=2e-3) and motor["P_out_W"] == pytest.approx(10_490, rel=3e-3)
    dc = machines.dc_motor("220 V", "0.5 ohm", k=1.2, I="20 A")
    assert close(dc["E_V"], 210) and close(dc["torque_Nm"], 24) and close(dc["speed_rpm"], 175 * 60 / (2 * math.pi))
    gen = machines.synchronous_generator("11 kV", "2 ohm", "10 MW", pf=0.8)
    assert gen["check"]["agrees"] and gen["excitation"].startswith("over-excited")


def test_rectifiers_and_converters():
    from engine.domains.engineering.electrical import machines

    bridge = machines.rectifier("three_bridge", "400 V")
    assert close(bridge["V_dc_average_V"], 3 * math.sqrt(2) / math.pi * 400) and bridge["check"]["agrees"]
    half = machines.rectifier("single_half", "230 V", alpha=60)
    assert close(half["V_dc_average_V"], math.sqrt(2) * 230 / (2 * math.pi) * 1.5) and half["check"]["agrees"]
    assert machines.rectifier("three_bridge", "400 V", alpha=120)["V_dc_average_V"] < 0
    buck = machines.dc_dc("buck", "12 V", "100 kHz", Vout="5 V", L="22 uH", C="100 uF", Iout="2 A")
    assert close(buck["duty"], 5 / 12) and close(buck["inductor_ripple_A"], (12 - 5) * (5 / 12) / (22e-6 * 1e5))
    assert buck["continuous_conduction"] and buck["check"]["agrees"]
    boost = machines.dc_dc("boost", "5 V", "500 kHz", Vout="12 V")
    assert close(boost["duty"], 1 - 5 / 12)
    with pytest.raises(ValueError, match="cannot give"):
        machines.dc_dc("buck", "5 V", "100 kHz", Vout="12 V")


# --------------------------------------------------------------------------- #
# Installations
# --------------------------------------------------------------------------- #

def test_ampacity_drop_and_section():
    from engine.domains.engineering.electrical import installations

    base = installations.ampacity(2.5, "C", "PVC", 2)
    assert base["Iz_A"] == 27 and base["check"]["agrees"]
    hot = installations.ampacity("2.5 mm2", "C", "PVC", 2, "40 °C", grouped=3)
    assert close(hot["Iz_A"], 27 * math.sqrt(30 / 40) * 0.7)
    assert installations.ampacity(4, "B1", "XLPE", 3)["Iz_A"] == 37
    drop = installations.voltage_drop("30 m", 2.5, "230 V", current="16 A", pf=1.0)
    r70 = 0.017241 * (1 + 0.00393 * 50) / 2.5 * 1000
    assert close(drop["drop_V"], 2 * 16 * 0.030 * r70) and drop["within_limit"] and drop["check"]["agrees"]
    section = installations.cable_section("20 A", "40 m", protective_device="20 A")
    assert section["section_mm2"] == 4 and section["candidates"][1]["rejected"].startswith("drop")


def test_protection_short_circuit_and_contacts():
    from engine.domains.engineering.electrical import installations

    ok = installations.protection("14 A", "16 A", "24 A", section=2.5, let_through_I2t=30_000)
    assert ok["coordinated"] and close(ok["k2S2_A2s"], (115 * 2.5) ** 2)
    bad = installations.protection("20 A", "25 A", "24 A")
    assert not bad["coordinated"] and "In ≤ Iz" in bad["warnings"][0]
    stiff = installations.short_circuit("400 V", transformer_S="630 kVA", transformer_uk=6, transformer_Pk="6.5 kW",
                                        network_Sk="1000000 MVA")
    bound = 1.05 * 630e3 / (SQRT3 * 400) / 0.06
    assert stiff["check"]["agrees"] and stiff["Ik3_max_A"] == pytest.approx(bound, rel=2e-3)
    line = installations.short_circuit("400 V", transformer_S="630 kVA", transformer_uk=6,
                                       cables=[{"length": "30 m", "section": 2.5}])
    assert line["Ik1_min_phase_PE_A"] < line["Ik3_max_A"] < stiff["Ik3_max_A"]
    home = installations.short_circuit(source_Ik="6 kA", source_phases=1, cables=[{"length": "25 m", "section": 2.5}])
    assert "Ik1_max_phase_neutral_A" in home and "Ik3_max_A" not in home
    tt = installations.indirect_contact("TT", RA="80 ohm", IDn="30 mA")
    assert tt["protected"] and close(tt["touch_voltage_V"], 2.4)
    unsafe = installations.indirect_contact("TT", RA="2000 ohm", IDn="30 mA")
    assert unsafe["protected"] is False and "unsafe" in unsafe["warnings"][0]
    tn = installations.indirect_contact("TN", Zs="0.8 ohm", In="16 A", curve="C")
    assert close(tn["max_Zs_ohm"], 230 / 160) and tn["protected"]
    rod = installations.earth_rod("100 ohmm", "1.5 m", "16 mm")
    assert close(rod["R_ohm"], 100 / (2 * math.pi * 1.5) * (math.log(8 * 1.5 / 0.016) - 1))
    assert installations.mcb_trip("16 A", "200 A", "C")["zone"].startswith("instantaneous trip")
    assert installations.selectivity({"curve": "C", "In": "63 A"}, {"curve": "C", "In": "16 A"}, Ik="250 A")[
        "selective"]
    assert not installations.selectivity({"IDn": "300 mA"}, {"IDn": "30 mA"})["selective"]      # not type S
    assert installations.selectivity({"IDn": "300 mA", "type": "S"}, {"IDn": "30 mA"})["selective"]
    for result in (ok, stiff, tt, rod):
        assert "DM 37/2008" in result["design_note"]


# --------------------------------------------------------------------------- #
# Grids
# --------------------------------------------------------------------------- #

def test_per_unit_lines_and_models():
    from engine.domains.engineering.electrical import grid

    pu = grid.per_unit(100, 20, Z="4 ohm", Z_pu=0.06, old_base_MVA=50, old_base_kV=20)
    assert close(pu["Z_base_ohm"], 4) and close(pu["Z_pu"], 1) and close(pu["Z_pu_new_base"], 0.12)
    line = grid.line_parameters("28 mm", "10 m")
    r = 0.014
    assert close(line["L_mH_per_km"], 2e-7 * math.log(10 / (r * math.exp(-0.25))) * 1e6)
    assert close(line["C_nF_per_km"], 2 * math.pi * 8.8541878128e-12 / math.log(10 / r) * 1e12)
    assert line["check"]["agrees"]
    model = grid.line_model("300 km", "0.03 ohm/km", "0.32 ohm/km", "380 kV", "800 MW", B=3.5, pf=0.95)
    assert model["model"] == "long" and model["check"]["agrees"] and model["losses_W"] > 0


def test_load_flow_two_bus_analytic():
    from engine.domains.engineering.electrical import grid

    result = grid.load_flow([{"id": 1, "type": "slack", "V": 1.0}, {"id": 2, "type": "pq", "Pd": 50}],
                            [{"from": 1, "to": 2, "r": 0, "x": 0.1}], base_MVA=100)
    delta = math.asin(0.5 * 0.1 * 2) / 2              # P = V2·sin δ / x with V2 = cos δ (Q2 = 0)
    bus2 = result["buses"][1]
    assert result["converged"] and result["check"]["agrees"]
    assert close(bus2["V_pu"], math.cos(delta), rel=1e-8) and close(bus2["angle_deg"], -math.degrees(delta), rel=1e-8)
    assert close(result["losses_MW"], 0, absolute=1e-6)


def test_fault_droop_and_stability():
    from engine.domains.engineering.electrical import grid

    fault = grid.fault([{"id": "G"}, {"id": "F"}], [{"from": "G", "to": "F", "x": 0.1}], "F",
                       [{"bus": "G", "x": 0.2}], base_MVA=100, base_kV=132)
    assert close(fault["I_fault_pu"], 1 / 0.3) and fault["check"]["agrees"]
    assert close(fault["I_fault_kA"], 1 / 0.3 * 100e6 / (SQRT3 * 132e3) / 1e3)
    droop = grid.droop([{"P_rated": 500, "droop": 5}, {"P_rated": 300, "droop": 4}], 100)
    assert close(droop["delta_f_Hz"], -100 / 350) and droop["check"]["agrees"]
    stab = grid.stability(0.8, 2.0, 5.0, clearing_time="0.1 s")
    d0 = math.asin(0.4)
    dmax = math.pi - d0
    dcr = math.acos((0.8 * (dmax - d0) + 2.0 * math.cos(dmax)) / 2.0)
    assert close(math.radians(stab["critical_clearing_angle_deg"]), dcr) and stab["check"]["agrees"]
    assert stab["stable"] is True


# --------------------------------------------------------------------------- #
# Plants and economics
# --------------------------------------------------------------------------- #

def test_lcoe_thermal_cogeneration_hydro_wind_merit():
    from engine.domains.engineering.electrical import plants

    result = plants.lcoe(1e6, 25, "5 %", capacity="1 MW", capacity_factor="15 %", fixed_om=15_000)
    r, n, energy = 0.05, 25, 1314.0
    crf = r * (1 + r) ** n / ((1 + r) ** n - 1)
    assert close(result["LCOE_per_MWh"], (1e6 * crf + 15_000) / energy) and result["check"]["agrees"]
    gas = plants.thermal_plant("400 MW", efficiency="55 %", fuel="natural_gas")
    assert close(gas["CO2_kg_per_MWh_e"], 56.1 * 3.6 / 0.55) and close(gas["heat_rate_kJ_per_kWh"], 3600 / 0.55)
    chp = plants.cogeneration("1000 MWh", "1200 MWh", "2800 MWh", 0.525, 0.92, "500 kW")
    pes = 1 - 1 / ((1200 / 2800) / 0.92 + (1000 / 2800) / 0.525)
    assert close(chp["PES"], pes) and chp["high_efficiency"] and chp["check"]["agrees"]
    assert close(plants.hydro("2 m3/s", "50 m")["electric_power_W"], 1000 * 9.80665 * 2 * 50 * 0.85)
    wind = plants.wind("100 m", wind_speed="8 m/s", cp=0.4)
    assert close(wind["at_speed"]["power_W"], 0.5 * 1.225 * math.pi * 50 ** 2 * 8 ** 3 * 0.4)
    assert "Betz" in plants.wind("100 m", wind_speed="8 m/s", cp=0.7)["warnings"][0]
    annual = plants.wind("100 m", power_curve=[[3, 0], [5, 300], [8, 1200], [11, 2500], [25, 2500]],
                         mean_speed="7 m/s")
    assert annual["check"]["agrees"] and 0 < annual["annual"]["capacity_factor"] < 1
    merit = plants.merit_order([{"name": "nuclear", "capacity": 1000, "marginal_cost": 10},
                                {"name": "ccgt", "capacity": 800, "marginal_cost": 80}], [900, 1500, 2000])
    assert merit["periods"][0]["clearing_price"] == 10 and merit["periods"][1]["clearing_price"] == 80
    assert merit["periods"][2]["unserved_MW"] == 200 and not merit["periods"][2]["check"]["agrees"]


# --------------------------------------------------------------------------- #
# Home energy
# --------------------------------------------------------------------------- #

def test_italian_bands_and_holidays():
    from engine.domains.engineering.electrical import home

    assert home.easter(2025) == date(2025, 4, 20) and home.easter(2026) == date(2026, 4, 5)
    assert home.easter(2027) == date(2027, 3, 28)
    cases = {"2026-10-12T12:00": "F1", "2026-10-12T07:30": "F2", "2026-10-12T19:00": "F2",
             "2026-10-12T23:30": "F3", "2026-10-10T10:00": "F2", "2026-10-10T23:00": "F3",
             "2026-10-11T12:00": "F3", "2026-04-06T12:00": "F3", "2026-12-25T12:00": "F3", "2026-12-08T10:00": "F3"}
    for when, band in cases.items():
        assert home.tariff_band(when)["band"] == band, when
    assert home.tariff_band("2026-04-06T12:00")["holiday"] == "Easter Monday"


def test_consumption_offers_and_battery():
    from engine.domains.engineering.electrical import home

    monday = datetime(2026, 9, 7)                     # a week with no holidays
    week = [(monday + timedelta(hours=h), 1.0) for h in range(168)]
    result = home.consumption(week)
    assert result["by_band_kWh"] == {"F1": 55.0, "F2": 41.0, "F3": 72.0} and result["check"]["agrees"]
    offers = home.compare_offers([{"name": "A", "price": 0.12, "fixed_per_month": 8},
                                  {"name": "B", "F1": 0.14, "F23": 0.10, "fixed_per_month": 10}],
                                 F1=800, F2=700, F3=1200)
    totals = {row["name"]: row["total"] for row in offers["ranking"]}
    assert close(totals["A"], 2700 * 0.12 + 96) and close(totals["B"], 800 * 0.14 + 1900 * 0.10 + 120)
    plain = home.self_consumption([2, 0], [1, 1])
    assert plain["exported_kWh"] == 1 and plain["imported_kWh"] == 1 and plain["check"]["agrees"]
    stored = home.self_consumption([2, 0], [1, 1], battery_kWh=10, round_trip_efficiency=1.0, min_soc=0)
    assert stored["imported_kWh"] == 0 and stored["from_battery_kWh"] == 1 and stored["check"]["agrees"]


def test_payback_ev_heat_pump_and_pv():
    from engine.domains.engineering.electrical import home

    plain = home.payback(5000, 10, annual_savings=1000, degradation=0, discount_rate=0)
    assert close(plain["simple_payback_years"], 5) and close(plain["NPV"], 5000) and plain["check"]["agrees"]
    ev = home.ev_charging(60, "20 %", "80 %", 7.4, meter_kW=6, other_load_kW=1.5, energy_price=0.25)
    assert close(ev["energy_from_grid_kWh"], 40) and close(ev["charging_power_kW"], 5.1) and ev["limited_by"] == "meter"
    hp = home.heat_pump(12_000, 3.5, 0.25, 1.1, flow_temperature="35 °C", outdoor_temperature="0 °C")
    assert close(hp["heat_pump"]["electricity_kWh"], 12_000 / 3.5) and close(hp["carnot_COP"], 308.15 / 35)
    assert close(hp["boiler"]["gas_Sm3"], 12_000 / 0.9 / 9.59)
    estimate = home.pv_estimate(6, monthly_irradiation=[100] * 12, performance_ratio=0.8)
    assert close(estimate["annual_kWh"], 6 * 1200 * 0.8)


def test_solar_position_reference_values():
    from engine.domains.engineering.electrical.home import solar_position

    times = np.array(["2026-03-20T11:00:00", "2026-06-21T06:00:00"], dtype="datetime64[s]")
    zenith, azimuth = solar_position(times, 45.0, 15.0)
    # reference: astropy get_sun + AltAz (no refraction) for the same instants and place
    assert zenith[0] == pytest.approx(45.0939, abs=0.03) and azimuth[0] == pytest.approx(177.3705, abs=0.05)
    assert zenith[1] == pytest.approx(63.6207, abs=0.03) and azimuth[1] == pytest.approx(82.4203, abs=0.05)


def _weather_year(latitude=45.0, longitude=10.0):
    from engine.domains.engineering.electrical.home import solar_position

    times = np.arange(np.datetime64("2026-01-01T00:30"), np.datetime64("2027-01-01T00:30"), np.timedelta64(1, "h"))
    zenith, _ = solar_position(times, latitude, longitude)
    up = zenith < 90
    dni = np.where(up, 700.0, 0.0)
    dhi = np.where(up, 100.0, 0.0)
    ghi = dni * np.clip(np.cos(np.radians(zenith)), 0, None) + dhi
    return {"times_utc": times, "ghi": ghi, "dni": dni, "dhi": dhi, "temperature": np.full(times.size, 25.0),
            "latitude": latitude, "longitude": longitude, "timezone_hours": 0.0, "source": "synthetic"}


def test_pv_simulation_flat_plane_equals_horizontal():
    from engine.domains.engineering.electrical import home

    weather = _weather_year()
    flat = home.pv_simulation(weather, 3, tilt=0, losses=0.1, temperature_coefficient=0.0)
    assert close(flat["annual_kWh"], 3 * weather["ghi"].sum() / 1000 * 0.9, rel=1e-9) and flat["check"]["agrees"]
    south = home.pv_simulation(weather, 3, tilt=30, azimuth=0, losses=0.1, temperature_coefficient=0.0)
    north = home.pv_simulation(weather, 3, tilt=30, azimuth=180, losses=0.1, temperature_coefficient=0.0)
    assert south["annual_kWh"] > flat["annual_kWh"] > north["annual_kWh"]
    clipped = home.pv_simulation(weather, 3, tilt=30, inverter_power=1.5)
    assert clipped["clipped_kWh"] > 0 and clipped["annual_kWh"] < south["annual_kWh"]


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def test_meter_files_wide_long_and_home_assistant(tmp_path):
    from engine.domains.engineering.electrical import files

    wide = tmp_path / "curva_di_carico.csv"
    head = "Giorno;" + ";".join(f"{h:02d}:00-{h + 1:02d}:00" for h in range(24))
    wide.write_text("\n".join([head] + [f"{d:02d}/09/2026;" + ";".join("0,250" for _ in range(24))
                                        for d in range(7, 14)]))
    read = files.read_series(wide)
    assert read["layout"] == "one row per day" and read["rows"] == 168
    assert read["series"][0] == (datetime(2026, 9, 7, 0, 0), 0.25) and sum(v for _, v in read["series"]) == 42
    quarter = tmp_path / "quarter.csv"
    quarter.write_text("\n".join(["Data;" + ";".join(f"q{i}" for i in range(96))] +
                                 ["07/09/2026;" + ";".join("0,1" for _ in range(96))]))
    q = files.read_series(quarter)
    assert q["rows"] == 96 and q["series"][1][0] == datetime(2026, 9, 7, 0, 15)
    long = tmp_path / "long.csv"
    long.write_text("\n".join(["POD;Data;Ora;Valore (kWh)"] +
                              [f"IT001E;0{7 + i // 24}/09/2026;{i % 24 + 1};0,5" for i in range(48)]))
    rows = files.read_series(long)
    assert rows["rows"] == 48 and rows["series"][0] == (datetime(2026, 9, 7, 0, 0), 0.5)
    assert rows["series"][-1][0] == datetime(2026, 9, 8, 23, 0)
    ha = tmp_path / "history.csv"
    ha.write_text("\n".join(["entity_id,state,last_changed"] +
                            [f"sensor.energy,{100 + 0.5 * i:.1f},2026-09-07T{i:02d}:00:00.000Z" for i in range(24)]))
    cumulative = files.read_series(ha, tz="UTC")
    assert cumulative["values"] == "cumulative_kWh" and cumulative["rows"] == 23
    assert cumulative["series"][0] == (datetime(2026, 9, 7, 0, 0), 0.5)
    power = tmp_path / "power.csv"
    power.write_text("\n".join(["entity_id,state,last_changed"] +
                               [f"sensor.power,{500 if i % 2 else 1500},2026-09-07T{i:02d}:00:00Z" for i in range(5)]))
    with pytest.raises(ValueError, match="say what the state is"):
        files.read_series(power)
    integrated = files.read_series(power, values="power_W", tz="UTC")
    assert [v for _, v in integrated["series"]] == [1.5, 0.5, 1.5, 0.5]


def test_weather_files_epw_and_pvgis(tmp_path):
    from engine.domains.engineering.electrical import files

    epw = tmp_path / "site.epw"
    header = ["LOCATION,Bologna,ER,ITA,IGDG,161400,44.53,11.30,1.0,49.0"] + [f"HEADER {i}" for i in range(7)]
    rows = [f"2026,6,21,{h},60,flags,{20 + h * 0.1:.1f},10,50,101325,0,0,300,{max(0, 800 - 70 * abs(h - 13))},"
            f"{max(0, 600 - 50 * abs(h - 13))},{100 if 6 <= h <= 20 else 0}" for h in range(1, 25)]
    epw.write_text("\n".join(header + rows))
    data = files.read_weather(epw)
    assert data["latitude"] == 44.53 and data["times_utc"][0] == np.datetime64("2026-06-20T23:30")
    assert data["summary"]["hours"] == 24 and data["ghi"][12] == 800
    pvgis = tmp_path / "pvgis_tmy.csv"
    lines = ["Latitude (decimal degrees): 45.000", "Longitude (decimal degrees): 8.000", "Elevation (m): 245",
             "time(UTC),T2m,RH,G(h),Gb(n),Gd(h),IR(h),WS10m,WD10m,SP"]
    lines += [f"20070101:{h:02d}00,{h:.1f},80,{100 if 8 <= h <= 16 else 0},{300 if 8 <= h <= 16 else 0},"
              f"{50 if 8 <= h <= 16 else 0},250,2,180,100000" for h in range(24)]
    lines += ["", "T2m: 2-m air temperature (degree Celsius)"]
    pvgis.write_text("\n".join(lines))
    tmy = files.read_weather(pvgis)
    assert tmy["latitude"] == 45.0 and tmy["times_utc"].size == 24 and tmy["summary"]["GHI_kWh_m2"] == 0.9


def test_matpower_and_qet(tmp_path):
    from engine.domains.engineering.electrical import files, grid
    from engine.formats.common.safety import UnsafeDocument  # noqa: F401  (the reader maps it to a clear error)

    case = tmp_path / "case2.m"
    case.write_text("function mpc = case2\nmpc.baseMVA = 100;\n%% bus data\nmpc.bus = [\n"
                    "\t1\t3\t0\t0\t0\t0\t1\t1\t0\t230\t1\t1.1\t0.9;\n\t2\t1\t50\t0\t0\t0\t1\t1\t0\t230\t1\t1.1\t0.9;\n];\n"
                    "mpc.gen = [\n\t1\t0\t0\t300\t-300\t1\t100\t1\t250\t10;\n];\n"
                    "mpc.branch = [\n\t1\t2\t0\t0.1\t0\t250\t250\t250\t0\t0\t1\t-360\t360;\n];\n")
    buses, branches, base = grid.matpower_case(files.read_matpower(case))
    flow = grid.load_flow(buses, branches, base)
    assert flow["converged"] and close(flow["buses"][1]["V_pu"], math.cos(math.asin(0.1) / 2), rel=1e-8)
    assert close(flow["buses"][1]["V_kV"], 230 * math.cos(math.asin(0.1) / 2), rel=1e-8)
    qet = tmp_path / "quadro.qet"
    qet.write_text('<project title="Quadro" version="0.80"><diagram title="Generale" folio="1"><elements>'
                   '<element type="embed://import/breaker.elmt"><elementInformations><elementInformation '
                   'name="label">Q1</elementInformation></elementInformations></element></elements><conductors>'
                   '<conductor num="1"/></conductors></diagram><collection><category name="import"><element '
                   'name="breaker.elmt"><definition type="element"><names><name lang="en">Circuit breaker</name>'
                   '</names></definition></element></category></collection></project>')
    summary = files.read_qet(qet)
    assert summary["element_types"] == {"Circuit breaker": 1} and summary["labels"] == ["Q1"]
    assert summary["total_conductors"] == 1
    bomb = tmp_path / "bomb.qet"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "aaaa">]><project>&a;</project>')
    with pytest.raises(ValueError, match="entity"):
        files.read_qet(bomb)


def test_pvgis_urls_and_answer():
    from engine.domains.engineering.electrical import pvgis

    url = pvgis.pvcalc_url("https://re.jrc.ec.europa.eu/api/v5_3", 44.5, 11.3, 6, 14, 30, -10)
    assert "PVcalc?" in url and "peakpower=6" in url and "aspect=-10" in url and "angle=30" in url
    assert "optimalangles=1" in pvgis.pvcalc_url("https://x/api", 44.5, 11.3, 6, optimal=True)
    assert pvgis.tmy_url("https://x/api", 44.5, 11.3).startswith("https://x/api/tmy?lat=44.50000")
    answer = {"inputs": {"meteo_data": {"radiation_db": "PVGIS-SARAH3", "year_min": 2005, "year_max": 2023}},
              "outputs": {"monthly": {"fixed": [{"month": m, "E_m": 500.0, "H(i)_m": 120.0} for m in range(1, 13)]},
                          "totals": {"fixed": {"E_y": 6000.0, "H(i)_y": 1440.0, "SD_y": 200.0, "l_total": -20.0}}}}
    parsed = pvgis.parse_pvcalc(json.loads(json.dumps(answer)))
    assert parsed["annual_kWh"] == 6000 and parsed["monthly_kWh"]["Jul"] == 500 and parsed["check"]["agrees"]
    with pytest.raises(ValueError, match="unexpected PVGIS answer: bad"):
        pvgis.parse_pvcalc({"message": "bad"})
