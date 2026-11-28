"""
The engine of the Agriculture & Garden agent (engine/domains/everyday/agriculture): every number checked against an independent
value — the FAO-56 worked examples (Allen et al. 1998: examples 8, 17, 18, 19, 20), hand computations of the
balances and the stoichiometry, numerical integration for the single-sine degree days — plus the readers (station
exports, soil reports, parcels), the lists (organic per version, quarantine pests), the registers and the files.
"""

from __future__ import annotations

import json
import math
from datetime import date, timedelta

import pytest

from engine.domains.everyday.agriculture import AgricultureError


# --------------------------------------------------------------------------- #
# FAO-56 ET0: the paper's worked examples
# --------------------------------------------------------------------------- #

def test_extraterrestrial_radiation_example_8():
    from engine.domains.everyday.agriculture import et0

    assert et0.extraterrestrial_radiation(-20, 246) == pytest.approx(32.2, abs=0.05)
    assert et0.daylight_hours(-20, 246) == pytest.approx(11.7, abs=0.05)


def test_auxiliary_equations():
    from engine.domains.everyday.agriculture import et0

    assert et0.pressure(1800) == pytest.approx(81.8, abs=0.05)            # FAO-56 example 2
    assert et0.psychrometric_constant(81.8) == pytest.approx(0.054, abs=0.0005)
    assert et0.svp(24.5) == pytest.approx(3.075, abs=0.002)               # example 3: e°(24.5) = 3.075 kPa
    assert et0.svp(15) == pytest.approx(1.705, abs=0.002)
    assert et0.wind_at_2m(3.2, 10) == pytest.approx(2.4, abs=0.01)        # example 14: 3.2 m/s at 10 m -> 2.4


def test_daily_et0_example_18_uccle():
    from engine.domains.everyday.agriculture import et0

    result = et0.et0_daily(21.5, 12.3, 50.80, 100, "2026-07-06", sunshine_hours=9.25, rh_max=84, rh_min=63,
                           wind=2.78, wind_height=10)
    assert result["et0_mm_day"] == pytest.approx(3.88, abs=0.02)
    step = result["intermediate"]
    assert step["ra_mj"] == pytest.approx(41.09, abs=0.02) and step["rn_mj"] == pytest.approx(13.28, abs=0.05)
    assert step["ea_kpa"] == pytest.approx(1.409, abs=0.002) and step["u2_ms"] == pytest.approx(2.078, abs=0.005)
    assert step["rnl_mj"] == pytest.approx(3.71, abs=0.02)
    assert "ea from RHmax and RHmin (eq. 17)" in result["assumptions"]


def test_monthly_et0_example_17_bangkok():
    from engine.domains.everyday.agriculture import et0

    g = et0.soil_heat_flux_monthly(30.2, 29.2)
    assert g == pytest.approx(0.14)
    result = et0.et0_daily(34.8, 25.6, 13.73, 2, 105, sunshine_hours=8.5, ea=2.85, wind=2, g=g)
    assert result["et0_mm_day"] == pytest.approx(5.72, abs=0.02)
    assert result["intermediate"]["rs_mj"] == pytest.approx(22.65, abs=0.05)


def test_hourly_et0_example_19():
    from engine.domains.everyday.agriculture import et0

    latitude = 16 + 13 / 60
    day = et0.et0_hourly(38, 52, 3.3, latitude, 16.25, 15, 8, 274, 14.5, rs=2.450)
    assert day["et0_mm_hour"] == pytest.approx(0.63, abs=0.01)
    assert day["intermediate"]["ra_mj"] == pytest.approx(3.543, abs=0.005)
    night = et0.et0_hourly(28, 90, 1.9, latitude, 16.25, 15, 8, 274, 2.5)
    assert night["et0_mm_hour"] == pytest.approx(0.0, abs=0.01) and night["intermediate"]["ra_mj"] == 0


def test_missing_data_example_20_and_hargreaves():
    from engine.domains.everyday.agriculture import et0

    result = et0.et0_daily(26.6, 14.8, 45.72, 200, 196)
    assert result["et0_mm_day"] == pytest.approx(4.56, abs=0.03)
    assert result["intermediate"]["rs_mj"] == pytest.approx(22.29, abs=0.05)
    assert any("Tmin" in a for a in result["assumptions"]) and any("u2 = 2" in a for a in result["assumptions"])
    assert et0.hargreaves(26.6, 14.8, 45.72, 196)["et0_mm_day"] == pytest.approx(5.0, abs=0.05)
    with pytest.raises(AgricultureError):
        et0.et0_daily(10, 20, 45, 0, 100)


# --------------------------------------------------------------------------- #
# Crop tables, Kc curve, soil water
# --------------------------------------------------------------------------- #

