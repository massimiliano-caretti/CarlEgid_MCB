"""
Fitness computations (engine/domains/everyday/fitness), with expected values computed independently in the test:

  - 1RM (Epley, Brzycki, RPE chart), the RPE chart's cells, plate rounding, double progression;
  - powerlifting points (Wilks, DOTS, IPF GL) against the formulas written out with numpy / math, the clamps;
  - BMR (Mifflin-St Jeor, Katch-McArdle), TDEE, macros, the safety caps (deficit, BMR floor, minors);
  - body fat (US Navy, Jackson-Pollock 3 / 7 sites + Siri), BMI / FFMI, heart-rate zones;
  - ACWR (rolling, EWMA), the Garmin store through the optional import;
  - exercise library: built-in search, free-exercise-db and wger JSON read from a user path;
  - programme generator (splits, equipment, periodisations, deloads), Excel and .ics outputs;
  - imports: Strong, Hevy, FitNotes, generic CSV, Garmin strength FIT, Apple Health export.xml (streamed, entities
    refused);
  - training log store (per client, consent, no duplicates), analysis (PRs, weekly volume, next loads), chart;
  - pose geometry on synthetic landmarks: angles, depth, valgus, torso angle, repetition counting, bar speed.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from engine.domains.everyday.fitness import body, exercises, imports, load, nutrition, points, pose, programme, strength
from engine.domains.everyday.fitness.log import LogStore, analyse, body_trend, chart


# --------------------------------------------------------------------------- #
# Strength
# --------------------------------------------------------------------------- #

def test_one_rep_max_formulas_and_rpe_chart():
    assert strength.epley(100, 5) == pytest.approx(100 * (1 + 5 / 30))
    assert strength.brzycki(100, 5) == pytest.approx(112.5)
    assert strength.epley(140, 1) == 140
    with pytest.raises(ValueError):
        strength.brzycki(50, 37)
    with pytest.raises(ValueError):
        strength.epley(0, 3)
    # the published chart: RPE 10 x1 = 100, RPE 8 x5 = 81.1, RPE 9.5 x1 = 97.8, RPE 6.5 x12 = 58.6
    assert strength.percent_of_1rm(1, 10) == 100.0 and strength.percent_of_1rm(5, 8) == 81.1
    assert strength.percent_of_1rm(1, 9.5) == 97.8 and strength.percent_of_1rm(12, 6.5) == 58.6
    assert strength.percent_of_1rm(3, 9) == strength.percent_of_1rm(4, 10) == strength.percent_of_1rm(2, 8)  # same reps + RIR
    with pytest.raises(ValueError):
        strength.percent_of_1rm(13, 8)
    with pytest.raises(ValueError):
        strength.percent_of_1rm(5, 8.3)
    assert strength.one_rep_max(100, 5, rpe=8) == pytest.approx(100 / 0.811)
    assert strength.rpe_from_rir(2) == 8


def test_next_load_rounding_and_double_progression():
    out = strength.next_load(150, 5, 8)
    assert out["percent_1rm"] == 81.1 and out["exact"] == pytest.approx(121.65) and out["load"] == 122.5
    assert strength.round_to_plates(101.2, 2.5) == 100.0 and strength.round_to_plates(103.8, 2.5) == 105.0
    assert strength.double_progression([12, 12, 12], 8, 12, 60)["load"] == 62.5
    assert strength.double_progression([12, 10, 9], 8, 12, 60)["load"] == 60
    assert strength.double_progression([6, 5], 8, 12, 60, last_rpe=10)["load"] == 57.5


# --------------------------------------------------------------------------- #
# Points
# --------------------------------------------------------------------------- #

def test_points_against_the_written_out_formulas():
    bw, total = 100.0, 700.0
    wilks_men = [-216.0475144, 16.2606339, -0.002388645, -0.00113732, 7.01863e-06, -1.291e-08]
    expected = total * 500 / np.polynomial.polynomial.polyval(bw, wilks_men)
    assert points.wilks(total, bw, "male") == pytest.approx(expected)
    assert points.wilks(total, bw, "male") == pytest.approx(426.0, abs=0.5)          # coefficient ~0.6086
    dots_men = [-307.75076, 24.0900756, -0.1918759221, 0.0007391293, -0.000001093]
    assert points.dots(total, bw, "m") == pytest.approx(total * 500 / np.polynomial.polynomial.polyval(bw, dots_men))
    assert points.dots(total, bw, "m") == pytest.approx(430.9, abs=0.2)
    gl = total * 100 / (1199.72839 - 1025.18162 * math.exp(-0.00921 * bw))
    assert points.ipf_gl(total, bw, "male") == pytest.approx(gl)
    women_bench = 100 * 100 / (142.40398 - 442.52671 * math.exp(-0.04724 * 60))
    assert points.ipf_gl(100, 60, "female", "classic", "bench") == pytest.approx(women_bench)
    assert points.ipf_gl(100, 30, "female") == 0.0
    # clamps: above the range the coefficient of the bound is used
    assert points.dots(800, 250, "male") == pytest.approx(points.dots(800, 210, "male"))
    assert points.wilks(300, 20, "female") == pytest.approx(points.wilks(300, 26.51, "female"))
    assert set(points.all_points(500, 75, "female")) == {"wilks", "dots", "ipf_gl"}
    with pytest.raises(ValueError):
        points.dots(500, 75, "x")


# --------------------------------------------------------------------------- #
# Nutrition and body composition
# --------------------------------------------------------------------------- #

def test_bmr_tdee_and_macros():
    assert nutrition.mifflin_st_jeor(80, 180, 30, "male") == pytest.approx(1780)
    assert nutrition.mifflin_st_jeor(60, 165, 30, "female") == pytest.approx(600 + 1031.25 - 150 - 161)
    assert nutrition.katch_mcardle(80, 15) == pytest.approx(370 + 21.6 * 68)
    plan = nutrition.energy_plan(80, "moderate", "maintain", height_cm=180, age=30, sex="male", meals=4)
    assert plan["tdee_kcal"] == round(1780 * 1.55) and plan["target_kcal"] == plan["tdee_kcal"]
    assert plan["protein_g"] == 128 and plan["fat_g"] == 64
    kcal = plan["protein_g"] * 4 + plan["carbs_g"] * 4 + plan["fat_g"] * 9
    assert abs(kcal - plan["target_kcal"]) <= 6 and plan["per_meal"]["protein_g"] == 32
    cut = nutrition.energy_plan(80, "moderate", "cut", height_cm=180, age=30, sex="male")
    assert cut["target_kcal"] == round(1780 * 1.55 * 0.8) and cut["protein_g"] == 176
    assert cut["weekly_loss_kg"] == pytest.approx(1780 * 1.55 * 0.2 * 7 / 7700, abs=0.01)


def test_energy_safety_caps():
    extreme = nutrition.energy_plan(60, "sedentary", "cut", height_cm=165, age=30, sex="female", change=-0.5)
    assert extreme["change_percent"] == -25.0
    bmr = nutrition.mifflin_st_jeor(60, 165, 30, "female")
    assert extreme["target_kcal"] >= round(max(bmr, 1200)) and len(extreme["warnings"]) >= 2
    minor = nutrition.energy_plan(55, "active", "cut", height_cm=165, age=16, sex="female")
    assert minor["change_percent"] == 0.0 and any("under 18" in w for w in minor["warnings"])
    with pytest.raises(ValueError):
        nutrition.energy_plan(80, "moderate", "maintain")                        # Mifflin needs height, age, sex
    with pytest.raises(ValueError):
        nutrition.tdee(1500, "couch")


def test_body_fat_methods():
    density = 1.0324 - 0.19077 * math.log10(85 - 38) + 0.15456 * math.log10(180)
    assert body.navy_body_fat("male", 180, 38, 85) == pytest.approx(495 / density - 450)
    assert body.navy_body_fat("male", 180, 38, 85) == pytest.approx(16.1, abs=0.1)
    women = 1.29579 - 0.35004 * math.log10(75 + 100 - 33) + 0.22100 * math.log10(165)
    assert body.navy_body_fat("female", 165, 33, 75, 100) == pytest.approx(495 / women - 450)
    with pytest.raises(ValueError):
        body.navy_body_fat("female", 165, 33, 75)
    jp3 = body.jackson_pollock("male", 30, {"chest": 10, "abdomen": 20, "thigh": 15})
    d = 1.10938 - 0.0008267 * 45 + 0.0000016 * 45 ** 2 - 0.0002574 * 30
    assert jp3["sites"] == 3 and jp3["body_fat_percent"] == pytest.approx(round(495 / d - 450, 1))
    seven = dict.fromkeys(body.JP7_SITES, 10.0)
    jp7 = body.jackson_pollock("female", 40, seven)
    d7 = 1.097 - 0.00046971 * 70 + 0.00000056 * 70 ** 2 - 0.00012828 * 40
    assert jp7["sites"] == 7 and jp7["body_fat_percent"] == pytest.approx(round(495 / d7 - 450, 1))
    with pytest.raises(ValueError):
        body.jackson_pollock("female", 30, {"chest": 10})
    assert body.bmi(80, 180) == pytest.approx(80 / 1.8 ** 2)
    assert body.ffmi(80, 180, 15)["ffmi"] == pytest.approx(round(68 / 1.8 ** 2, 1))


def test_heart_rate_zones():
    zones = body.heart_rate_zones(age=40)
    assert zones["max_hr"] == 180 and zones["max_hr_estimated"] and zones["zones"][0]["bpm_low"] == 90
    karvonen = body.heart_rate_zones(max_hr=190, resting_hr=50)
    assert karvonen["zones"][2]["bpm_low"] == round(50 + 0.7 * 140) and not karvonen["max_hr_estimated"]
    with pytest.raises(ValueError):
        body.heart_rate_zones()


# --------------------------------------------------------------------------- #
# Workload
# --------------------------------------------------------------------------- #

def test_acwr_rolling_and_ewma():
    start = date(2026, 9, 1)
    loads = {start + timedelta(days=i): 300.0 for i in range(0, 28, 2)}           # every other day 300 AU
    for i in range(28, 35):
        loads[start + timedelta(days=i)] = 600.0                                   # a hard week
    result = load.acwr(loads)
    acute = 600.0
    chronic = (600 * 7 + 300 * 10) / 28                                            # last 28 days: days 7-34
    assert result["rolling_acwr"] == round(acute / chronic, 2) and result["days"] == 35
    assert "spike" in result["zone"] and result["ewma_acwr"] > 1.3
    short = load.acwr({start: 100.0, start + timedelta(days=3): 100.0})
    assert "warning" in short
    assert load.session_load(60, 7) == 420
    with pytest.raises(ValueError):
        load.session_load(60, 11)


def test_garmin_loads_through_the_optional_store(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import engine.domains.everyday.garmin.analysis as analysis

    captured = {}

    def fake_daily(store, first, last, limits=None):
        captured["span"] = (first, last)
        return {(first + timedelta(days=i)).isoformat(): (50.0 * (i % 3), 30.0) for i in range((last - first).days + 1)}

    monkeypatch.setattr(analysis, "daily_training", fake_daily)
    monkeypatch.setattr(load, "_garmin_store", lambda settings: object())
    loads, why = load.garmin_daily_loads(SimpleNamespace(), 42, today=date(2026, 10, 1))
    assert why == "" and len(loads) == 42 and captured["span"] == (date(2026, 8, 21), date(2026, 10, 1))
    monkeypatch.setattr(analysis, "daily_training", lambda *a, **k: {"2026-10-01": (0.0, 0.0)})
    loads, why = load.garmin_daily_loads(SimpleNamespace(), 7)
    assert loads == {} and "no activities" in why
    monkeypatch.setattr(load, "_garmin_store", lambda settings: None)
    assert "not available" in load.garmin_daily_loads(SimpleNamespace())[1]


# --------------------------------------------------------------------------- #
# Exercise library and programmes
# --------------------------------------------------------------------------- #

def test_builtin_library_and_external_databases(tmp_path):
    keys = [e.key for e in exercises.BUILTIN]
    assert len(keys) == len(set(keys)) >= 40
    assert all(set(e.primary) <= set(exercises.MUSCLES) and set(e.equipment) <= set(exercises.EQUIPMENT)
               for e in exercises.BUILTIN)
    home = exercises.search(list(exercises.BUILTIN), muscle="chest", equipment={"dumbbell", "bench"})
    assert home and all(exercises.available(e, {"dumbbell", "bench"}) for e in home)
    assert exercises.find(list(exercises.BUILTIN), "Stacco da terra").key == "deadlift"
    free = tmp_path / "exercises.json"
    free.write_text(json.dumps([{"id": "Zercher_Squat", "name": "Zercher Squat", "level": "expert",
                                 "mechanic": "compound", "equipment": "barbell", "primaryMuscles": ["quadriceps"],
                                 "secondaryMuscles": ["glutes", "lower back"], "instructions": ["Hold the bar."]}]))
    wger = tmp_path / "wger.json"
    wger.write_text(json.dumps({"results": [{"id": 9, "translations": [{"language": 2, "name": "Sissy squat"}],
                                             "muscles": [{"name": "Quadriceps femoris", "name_en": "Quads"}],
                                             "equipment": [{"name": "none (bodyweight exercise)"}],
                                             "category": {"name": "Legs"}}]}))
    found, notes = exercises.load_external(str(free), str(wger))
    assert [e.name for e in found] == ["Zercher Squat", "Sissy squat"] and len(notes) == 2
    zercher, sissy = found
    assert zercher.primary == ("quads",) and zercher.level == "advanced" and "lower_back" in zercher.secondary
    assert sissy.equipment == ("bodyweight",) and sissy.primary == ("quads",) and "CC-BY-SA" in sissy.source
    assert exercises.load_external(str(tmp_path / "none.json"), str(tmp_path / "none2.json")) == ([], [])


@pytest.mark.parametrize("days", [2, 3, 4, 5, 6])
def test_programme_splits_and_weekly_sets(days):
    plan = programme.generate("hypertrophy", "intermediate", days, None, 8)
    assert plan["periodisation"] == "undulating" and len(plan["plan"]) == 8
    assert all(len(week["sessions"]) == days for week in plan["plan"])
    assert [w["week"] for w in plan["plan"] if w["deload"]] == [5]
    for muscle in ("chest", "quads", "hamstrings", "lats"):
        assert 6 <= plan["weekly_sets"][muscle] <= 22, (muscle, plan["weekly_sets"])
    first = plan["plan"][0]["sessions"][0]["exercises"]
    assert all(2 <= row["sets"] <= 5 and row["rir"] == pytest.approx(10 - row["rpe"]) for row in first)
    deload = plan["plan"][4]["sessions"][0]["exercises"][0]
    assert deload["sets"] < first[0]["sets"] and deload["rpe"] < first[0]["rpe"]


def test_programme_equipment_levels_and_periodisations():
    home = programme.generate("strength", "beginner", 3, programme.HOME_EQUIPMENT, 6)
    library = {e.key: e for e in exercises.BUILTIN}
    used = {row["key"] for w in home["plan"] for s in w["sessions"] for row in s["exercises"]}
    assert all(exercises.available(library[k], programme.HOME_EQUIPMENT | {"bodyweight"}) for k in used)
    assert all(library[k].level == "beginner" for k in used)
    linear = [w["sessions"][0]["exercises"][0]["rpe"] for w in home["plan"] if not w["deload"]]
    assert linear == sorted(linear) and linear[0] < linear[-1]
    block = programme.generate("strength", "advanced", 4, None, 10)
    phases = [w["phase"] for w in block["plan"]]
    assert phases[0] == "accumulation" and "intensification" in phases and "realization" in phases
    assert "deload" in phases
    with pytest.raises(ValueError):
        programme.generate("hypertrophy", "beginner", 7)
    assert "## Week 1" in programme.markdown(block) and "Following weeks" in programme.markdown(block)


def test_programme_excel_and_ics(tmp_path):
    from openpyxl import load_workbook

    plan = programme.generate("hypertrophy", "beginner", 3, None, 4)
    target = programme.write_excel(plan, tmp_path / "plan.xlsx")
    book = load_workbook(target)
    assert book.sheetnames == ["Summary", "Week 1", "Week 2", "Week 3", "Week 4"]
    text = programme.ics_calendar(plan, date(2026, 10, 7), (0, 2, 4), hour=7)       # a Wednesday
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.count("BEGIN:VEVENT") == 12
    assert "DTSTART:20261012T070000" in text and "DTSTART:20261016T070000" in text   # next Monday, Friday
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    with pytest.raises(ValueError):
        programme.ics_calendar(plan, date(2026, 10, 7), (0, 1))


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

STRONG = ("Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,Notes,Workout Notes,RPE\n"
          "2026-09-01 18:00:00,Legs,1h,Squat (Barbell),1,100,5,0,0,,,8\n"
          "2026-09-01 18:00:00,Legs,1h,Squat (Barbell),2,100,5,0,0,,,8.5\n"
          "2026-09-08 18:00:00,Legs,1h,Squat (Barbell),1,105,5,0,0,,,\n"
          "bad row\n")
HEVY = ('"title","start_time","end_time","description","exercise_title","superset_id","exercise_notes","set_index",'
        '"set_type","weight_lbs","reps","distance_miles","duration_seconds","rpe"\n'
        '"Push","1 Sep 2026, 18:00","1 Sep 2026, 19:00","","Bench Press (Barbell)","","","0","warmup","95","10","","",""\n'
        '"Push","1 Sep 2026, 18:00","1 Sep 2026, 19:00","","Bench Press (Barbell)","","","1","normal","225","5","","","9"\n')
FITNOTES = ("Date,Exercise,Category,Weight (kgs),Reps,Distance,Distance Unit,Time\n"
            "2026-09-02,Deadlift,Back,140.0,3,,,\n2026-09-02,Deadlift,Back,140.0,3,,,\n")


def test_csv_exports():
    rows, report = imports.read_csv_text(STRONG)
    assert report == {"format": "strong", "sets": 3, "skipped_rows": 1}
    assert rows[0] == {"date": "2026-09-01", "exercise": "Squat (Barbell)", "weight_kg": 100.0, "reps": 5, "rpe": 8.0,
                       "set_index": 1, "workout": "Legs", "source": "strong", "distance_m": 0.0, "seconds": 0.0}
    pounds, _ = imports.read_csv_text(STRONG, unit="lb")
    assert pounds[0]["weight_kg"] == pytest.approx(100 * 0.45359237, abs=1e-3)
    rows, report = imports.read_csv_text(HEVY)
    assert report["format"] == "hevy" and rows[0]["set_type"] == "warmup" and rows[1]["date"] == "2026-09-01"
    assert rows[1]["weight_kg"] == pytest.approx(225 * 0.45359237, abs=1e-3) and rows[1]["rpe"] == 9
    rows, report = imports.read_csv_text(FITNOTES)
    assert report["format"] == "fitnotes" and [r["set_index"] for r in rows] == [1, 2]
    generic, report = imports.read_csv_text("date;exercise;weight;reps\n2026-09-03;Curl;12,5;10\n")
    assert report["format"] == "generic" and generic[0]["weight_kg"] == 12.5
    with pytest.raises(imports.ImportFailure):
        imports.read_csv_text("a,b\n1,2\n")


def test_garmin_strength_fit(tmp_path):
    from tests.unit.domains.everyday.garmin.test_garmin_data import strength_fit

    path = tmp_path / "strength.fit"
    path.write_bytes(strength_fit())
    rows, report = imports.read_file(path)
    assert report["sets"] == 3                                                       # the rest set is skipped
    assert [(r["exercise"], r["reps"], r["weight_kg"]) for r in rows] == [
        ("squat", 10, 60.0), ("squat", 8, 70.0), ("bench_press", 5, 80.0)]
    assert {r["source"] for r in rows} == {"garmin_fit"}
    assert rows[0]["date"] in ("2026-09-12", "2026-09-13")                   # the local day of 18:00 UTC


APPLE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE HealthData [
<!ELEMENT HealthData (ExportDate,Me,(Record|Workout)*)>
<!ATTLIST HealthData locale CDATA #REQUIRED>
]>
<HealthData locale="en_GB">
 <ExportDate value="2026-10-01 08:00:00 +0100"/>
 <Me HKCharacteristicTypeIdentifierBiologicalSex="HKBiologicalSexMale"/>
 <Record type="HKQuantityTypeIdentifierBodyMass" unit="kg" value="81.0" startDate="2026-09-01 07:00:00 +0100"/>
 <Record type="HKQuantityTypeIdentifierBodyMass" unit="kg" value="80.4" startDate="2026-09-01 21:00:00 +0100"/>
 <Record type="HKQuantityTypeIdentifierBodyMass" unit="kg" value="79.8" startDate="2026-09-20 07:00:00 +0100"/>
 <Record type="HKQuantityTypeIdentifierStepCount" unit="count" value="4000" startDate="2026-09-01 10:00:00 +0100">
  <MetadataEntry key="HKWasUserEntered" value="0"/>
 </Record>
 <Record type="HKQuantityTypeIdentifierStepCount" unit="count" value="2500" startDate="2026-09-01 18:00:00 +0100"/>
 <Record type="HKQuantityTypeIdentifierRestingHeartRate" unit="count/min" value="52" startDate="2026-09-01 06:00:00 +0100"/>
 <Record type="HKQuantityTypeIdentifierRestingHeartRate" unit="count/min" value="56" startDate="2026-09-01 23:00:00 +0100"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" value="HKCategoryValueSleepAnalysisAsleep" startDate="2026-09-01 23:00:00 +0100"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeTraditionalStrengthTraining" duration="55" durationUnit="min"
          totalEnergyBurned="320" totalEnergyBurnedUnit="kcal" startDate="2026-09-02 18:00:00 +0100"/>
</HealthData>
"""