def test_crop_tables_and_aliases():
    from engine.domains.everyday.agriculture import crops

    olive = crops.crop_info("ulivo")
    assert (olive["kc_ini"], olive["kc_mid"], olive["kc_end"]) == (0.65, 0.70, 0.70)
    assert olive["root_depth_m"] == [1.2, 1.7] and olive["depletion_fraction_p"] == 0.65
    assert olive["stages"][0]["total"] == 270
    assert crops.crop_info("vigneto")["kc_mid"] == 0.70 and crops.crop_info("pomodoro")["kc_mid"] == 1.15
    assert set(crops.KC) == set(crops.ROOTS)
    with pytest.raises(AgricultureError, match="not in the FAO-56 tables"):
        crops.crop_key("mandrake")


def test_kc_curve_interpolation_and_climate_adjustment():
    from engine.domains.everyday.agriculture import crops

    curve = crops.kc_curve("tomato", "2026-04-15", [30, 40, 45, 30], days=["2026-04-20", "2026-06-04",
                                                                        "2026-07-01", "2026-08-10"])
    kc = {row["date"]: (row["kc"], row["stage"]) for row in curve["kc"]}
    assert kc["2026-04-20"] == (0.6, "initial")
    assert kc["2026-06-04"][1] == "development" and kc["2026-06-04"][0] == pytest.approx(0.6 + 20 / 40 * 0.55, abs=1e-3)
    assert kc["2026-07-01"] == (1.15, "mid-season")
    # eq. 62: Kc mid + [0.04 (u2 - 2) - 0.004 (RHmin - 45)] (h / 3)^0.3
    expected = 1.15 + (0.04 * (3 - 2) - 0.004 * (30 - 45)) * (0.6 / 3) ** 0.3
    assert crops.adjust_for_climate(1.15, 3, 30, 0.6) == pytest.approx(expected)
    assert crops.adjusted_p(0.4, 8) == pytest.approx(0.28) and crops.adjusted_p(0.4, 30) == 0.1


def test_water_balance_by_hand():
    from engine.domains.everyday.agriculture import water

    days = [{"date": f"2026-07-0{i}", "et0": 5, "rain": 0} for i in range(1, 8)]
    result = water.water_balance(days, "tomato", texture="loam", root_depth_m=0.5, kc_fixed=1.0, area_m2=100,
                                 plants=40)
    assert result["summary"]["taw_mm"] == pytest.approx(65.0)           # 1000 x (0.25 - 0.12) x 0.5
    irrigations = [d for d in result["days"] if d.get("irrigate_net_mm")]
    assert [d["date"] for d in irrigations] == ["2026-07-06"]
    assert irrigations[0]["irrigate_net_mm"] == 30.0 and irrigations[0]["irrigate_gross_mm"] == 33.3
    assert irrigations[0]["irrigate_litres_area"] == pytest.approx(3333, abs=1)
    rainy = water.water_balance([{"date": "2026-07-01", "et0": 4, "rain": 1.5},
                                 {"date": "2026-07-02", "et0": 4, "rain": 20}], "tomato", texture="loam",
                                root_depth_m=0.5, kc_fixed=1.0, initial_depletion_mm=10)
    first, second = rainy["days"]
    assert first["effective_rain_mm"] == 0 and first["depletion_end_mm"] == 14.0      # 1.5 mm intercepted
    assert second["deep_percolation_mm"] == pytest.approx(2.0) and second["depletion_end_mm"] == 0
    stressed = water.water_balance([{"date": "2026-07-01", "et0": 5, "rain": 0}], "tomato", texture="loam",
                                   root_depth_m=0.5, kc_fixed=1.0, initial_depletion_mm=50, auto_irrigate=False)
    p = 0.40
    assert stressed["days"][0]["ks"] == pytest.approx((65 - 50) / ((1 - p) * 65), abs=1e-3)   # eq. 84
    assert water.irrigation_volume(10, 100, 20, 2, 4)["run_time_minutes"] == pytest.approx(375.0)
    assert water.soil_water("franco")["texture"] == "loam"
    with pytest.raises(AgricultureError):
        water.soil_water("moon dust")


# --------------------------------------------------------------------------- #
# Thermal time, indices, risk rules
# --------------------------------------------------------------------------- #

def _sine_reference(tmax, tmin, base, upper, steps=200_000):
    mean, amp = (tmax + tmin) / 2, (tmax - tmin) / 2
    top = upper if upper is not None else float("inf")
    return sum(min(max(mean + amp * math.sin(2 * math.pi * i / steps), base), top) - base
               for i in range(steps)) / steps


@pytest.mark.parametrize("tmax, tmin, base, upper", [(30, 5, 10, 25), (24, 12, 10, None), (34, 18, 10, 30),
                                                     (12, 2, 10, None), (35, 20, 9, 30)])
def test_single_sine_degree_days_against_integration(tmax, tmin, base, upper):
    from engine.domains.everyday.agriculture import thermal

    assert thermal.degree_day(tmax, tmin, base, upper, "sine") == pytest.approx(
        _sine_reference(tmax, tmin, base, upper), abs=0.01)


def test_gdd_methods_and_target():
    from engine.domains.everyday.agriculture import thermal

    rows = [{"date": f"2026-06-0{i}", "tmax": tmax, "tmin": tmin}
            for i, (tmax, tmin) in enumerate([(30, 16), (28, 14), (25, 11), (8, 2)], 1)]
    result = thermal.gdd_series(rows, 10, method="average", target=30)
    assert result["total_gdd"] == 32.0 and result["target_reached_on"] == "2026-06-03"
    assert thermal.degree_day(34, 8, 10, 30, "modified") == pytest.approx((30 + 10) / 2 - 10)   # 86/50 rule
    assert thermal.degree_day(34, 8, 10, None, "average") == pytest.approx(11)


def test_winkler_huglin_chilling():
    from engine.domains.everyday.agriculture import thermal

    start = date(2025, 4, 1)
    rows = [{"date": (start + timedelta(days=i)).isoformat(), "tmax": 26.0, "tmin": 14.0} for i in range(214)]
    winkler = thermal.winkler(rows, 43.8, 2025)
    assert winkler["winkler_index"] == pytest.approx(214 * 10) and winkler["region"] == "IV" and winkler["complete"]
    huglin = thermal.huglin(rows, 43.8, 2025)
    assert huglin["k"] == 1.03
    assert huglin["huglin_index"] == pytest.approx(183 * ((20 - 10) + (26 - 10)) / 2 * 1.03, abs=0.1)
    assert huglin["class"] == "HI+2 warm"
    hours = [{"temperature": t} for t in (0, 2, 5, 10, 14, 17, 20)]
    chill = thermal.chilling(hours)
    assert chill["weinberger_hours"] == 3 and chill["utah_chill_units"] == 0.5


def test_frost_statistics():
    from engine.domains.everyday.agriculture import thermal

    rows = []
    for year, last, first in ((2023, date(2023, 3, 20), date(2023, 11, 25)), (2024, date(2024, 4, 5),
                                                                             date(2024, 11, 10))):
        day = date(year, 1, 1)
        while day.year == year:
            frost = day <= last or day >= first
            rows.append({"date": day.isoformat(), "tmin": -1.0 if frost else 5.0})
            day += timedelta(days=1)
    result = thermal.frost_statistics(rows)
    assert result["years"] == [2023, 2024]
    assert result["last_spring_frost"]["latest"] == "04-05" and result["last_spring_frost"]["earliest"] == "03-20"
    assert result["first_autumn_frost"]["earliest"] == "11-10"
    with pytest.raises(AgricultureError):
        thermal.frost_statistics(rows[:100])


def test_downy_mildew_olive_fly_and_spray_windows():
    from engine.domains.everyday.agriculture import risk

    days = [{"date": "2026-05-01", "tmean": 12, "rain": 6}, {"date": "2026-05-02", "tmean": 12, "rain": 5},
            {"date": "2026-05-03", "tmean": 8, "rain": 15}]
    result = risk.downy_mildew_310(days, shoots_cm=15)
    assert result["infection_possible_days"] == ["2026-05-02"]
    assert risk.downy_mildew_310(days, shoots_cm=5)["infection_possible_days"] == []
    assert "assumed met" in " ".join(risk.downy_mildew_310(days)["notes"])
    fly = risk.olive_fly([{"date": "2026-07-01", "tmax": 36, "tmin": 22}, {"date": "2026-07-02", "tmax": 25,
                                                                          "tmin": 15}])
    assert fly["hot_days_tmax_35"] == ["2026-07-01"] and fly["degree_days"] > 0
    hours = [{"time": f"2026-05-01T{h:02d}:00", "temperature": 18, "rh": 60, "wind": 2.0, "gust": 3,
              "rain": 1.0 if h == 10 else 0} for h in range(12)]
    hours[1]["wind"] = 5.0
    windows = risk.spray_windows(hours, 1.0, 3.0, 25, 5, 40, 2)
    assert windows["windows"][0] == {"from": "2026-05-01T00:00", "hours": 1, "to": "2026-05-01T00:00"}
    covered = {f"2026-05-01T{h:02d}:00" for h in range(12)} - {b["time"] for b in windows["blocked_examples"]}
    assert not covered & {"2026-05-01T08:00", "2026-05-01T09:00", "2026-05-01T10:00"}   # rain at 10:00, 2 h ahead
    assert "2026-05-01T11:00" in covered and windows["suitable_hours"] == 8
    assert any("rain within" in " ".join(b["why"]) for b in windows["blocked_examples"])


# --------------------------------------------------------------------------- #
# Treatments and lists
# --------------------------------------------------------------------------- #