def test_apple_health_streamed(tmp_path):
    path = tmp_path / "export.xml"
    path.write_text(APPLE, encoding="utf-8")
    data = imports.read_apple_health(path)
    assert data["records"] == 8
    assert data["daily"]["BodyMass"] == {"2026-09-01": 80.4, "2026-09-20": 79.8}
    assert data["daily"]["StepCount"] == {"2026-09-01": 6500.0}
    assert data["daily"]["RestingHeartRate"] == {"2026-09-01": 54.0}
    assert data["units"]["BodyMass"] == "kg"
    assert data["workouts"] == [{"date": "2026-09-02", "type": "TraditionalStrengthTraining", "duration": 55.0,
                                 "duration_unit": "min", "energy": 320.0, "energy_unit": "kcal"}]
    only = imports.read_apple_health(path, types=("HKQuantityTypeIdentifierBodyMass",), start="2026-09-10")
    assert list(only["daily"]) == ["BodyMass"] and only["daily"]["BodyMass"] == {"2026-09-20": 79.8}
    bomb = tmp_path / "bomb.xml"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE HealthData [<!ENTITY a "aaaa">]><HealthData>&a;</HealthData>')
    with pytest.raises(imports.ImportFailure, match="entities"):
        imports.read_apple_health(bomb)
    other = tmp_path / "other.xml"
    other.write_text("<root/>")
    with pytest.raises(imports.ImportFailure):
        imports.read_apple_health(other)