def test_dose_maths():
    from engine.domains.everyday.agriculture import treatments

    result = treatments.dose(0.5, dose_per_ha=2.5, dose_unit="kg", water_l_per_ha=1000, tank_l=200, copper_percent=20)
    assert result["total_product"] == 1.25 and result["product_per_full_tank"] == 0.5
    assert result["tanks"] == 2.5 and result["full_tanks"] == 2 and result["last_tank_product"] == 0.25
    assert result["metallic_copper_kg"] == 0.25 and "label" in result["notes"][0]
    per_hl = treatments.dose(2, concentration_per_hl=250, concentration_unit="mL", reference_water_l_per_ha=1000)
    assert per_hl["dose_per_ha"] == 2.5 and per_hl["unit"] == "L" and per_hl["total_product"] == 5.0
    with pytest.raises(AgricultureError, match="water volume"):
        treatments.dose(1, concentration_per_hl=100)
    with pytest.raises(AgricultureError, match="label dose"):
        treatments.dose(1)
    assert treatments.pre_harvest("2026-09-01", 21)["earliest_harvest"] == "2026-09-22"
    budget = treatments.copper_budget([{"date": "2025-05-01", "copper_kg": 3}, {"date": "2018-05-01",
                                                                               "copper_kg": 50}], 1.0,
                                      today="2026-10-11")
    assert budget["copper_kg_per_ha"] == 3 and budget["remaining_kg_per_ha"] == 25


def test_organic_list_versioned_and_overridable(tmp_path):
    from engine.domains.everyday.agriculture import treatments

    result = treatments.organic_check(["potassium bicarbonate", "Rame", "glyphosate", "olio di neem"])
    by_name = {r["substance"]: r for r in result["results"]}
    assert "2021/1165" in result["list_version"]
    assert by_name["potassium bicarbonate"]["allowed_in_organic"]
    assert by_name["Rame"]["limit"] == {"kg_per_ha": 28, "years": 7}
    assert not by_name["glyphosate"]["allowed_in_organic"] and by_name["olio di neem"]["allowed_in_organic"]
    newer = tmp_path / "organic_2027.json"
    newer.write_text(json.dumps({"version": "test list 2027", "substances": [{"name": "Glyphosate", "aliases": [],
                                                                              "section": "test", "conditions": ""}]}))
    other = treatments.organic_check(["glyphosate"], str(newer))
    assert other["list_version"] == "test list 2027" and other["results"][0]["allowed_in_organic"]


def test_quarantine_matches_carry_the_official_warning():
    from engine.domains.everyday.agriculture import treatments

    hits = treatments.quarantine_matches(["Popillia japonica Newman", "Xylella fastidiosa subsp. pauca",
                                          "Solanum lycopersicum", "japanese beetle on roses"])
    assert {h["quarantine_pest"] for h in hits} == {"Popillia japonica", "Xylella fastidiosa"}
    assert len(hits) == 3 and all("Servizio Fitosanitario" in h["warning"] for h in hits)
    assert all("2019/1702" in h["list_version"] for h in hits)


# --------------------------------------------------------------------------- #
# Soil and fertilisation
# --------------------------------------------------------------------------- #

def test_soil_report_parsing_and_conversions(tmp_path):
    from engine.domains.everyday.agriculture import soil

    report = tmp_path / "analisi_terreno.csv"
    report.write_text("Parametro;Valore;Unità\npH (H2O);7,8;\nSostanza organica;2,1;%\nAzoto totale;1,3;g/kg\n"
                      "Fosforo assimilabile (Olsen) P;10;mg/kg\nPotassio scambiabile K2O;180;mg/kg\n"
                      "Calcare totale;12;%\nSabbia;40;%\nLimo;35;%\nArgilla;25;%\n", encoding="utf-8")
    parsed = soil.read_report(path=report)
    assert parsed["ph"]["value"] == 7.8 and parsed["organic_matter_pct"]["value"] == 2.1
    values, notes = soil.normalise(parsed)
    assert values["olsen_p2o5_ppm"] == pytest.approx(22.91, abs=0.01)          # P x 2.2914
    assert values["k2o_ppm"] == 180 and values["total_n_permille"] == 1.3
    assert any("2.2914" in n for n in notes)
    text = soil.read_report(text="pH 6.5\nCarbonio organico 1.16 %\nArgilla 30 %")
    assert soil.normalise(text)[0]["organic_matter_pct"] == pytest.approx(2.0, abs=0.01)
    assert soil.kg_per_ha(10, 30, 1.3) == pytest.approx(39.0)


@pytest.mark.parametrize("sand, silt, clay, expected", [(40, 40, 20, "loam"), (70, 20, 10, "sandy_loam"),
                                                         (10, 45, 45, "silty_clay"), (90, 5, 5, "sand"),
                                                         (20, 70, 10, "silt_loam"), (30, 35, 35, "clay_loam"),
                                                         (60, 10, 30, "sandy_clay_loam"), (5, 85, 10, "silt")])
def test_usda_texture_triangle(sand, silt, clay, expected):
    from engine.domains.everyday.agriculture import soil

    assert soil.texture_class(sand, silt, clay) == expected


def test_fertiliser_plan_by_hand():
    from engine.domains.everyday.agriculture import soil

    plan = soil.fertiliser_plan("olivo", 5, {"sand_pct": 40, "clay_pct": 25, "total_n_permille": 1.2,
                                             "organic_matter_pct": 2.0, "cn_ratio": 10, "olsen_p2o5_ppm": 15,
                                             "k2o_ppm": 150, "total_limestone_pct": 10}, rain_oct_jan_mm=300)
    # A = 2.48 x 50; b1 = 26 x 1.2; b2 = 24 x 2; C = b1; D = 0.25 (b1 + b2); An = 20 + b1 + b2
    b1, b2 = 26 * 1.2, 24 * 2.0
    assert plan["dose_kg_ha"]["N"] == pytest.approx(2.48 * 50 + b1 + 0.25 * (b1 + b2) - (20 + b1 + b2), abs=0.05)
    assert plan["dose_kg_ha"]["P2O5"] == pytest.approx(0.48 * 50 + 4 * 1.3 * 6 * (1 + 1.3 + 0.2), abs=0.05)
    assert plan["dose_kg_ha"]["K2O"] == 100.0
    low_k = soil.fertiliser_plan("olive", 5, {"sand_pct": 40, "clay_pct": 25, "k2o_ppm": 100})
    assert low_k["dose_kg_ha"]["K2O"] == pytest.approx(100 + 4 * 1.3 * 20 * (1 + 0.018 * 25) + 20, abs=0.05)
    assert low_k["dose_kg_ha"]["N"] is None
    half_leaching = soil.fertiliser_plan("olive", 5, {"texture": "loam", "total_n_permille": 1.2,
                                                      "organic_matter_pct": 2.0}, rain_oct_jan_mm=200)
    assert any("0.50 x b1" in s for s in half_leaching["steps"])
    with pytest.raises(AgricultureError, match="uptake coefficients"):
        soil.fertiliser_plan("tomato", 60, {"texture": "loam"})
    custom = soil.fertiliser_plan("tomato", 60, {"texture": "loam", "k2o_ppm": 150}, uptake=[0.3, 0.1, 0.5])
    assert custom["dose_kg_ha"]["K2O"] == pytest.approx(0.5 * 600)
    assert soil.manure(100, 5, 0.4, 2)["tonnes_total"] == 100.0


# --------------------------------------------------------------------------- #
# Cellar and oil maths, BBCH
# --------------------------------------------------------------------------- #

def test_must_scales_and_potential_alcohol():
    from engine.domains.everyday.agriculture import wine

    must = wine.must(brix=22)
    sg = 1 + 22 / (258.6 - 22 / 258.2 * 227.1)
    assert must["sg"] == pytest.approx(sg, abs=1e-4) and must["oechsle"] == pytest.approx((sg - 1) * 1000, abs=0.1)
    assert must["potential_alcohol_vol"] == pytest.approx((22 - 2.5) * 10 * sg / 16.83, abs=0.01)
    assert wine.must(sugar_g_l=168.3)["potential_alcohol_vol"] == 10.0
    assert wine.must(oechsle=92)["brix"] == pytest.approx(22, abs=0.05)
    assert wine.sg_to_brix(wine.brix_to_sg(18.3)) == pytest.approx(18.3, abs=1e-6)


def test_so2_acidity_enrichment_stoichiometry():
    from engine.domains.everyday.agriculture import wine

    so2 = wine.so2(100, 3.5, 20, target_molecular_mg_l=0.8)
    free = 0.8 * (1 + 10 ** (3.5 - 1.81))
    assert so2["target_free_mg_l"] == pytest.approx(free, abs=0.05)
    assert so2["potassium_metabisulphite_g"] == pytest.approx((free - 20) * 100 / 1000 / (2 * 64.066 / 222.32),
                                                               abs=0.01)
    assert wine.so2(100, 3.5, 20, target_free_mg_l=40, solution_percent=5)["solution_ml"] == 40.0
    deacid = wine.acidity(1000, 8, 6)
    assert deacid["g_l"] == pytest.approx(2 / (75.04 / 100.115), abs=0.01)
    chalk = wine.acidity(1000, 8, 6, deacidifier="calcium_carbonate")
    assert chalk["g_l"] == pytest.approx(2 / (2 * 75.04 / 100.087), abs=0.01)
    acid = wine.acidity(500, 4.0, 6.0)
    assert acid["action"] == "acidify" and acid["tartaric_acid_kg"] == 1.0
    sulphuric = wine.acidity(100, 4, 4, expressed_as="sulphuric")
    assert sulphuric["ta_now_tartaric_g_l"] == pytest.approx(4 * 75.04 / 49.04, abs=0.01)
    rcm = wine.chaptalisation_need(1000, 1.0, 850, must_sugar_g_l=180)
    assert rcm["rcm_litres"] == pytest.approx(1000 * 16.83 / (850 - 180 - 16.83), abs=0.1)