# --------------------------------------------------------------------------- #
# Training log
# --------------------------------------------------------------------------- #

def _sets():
    rows = []
    for week, weight in enumerate((100, 102.5, 105, 102.5)):
        day = (date(2026, 9, 1) + timedelta(weeks=week)).isoformat()
        rows += [{"date": day, "exercise": "Barbell back squat", "weight_kg": weight, "reps": 5, "set_index": i}
                 for i in (1, 2, 3)]
        rows.append({"date": day, "exercise": "Mystery machine", "weight_kg": 40, "reps": 10, "set_index": 1})
    rows.append({"date": "2026-09-01", "exercise": "Barbell back squat", "weight_kg": 60, "reps": 5, "set_index": 0,
                 "set_type": "warmup"})
    return rows


def test_log_store_clients_consent_and_duplicates(tmp_path):
    store = LogStore(tmp_path, None)
    assert store.add_sets(_sets()) == (17, 0)
    assert store.add_sets(_sets()) == (0, 17)                                      # nothing added twice
    with pytest.raises(PermissionError, match="consent"):
        store.add_sets(_sets(), client="Anna Rossi")
    assert store.add_sets(_sets()[:2], client="Anna Rossi", consent=True) == (2, 0)
    assert store.clients() == ["anna_rossi", "me"] and len(store.sets("Anna Rossi")) == 2
    assert len(store.sets()) == 17
    with pytest.raises(FileNotFoundError):
        store.sets("nobody")
    with pytest.raises(ValueError):
        store.folder("../escape", create=True, consent=True)
    other_user = LogStore(tmp_path, "lan-user")
    assert other_user.clients() == []
    store.add_body({"date": "2026-09-01", "weight_kg": 81.0, "waist_cm": 86})
    store.add_body({"date": "2026-09-29", "weight_kg": 79.5, "waist_cm": 84})
    trend = body_trend(store.body())
    assert trend["weight_kg"]["change"] == -1.5 and trend["waist_cm"]["entries"] == 2