def test_oil_and_maturity():
    from engine.domains.everyday.agriculture import wine

    oil = wine.oil_yield(100, oil_kg=14)
    assert oil["yield_percent"] == 14.0 and oil["oil_l"] == pytest.approx(14 / 0.915, abs=0.01)
    assert wine.oil_yield(1000, yield_percent=15)["oil_kg"] == 150
    assert wine.olive_maturity([10, 20, 30, 20, 10, 5, 5, 0])["maturity_index"] == 2.35
    with pytest.raises(AgricultureError):
        wine.olive_maturity([1, 2, 3])
    assert wine.grape_ripeness(22, 6.5)["brix_ta_ratio"] == pytest.approx(3.38, abs=0.01)


def test_bbch_lookup():
    from engine.domains.everyday.agriculture import phenology

    assert "veraison" in phenology.lookup("vite", 81)["description"]
    assert "stone starts to harden" in phenology.lookup("olivo", 75)["description"]
    near = phenology.lookup("grapevine", 66)
    assert near["description"] is None and set(near["nearest_codes"]) <= {65, 68}
    words = phenology.lookup("olive", text="first flowers open")
    assert words["candidates"][0]["code"] == 60
    with pytest.raises(AgricultureError):
        phenology.lookup("banana", 10)


# --------------------------------------------------------------------------- #
# Garden, registers, files
# --------------------------------------------------------------------------- #

def test_rotation_and_companions():
    from engine.domains.everyday.agriculture import garden

    plan = [{"bed": "A", "year": 2024, "crop": "pomodoro"}, {"bed": "A", "year": 2025, "crop": "patata"},
            {"bed": "B", "year": 2024, "crop": "cavolo"}, {"bed": "B", "year": 2028, "crop": "broccoli"},
            {"bed": "C", "year": 2025, "crop": "kiwano"}]
    result = garden.rotation(plan, 3)
    assert result["conflicts"] == [{"bed": "A", "family": "Solanaceae", "first": "2024 pomodoro",
                                    "again": "2025 patata", "gap_years": 1}]
    assert result["unknown_crops"] == ["kiwano"]
    pairs = garden.companions(["pomodoro", "basilico", "finocchio"])
    kinds = {tuple(p["pair"]): p["kind"] for p in pairs["pairs"]}
    assert kinds == {("tomato", "basil"): "good", ("tomato", "fennel"): "avoid"}
    assert "tradition" in pairs["evidence"]


def test_layout_svg_dxf_and_calendar(tmp_path):
    from engine.domains.everyday.agriculture import garden

    plan = garden.layout([{"name": "bed 1", "width_m": 1.2, "length_m": 3,
                           "rows": [{"crop": "tomato", "row_spacing_m": 0.6, "plant_spacing_m": 0.5}]},
                          {"name": "bed 2", "width_m": 1.0, "length_m": 2,
                           "rows": [{"crop": "lettuce", "row_spacing_m": 0.25, "plant_spacing_m": 0.25,
                                     "staggered": True}]}])
    assert plan["summary"][0]["plants"] == {"tomato": 12} and plan["summary"][0]["area_m2"] == 3.6
    assert plan["summary"][1]["plants"]["lettuce"] == 4 * 8 - 2                    # staggered rows lose one plant
    svg = garden.write_svg(plan, tmp_path / "g.svg")
    text = svg.read_text()
    assert text.startswith("<svg") and text.count("<circle") >= 42 and "1 m = 100 px" in text
    dxf = garden.write_dxf(plan, tmp_path / "g.dxf").read_text()
    assert dxf.startswith("0\nSECTION") and dxf.count("\nCIRCLE\n") == 42 and dxf.rstrip().endswith("EOF")
    ics = garden.ics([{"date": "2026-03-15", "title": "Semina pomodori; serra"}], tmp_path / "c.ics").read_text()
    assert "DTSTART;VALUE=DATE:20260315" in ics and "DTEND;VALUE=DATE:20260316" in ics and "pomodori\\; serra" in ics
    with pytest.raises(AgricultureError):
        garden.layout([{"name": "x", "width_m": 1, "length_m": 1, "rows": [{"crop": "a", "row_spacing_m": 0.5,
                                                                            "plant_spacing_m": 0.5, "band_m": 2}]}])
    germ = garden.germination(100, 85, 200)
    assert germ["germination_percent"] == 85.0 and germ["seeds_to_sow"] == 236
    assert germ["ci95_percent"] == [76.7, 90.7]                                     # Wilson score interval


def test_registers_append_export_report(tmp_path):
    from openpyxl import load_workbook

    from engine.domains.everyday.agriculture import records

    folder = tmp_path / "agri"
    row = records.add(folder, "register", {"date": "2026-05-10", "type": "treatment", "parcel": "Vigna 1",
                                           "crop": "vite", "area_ha": 0.5, "product": "Poltiglia", "dose": 2.5,
                                           "target": "peronospora", "phi_days": 20, "copper_kg": 0.25,
                                           "lot": "A12"})
    assert row["earliest_harvest"] == "2026-05-30" and "lot=A12" in row["notes"]
    records.add(folder, "register", {"date": "2026-09-20", "type": "harvest", "parcel": "Vigna 1", "crop": "vite",
                                     "total_quantity": 30, "unit": "q"})
    records.add(folder, "ledger", {"date": "2026-04-01", "parcel": "Vigna 1", "crop": "vite", "category": "labour",
                                   "amount": 600})
    records.add(folder, "ledger", {"date": "2026-10-01", "parcel": "Vigna 1", "crop": "vite", "category": "sale",
                                   "amount": "=HYPERLINK(1)"})
    with pytest.raises(AgricultureError, match="needs"):
        records.add(folder, "register", {"type": "treatment", "crop": "vite"})
    hive = records.add(folder, "hives", {"hive": "3", "varroa_method": "alcohol wash", "varroa_count": 9})
    assert hive["infestation_percent"] == 3.0
    report = records.season_report(folder, "2026-01-01", "2026-12-31")
    group = report["groups"][0]
    assert group["harvest_kg"] == 3000 and group["yield_t_ha"] == 6.0 and group["cost_per_kg"] == 0.2
    assert group["copper_kg_ha"] == 0.5 and group["revenue"] == 0                       # the formula was neutralised
    assert "'=HYPERLINK" in (folder / "ledger.csv").read_text()
    (tmp_path / "out").mkdir()
    target = records.export(records.rows(folder, "register"), "register", tmp_path / "out" / "quaderno", "Quaderno")
    assert target.suffix == ".xlsx"
    sheet = load_workbook(target).active
    assert sheet["A1"].value == "Quaderno" and sheet["A3"].value == "date"


# --------------------------------------------------------------------------- #
# Readers: station exports, parcels, identification, Copernicus
# --------------------------------------------------------------------------- #

def test_station_ecowitt_and_davis(tmp_path):
    from engine.domains.everyday.agriculture import weather

    ecowitt = tmp_path / "ecowitt_2026.csv"
    lines = ["Time,Outdoor Temperature(℉),Outdoor Humidity(%),Dew Point(℉),Wind(mph),Solar Rad(w/m2),Daily Rain(in)"]
    for hour in range(24):
        lines.append(f"2026-07-01 {hour:02d}:00,{68 + hour % 12},{60},{50},{4.47},{200 if 6 <= hour <= 18 else 0},"
                     f"{0.1 if hour >= 12 else 0}")
    ecowitt.write_text("\n".join(lines))
    data = weather.read_station(ecowitt)
    day = data["days"][0]
    assert day["tmax"] == pytest.approx((79 - 32) * 5 / 9, abs=0.01) and day["tmin"] == pytest.approx(20.0)
    assert day["wind"] == pytest.approx(2.0, abs=0.01) and day["rain"] == pytest.approx(2.54)
    assert day["rs"] == pytest.approx(200 * 13 / 24 * 0.0864, abs=0.01)
    assert "daily maximum of the cumulative column" in data["notes"][0]
    davis = tmp_path / "weatherlink.txt"
    davis.write_text("\t\tTemp\tHi\tLow\tOut\tWind\tRain\nDate\tTime\tOut\tTemp\tTemp\tHum\tSpeed\t\n"
                     "01/07/26\t12:00\t20.0\t21.0\t19.0\t50\t2.0\t1.2\n01/07/26\t13:00\t22.0\t23.0\t21.0\t45\t3.0\t0.8\n")
    rows = weather.read_station(davis)
    assert rows["days"][0]["rain"] == pytest.approx(2.0) and rows["days"][0]["tmax"] == 23.0
    with pytest.raises(AgricultureError, match="no date"):
        bad = tmp_path / "bad.csv"
        bad.write_text("a,b\n1,2\n")
        weather.read_station(bad)


def test_open_meteo_hourly_aggregation():
    from engine.domains.everyday.agriculture import weather

    times = [f"2026-07-01T{h:02d}:00" for h in range(24)] + ["2026-07-02T00:00"]
    data = {"hourly": {"time": times, "temperature_2m": [20 + h % 10 for h in range(25)],
                       "dew_point_2m": [10.0] * 25, "relative_humidity_2m": [50] * 25,
                       "wind_speed_10m": [3.0] * 25, "shortwave_radiation": [100.0] * 25,
                       "precipitation": [0.5] * 25},
            "daily": {"time": ["2026-07-01"], "et0_fao_evapotranspiration": [4.1]}}
    days, hours, own = weather.open_meteo_days(data)
    assert days[0]["rs"] == pytest.approx(8.64) and days[0]["rain"] == 12.0 and days[0]["tmax"] == 29
    assert days[0]["ea"] == pytest.approx(1.228, abs=0.001) and days[1]["partial"] and own["2026-07-01"] == 4.1
    assert "wind_speed_unit=ms" in weather.forecast_url("https://x/f", 43.8, 10.5, 3, 5)