def test_log_analysis_prs_volume_and_next_load(tmp_path):
    result = analyse(_sets(), list(exercises.BUILTIN), target_reps=5, target_rpe=8)
    squat = result["exercises"]["Barbell back squat"]
    assert squat["sessions"] == 4 and squat["best_e1rm_kg"] == round(strength.epley(105, 5), 1)
    assert [p["date"] for p in squat["prs"]] == ["2026-09-08", "2026-09-15"]        # the warm-up never counts
    assert squat["next_session"]["load"] == strength.round_to_plates(round(strength.epley(102.5, 5), 1) * 0.811)
    week = result["weeks"]["2026-W36"]
    assert week["sets"] == 4 and week["muscles"]["quads"] == 3 and week["muscles"]["adductors"] == 1.5
    assert result["unmapped_exercises"] == ["Mystery machine"]
    target = chart({"squat": squat["trend"]}, tmp_path / "c.png")
    from PIL import Image
    assert Image.open(target).size == (1000, 520)


# --------------------------------------------------------------------------- #
# Pose geometry (synthetic landmarks)
# --------------------------------------------------------------------------- #

def _side_frame(knee_angle: float, torso: float = 20.0, wrist_x: float = 0.5) -> dict:
    """Right side view: ankle fixed, shin vertical, thigh rotated to give the knee angle; y grows downward."""
    ankle = (0.5, 0.9)
    knee = (0.5, 0.7)
    thigh = math.radians(180 - knee_angle)                     # 0 = thigh vertical above the knee
    hip = (knee[0] - 0.2 * math.sin(thigh), knee[1] - 0.2 * math.cos(thigh))
    lean = math.radians(torso)
    shoulder = (hip[0] + 0.3 * math.sin(lean), hip[1] - 0.3 * math.cos(lean))
    wrist = (wrist_x, shoulder[1] + 0.02)
    frame = {pose.R_ANKLE: ankle, pose.R_KNEE: knee, pose.R_HIP: hip, pose.R_SHOULDER: shoulder,
             pose.R_ELBOW: (shoulder[0], shoulder[1] + 0.01), pose.R_WRIST: wrist}
    frame = {k: (x, y, 0.0, 0.99) for k, (x, y) in frame.items()}
    frame.update({k: (0.5, 0.5, 0.0, 0.1) for k in (pose.L_ANKLE, pose.L_KNEE, pose.L_HIP, pose.L_SHOULDER,
                                                     pose.L_ELBOW, pose.L_WRIST)})
    return frame