def test_parcels_areas(tmp_path):
    from engine.domains.everyday.agriculture import fields
    from engine.formats.geodata.files import read_geo

    square = tmp_path / "parcels.geojson"
    d = 0.001
    square.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "Oliveto"},
         "geometry": {"type": "Polygon", "coordinates": [[[10.5, 43.8], [10.5 + d, 43.8], [10.5 + d, 43.8 + d],
                                                          [10.5, 43.8 + d], [10.5, 43.8]]]}}]}))
    result = fields.parcels(read_geo(square))
    width = 2 * math.pi * 6371008.8 * d / 360
    expected = width * width * math.cos(math.radians(43.8005))
    assert result["parcels"][0]["name"] == "Oliveto"
    assert result["parcels"][0]["area_m2"] == pytest.approx(expected, rel=0.01)
    url = fields.copernicus_url("2026-06-01", "2026-06-30", 43.8, 10.5, max_cloud=15)
    assert "SENTINEL-2" in url and "POINT%2810.5%2043.8%29" in url and "le%2015" in url
    products = fields.parse_products({"value": [{"Name": "S2B_MSIL2A_x", "ContentDate": {"Start":
                                                 "2026-06-12T10:00:00Z"}, "ContentLength": 1.2e9, "Id": "abc",
                                                 "Attributes": [{"Name": "cloudCover", "Value": 3.2}]}]})
    assert products[0]["date"] == "2026-06-12" and products[0]["cloud_percent"] == 3.2


def test_local_classifier_with_a_fake_session(tmp_path):
    import numpy as np
    from PIL import Image

    from engine.domains.everyday.agriculture import identify

    photo = tmp_path / "leaf.jpg"
    Image.new("RGB", (64, 48), (30, 120, 40)).save(photo)
    labels = tmp_path / "labels.txt"
    labels.write_text("Olea europaea\nPopillia japonica\nVitis vinifera\n")
    seen = {}

    class Session:
        def __init__(self, path):
            seen["model"] = path

        def get_inputs(self):
            return [type("I", (), {"name": "input"})()]

        def run(self, outputs, feeds):
            seen["shape"] = feeds["input"].shape
            return [np.array([[2.0, 1.0, 0.1]], dtype=np.float32)]

    candidates = identify.classify(photo, tmp_path / "m.onnx", labels, 2, 32, session_factory=Session)
    assert seen["shape"] == (1, 3, 32, 32)
    assert [c["label"] for c in candidates] == ["Olea europaea", "Popillia japonica"]
    exp = np.exp([2.0, 1.0, 0.1])
    assert candidates[0]["confidence"] == pytest.approx(exp[0] / exp.sum(), abs=1e-4)
    labels.write_text("only one\n")
    with pytest.raises(AgricultureError, match="labels file"):
        identify.classify(photo, tmp_path / "m.onnx", labels, 2, 32, session_factory=Session)
    assert seen["shape"] == (1, 3, 32, 32)               # no shape declared: the fallback size
    parsed = identify.parse_plantnet({"results": [{"score": 0.91, "species": {
        "scientificNameWithoutAuthor": "Olea europaea", "commonNames": ["Olive"],
        "family": {"scientificNameWithoutAuthor": "Oleaceae"}}}]})
    assert parsed == [{"label": "Olea europaea", "confidence": 0.91, "common_names": ["Olive"], "family": "Oleaceae"}]


@pytest.mark.parametrize("shape, expected", [
    ([1, 3, 518, 518], 518),                    # the PlantNet species model (fixed 518 px)
    (["batch", 3, 224, 224], 224),              # the disease model (dynamic batch, fixed 224 px)
    (["batch", 3, "height", "width"], 32),      # dynamic size: the setting's fallback
    ([1, 3, 300, 200], 32),                     # not square: the fallback
])
def test_each_classifier_reads_its_input_size_from_the_onnx_session(tmp_path, shape, expected):
    """Two models with different inputs work side by side: the size comes from each session, the setting
    agriculture.model_input_size only covers a model without a fixed square size."""
    from types import SimpleNamespace

    import numpy as np
    from PIL import Image

    from engine.domains.everyday.agriculture import identify

    photo = tmp_path / "leaf.jpg"
    Image.new("RGB", (80, 60), (30, 120, 40)).save(photo)
    labels = tmp_path / "labels.txt"
    labels.write_text("Apple___Apple_scab\nApple___healthy\n")
    seen = {}

    class Session:
        def __init__(self, path):
            pass

        def get_inputs(self):
            return [SimpleNamespace(name="pixel_values", shape=shape)]

        def run(self, outputs, feeds):
            seen["shape"] = feeds["pixel_values"].shape
            # [features, logits]: the output with one score per label is used, wherever it is
            return [np.zeros((1, 768), dtype=np.float32), np.array([[0.5, 2.5]], dtype=np.float32)]

    candidates = identify.classify(photo, tmp_path / "m.onnx", labels, 1, 32, session_factory=Session)
    assert seen["shape"] == (1, 3, expected, expected)
    assert candidates[0]["label"] == "Apple___healthy"
    labels.write_text("one\ntwo\nthree\n")
    with pytest.raises(AgricultureError, match="768, 2 values per output but the labels file has 3"):
        identify.classify(photo, tmp_path / "m.onnx", labels, 1, 32, session_factory=Session)