def test_angles_depth_and_torso():
    assert pose.angle((1, 0), (0, 0), (0, 1)) == pytest.approx(90)
    assert pose.angle((1, 0), (0, 0), (-1, 0)) == pytest.approx(180)
    frame = _side_frame(70, torso=35)
    angles = pose.joint_angles(frame)
    assert angles["side"] == "right" and angles["knee"] == pytest.approx(70, abs=1e-6)
    assert angles["torso"] == pytest.approx(35, abs=1e-6)
    assert pose.below_parallel(_side_frame(60)) and not pose.below_parallel(_side_frame(120))
    assert pose.torso_angle((0.5, 0.2), (0.5, 0.5)) == pytest.approx(0)


def test_valgus_ratio_front_view():
    frame = {pose.L_ANKLE: (0.4, 0.9), pose.R_ANKLE: (0.6, 0.9), pose.L_KNEE: (0.46, 0.7), pose.R_KNEE: (0.54, 0.7)}
    assert pose.valgus_ratio(frame) == pytest.approx(0.4)
    frame[pose.R_ANKLE] = (0.4, 0.9)
    assert pose.valgus_ratio(frame) is None


def test_rep_counting_and_bar_speed():
    knee = []
    for _ in range(3):                                          # three squats: 170 -> 70 -> 170 degrees
        knee += [170 - 10 * i for i in range(11)] + [70 + 10 * i for i in range(11)]
    knee += [170] * 5
    frames = [_side_frame(a, wrist_x=0.5 + 0.01 * (i % 3)) for i, a in enumerate(knee)]
    result = pose.analyse(frames, fps=10, exercise="squat", view="side", metres_per_height=2.0)
    assert result["repetitions"] == 3 and result["side"] == "right"
    rep = result["reps"][0]
    assert rep["min_knee_angle"] == pytest.approx(70, abs=1e-6) and rep["below_parallel"] is True
    assert rep["concentric_s"] == pytest.approx(1.0) and rep["wrist_horizontal_drift"] == pytest.approx(0.02)
    assert rep["mean_concentric_velocity_m_s"] > 0
    shallow = [_side_frame(a) for a in [170, 150, 130, 120, 130, 150, 170] * 2]
    assert pose.analyse(shallow, 10)["repetitions"] == 0                           # never under the low threshold
    assert pose.count_reps([170, 90, 170, 95, 165, 80], 100, 160) == [(0, 1, 2), (2, 3, 4)]
    with pytest.raises(ValueError):
        pose.analyse([{}, {}], 10)
