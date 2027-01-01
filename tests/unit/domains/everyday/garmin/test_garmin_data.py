"""
Garmin agent, the data side (engine/domains/everyday/garmin), with small real fixtures and expected values worked out by hand:

  - FIT health files built with the test writer of tests/unit/formats/geodata/test_geo_sport.py: monitoring (16-bit timestamps
    rebuilt across the roll-over, cumulative steps per activity type, stress with invalid codes skipped), sleep
    (stages, the score of the wake-up day), HRV status; strength sets; the derived daily values (resting HR = lowest
    30-minute mean) never replacing a stated value; a file is imported once;
  - the FIT workout writer read back by CarlEgid's parser (CRC, steps, repeat block, targets) and the Connect JSON;
    plans (progression, easy weeks, taper);
  - analysis: periods, summaries and trend, comparison, alerts against the user's baseline (and none without
    enough baseline), Pearson / Spearman with the Student-t p-value, TRIMP, zones, load, records, Epley;
  - Gadgetbridge (read-only, nothing written next to the database), Garmin Connect export JSON / CSV, Garmin Connect
    sync through a fake library (MFA, tokens, failing calls reported);
  - live: the Bluetooth heart-rate / speed / power measurements, the ANT+ page, zone cues with hold and interval,
    listeners; the BLE manager with a fake bleak;
  - USB: the watch found by its GARMIN folder and model, files copied (originals untouched), a workout delivered to
    NewFiles without replacing anything; reports (CSV, chart PNG, HTML).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sqlite3
import struct
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from engine.domains.everyday.garmin import analysis
from engine.domains.everyday.garmin.store import GarminStore, day_of, to_ts
from tests.unit.formats.geodata import test_geo_sport as geo
from tests.unit.formats.geodata.test_geo_sport import ENUM, UINT8, UINT16, UINT32, FitWriter, fit_time

SINT16 = 0x83
geo.CODES.setdefault(SINT16, "h")
UTC = timezone.utc


@pytest.fixture()
def store(tmp_path):
    return GarminStore(tmp_path / "garmin.sqlite3", UTC)


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# --------------------------------------------------------------------------- #
# FIT health files
# --------------------------------------------------------------------------- #

T0 = (fit_time(datetime(2026, 9, 10, 1, 0, tzinfo=UTC)) & ~0xFFFF) + 65500          # low 16 bits near the roll-over


def monitoring_fit() -> bytes:
    writer = FitWriter()
    writer.define(0, 0, [(0, 1, ENUM), (1, 2, UINT16)]).data(0, 32, 1)
    writer.define(1, 55, [(253, 4, UINT32), (5, 1, ENUM), (3, 4, UINT32)])
    writer.data(1, T0, 6, 1000)                                        # walking 1000 steps so far
    writer.define(2, 55, [(26, 2, UINT16), (27, 1, UINT8)])
    rates = [70] * 60 + [50] * 40 + [80] * 20                          # one sample a minute for two hours
    for index, rate in enumerate(rates):
        writer.data(2, (T0 + 60 * index) & 0xFFFF, rate)
    writer.define(3, 55, [(253, 4, UINT32), (5, 1, ENUM), (3, 4, UINT32)])
    writer.data(3, T0 + 7000, 6, 3500).data(3, T0 + 7000, 1, 500)    # walking 3500, running 500
    writer.define(4, 227, [(0, 2, SINT16), (1, 4, UINT32)])
    for offset, value in ((0, 20), (180, 40), (360, -1), (540, 60)):
        writer.data(4, value, T0 + offset)
    return writer.build()


def epoch(raw_fit_seconds: int) -> int:
    return int((geo.EPOCH + timedelta(seconds=raw_fit_seconds)).timestamp())


def test_monitoring_heart_rate_steps_stress_and_resting_hr(store, tmp_path):
    from engine.domains.everyday.garmin.health_fit import import_file

    path = write(tmp_path / "GARMIN" / "Monitor" / "m1.fit", monitoring_fit())
    result = import_file(path, store, copy_to=tmp_path / "copies")
    assert result.kind == "monitoring" and not result.skipped
    heart = store.samples("heart_rate")
    assert [ts for ts, _ in heart] == [epoch(T0) + 60 * i for i in range(120)]   # rebuilt across the roll-over
    day = day_of(epoch(T0), UTC)
    assert store.daily("steps")[day] == 4000                                     # 3500 walking + 500 running
    assert store.daily("steps_walking")[day] == 3500
    assert store.daily("stress_avg")[day] == 40.0                                # -1 (off wrist) skipped
    assert store.daily("resting_hr")[day] == 50.0                                # lowest 30-minute mean
    assert (tmp_path / "copies" / "m1.fit").read_bytes() == path.read_bytes()
    assert import_file(path, store).skipped == "already imported"
    # a stated value is never replaced by a derived one, a larger stated one replaces it
    assert not store.put_daily(day, "steps", 100, "x", derived=True)
    assert not store.put_daily(day, "steps", 3000, "watch", mode="max")
    assert store.put_daily(day, "resting_hr", 52, "garmin_connect")
    assert not store.put_daily(day, "resting_hr", 49, "derived", derived=True)


def sleep_fit(start: datetime) -> bytes:
    writer = FitWriter()
    writer.define(0, 0, [(0, 1, ENUM)]).data(0, 49)
    writer.define(1, 275, [(253, 4, UINT32), (0, 1, ENUM)])
    for minutes, level in ((0, 2), (60, 3), (150, 4), (180, 1), (190, 2), (250, 1)):
        writer.data(1, fit_time(start + timedelta(minutes=minutes)), level)
    writer.define(2, 346, [(6, 1, UINT8), (11, 1, UINT8), (15, 2, UINT16)]).data(2, 82, 2, 2550)
    return writer.build()


def test_sleep_stages_score_and_hrv_status(store, tmp_path):
    from engine.domains.everyday.garmin.health_fit import import_file

    start = datetime(2026, 9, 9, 23, 0, tzinfo=UTC)
    result = import_file(write(tmp_path / "s.fit", sleep_fit(start)), store)
    assert result.kind == "sleep"
    wake = "2026-09-10"
    sources = store.daily_sources(wake)
    assert sources["sleep_score"][0] == 82 and not sources["sleep_score"][2]
    # light 60 + 60, deep 90, rem 30, awake 10 (the final awake marks the wake-up)
    assert sources["sleep_deep_min"][0] == 90 and sources["sleep_light_min"][0] == 120
    assert sources["sleep_rem_min"][0] == 30 and sources["sleep_awake_min"][0] == 10
    assert sources["sleep_total_min"][0] == 240 and sources["sleep_total_min"][2]       # derived

    writer = FitWriter()
    writer.define(0, 370, [(253, 4, UINT32), (0, 2, UINT16), (1, 2, UINT16), (6, 1, ENUM)])
    writer.data(0, fit_time(datetime(2026, 9, 10, 6, 0, tzinfo=UTC)), 45 * 128, 48 * 128 + 64, 4)
    import_file(write(tmp_path / "h.fit", writer.build()), store)
    assert store.daily("hrv_weekly")[wake] == 45 and store.daily("hrv_last_night")[wake] == 48.5
    assert store.daily("hrv_status")[wake] == 4                                  # balanced


def strength_fit() -> bytes:
    start = datetime(2026, 9, 12, 18, 0, tzinfo=UTC)
    writer = FitWriter()
    writer.define(0, 0, [(0, 1, ENUM)]).data(0, 4)
    writer.define(1, 225, [(254, 4, UINT32), (0, 4, UINT32), (3, 2, UINT16), (4, 2, UINT16), (5, 1, UINT8),
                           (6, 4, UINT32), (7, 2, UINT16)])
    for minute, reps, kg, kind, category in ((0, 10, 60, 1, 28), (2, 0, 0, 0, 65534), (3, 8, 70, 1, 28),
                                             (6, 5, 80, 1, 0)):
        moment = fit_time(start + timedelta(minutes=minute))
        writer.data(1, moment + 40, 40000, reps, kg * 16, kind, moment, category)
    writer.define(2, 18, [(253, 4, UINT32), (2, 4, UINT32), (5, 1, ENUM), (6, 1, ENUM), (7, 4, UINT32),
                          (8, 4, UINT32), (24, 1, UINT8)])
    writer.data(2, fit_time(start + timedelta(minutes=10)), fit_time(start), 10, 20, 600000, 540000, 31)
    return writer.build()


def test_strength_sets_and_epley(store, tmp_path):
    from engine.domains.everyday.garmin.health_fit import import_file

    result = import_file(write(tmp_path / "strength.fit", strength_fit()), store)
    start = to_ts(datetime(2026, 9, 12, 18, 0, tzinfo=UTC))
    assert result.kind == "activity" and result.activity == f"act:{start}" and result.sets == 3   # rest set skipped
    activity = store.activity(result.activity)
    assert activity["sport"] == "training" and activity["sub_sport"] == "strength_training"
    assert activity["training_effect"] == 3.1 and activity["duration_s"] == 540
    sets = store.strength_sets([result.activity])
    assert [(s["exercise"], s["reps"], s["weight_kg"]) for s in sets] == [("squat", 10, 60), ("squat", 8, 70),
                                                                          ("bench_press", 5, 80)]
    summary = analysis.strength_summary(store, date(2026, 9, 12), date(2026, 9, 12))
    assert summary["squat"]["volume_kg"] == 1160 and summary["squat"]["best_1rm_kg"] == 88.7   # 70 x (1 + 8/30)
    assert summary["bench_press"]["best_1rm_kg"] == 93.3 and summary["squat"]["heaviest_kg"] == 70


def test_activity_from_fit_histogram_and_best_efforts(store, tmp_path):
    from engine.domains.everyday.garmin.health_fit import best_efforts, hr_histogram, import_file
    from engine.formats.geodata.model import TrackPoint

    result = import_file(write(tmp_path / "run.fit", geo.running_fit()), store)
    activity = store.activity(result.activity)
    assert activity["sport"] == "running" and activity["distance_m"] == 44.48 and activity["avg_hr"] == 142
    assert activity["hr_seconds"] == {"140": 10, "141": 10, "142": 10, "143": 10}
    start = datetime(2026, 1, 1, tzinfo=UTC)
    samples = [TrackPoint(None, None, time=start + timedelta(seconds=i), heart_rate=120 if i < 10 else 150)
               for i in range(15)]
    assert hr_histogram(samples) == {"120": 10.0, "150": 4.0}
    # 4 m/s for 1200 s, then 5 m/s for 300 s: the fastest 1 km is inside the fast part (200 s)
    points, distance = [], 0.0
    for second in range(1501):
        points.append(TrackPoint(None, None, time=start + timedelta(seconds=second), distance=distance))
        distance += 4.0 if second < 1200 else 5.0
    efforts = best_efforts(points)
    assert efforts["400"] == 80.0 and efforts["1000"] == 200.0 and "5000" in efforts
    assert efforts["5000"] == 300 + 3500 / 4                                 # the fast 1500 m + 3500 m at 4 m/s
    assert "10000" not in efforts


# --------------------------------------------------------------------------- #
# Workouts and plans
# --------------------------------------------------------------------------- #

SPEC = {"name": "4x1km", "sport": "running", "steps": [
    {"type": "warmup", "duration": "10min", "target": "z2"},
    {"repeat": 4, "steps": [{"type": "interval", "duration": "1km", "target": "pace 4:20-4:40"},
                            {"type": "recovery", "duration": "90s", "target": "hr 120-135"}]},
    {"type": "cooldown", "duration": "lap"}]}


def test_workout_fit_written_and_read_back():
    from engine.domains.everyday.garmin.workouts import connect_workout, describe_steps, fit_steps, workout_fit
    from engine.formats.geodata.fit import parse_fit

    data = workout_fit(SPEC)
    fit = parse_fit(data)
    assert fit.crc_ok and fit.header_crc_ok
    assert fit.of("file_id")[0].fields["type"] == 5
    workout = fit.of("workout")[0].fields
    assert workout["wkt_name"] == "4x1km" and workout["sport"] == "running" and workout["num_valid_steps"] == 5
    steps = [m.fields for m in fit.of("workout_step")]
    assert steps[0]["duration_type"] == 0 and steps[0]["duration_value"] == 600_000 and steps[0]["target_value"] == 2
    assert steps[1]["duration_type"] == 1 and steps[1]["duration_value"] == 100_000          # 1 km in cm
    # pace 4:40 /km = 1000/280 m/s -> 3571 mm/s (low), 4:20 = 1000/260 -> 3846 (high)
    assert (steps[1]["custom_target_value_low"], steps[1]["custom_target_value_high"]) == (3571, 3846)
    assert (steps[2]["custom_target_value_low"], steps[2]["custom_target_value_high"]) == (220, 235)   # bpm + 100
    assert steps[3]["duration_type"] == 6 and steps[3]["duration_value"] == 1 and steps[3]["target_value"] == 4
    assert steps[4]["duration_type"] == 5 and steps[4]["intensity"] == "cooldown"
    assert describe_steps(fit_steps(SPEC["steps"]))[3] == "4. repeat steps 2-3 x4"
    connect = connect_workout(SPEC)
    group = connect["workoutSegments"][0]["workoutSteps"][1]
    assert group["type"] == "RepeatGroupDTO" and group["numberOfIterations"] == 4 and group["stepOrder"] == 2
    assert [s["stepOrder"] for s in group["workoutSteps"]] == [3, 4]
    assert group["workoutSteps"][1]["targetValueOne"] == 120 and group["workoutSteps"][0]["endConditionValue"] == 1000


def test_workout_errors_and_strength_steps():
    from engine.domains.everyday.garmin.workouts import WorkoutError, fit_steps, parse_duration, parse_target

    assert parse_duration("1:30") == ("time", 90) and parse_duration("12 reps") == ("reps", 12)
    assert parse_duration("1mi") == ("distance", 1609.344) and parse_duration("400m") == ("distance", 400)
    assert parse_target("power 200-250") == {"kind": "power", "low": 200, "high": 250}
    with pytest.raises(WorkoutError):
        parse_duration("forever")
    with pytest.raises(WorkoutError):
        fit_steps([{"repeat": 2, "steps": [{"repeat": 2, "steps": [{"duration": "1min"}]}]}])
    with pytest.raises(WorkoutError):
        fit_steps([{"type": "active", "duration": "10 reps", "exercise": "levitation"}])
    step = fit_steps([{"type": "active", "duration": "10 reps", "exercise": "squat", "weight_kg": 60}])[0]
    assert step["exercise_category"] == 28 and step["duration_type"] == "reps" and step["exercise_weight_kg"] == 60


def test_plan_progression_deload_and_taper():
    from engine.domains.everyday.garmin.workouts import plan, weekly_minutes

    # 150 x 1.08^n, week 4 easier (x0.75 of week 3), then the build resumes, taper for a 10k
    assert weekly_minutes(150, 8, "10k") == [150, 162, 175, 131, 189, 204, 220, 154]
    result = plan("10k", 8, 4, 150, date(2026, 10, 14))
    assert result["weeks"][0]["start"] == "2026-10-12"                         # a Monday
    kinds = [s["kind"] for s in result["weeks"][0]["sessions"]]
    assert kinds == ["easy", "intervals", "tempo", "long"]
    assert sum(k in ("intervals", "tempo") for k in kinds) <= 2
    assert result["weeks"][0]["sessions"][3]["minutes"] == 45                   # 30 % of 150


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def test_periods_summary_and_compare(store):
    today = date(2026, 10, 10)
    assert analysis.parse_period("last_month", today)[:2] == (date(2026, 9, 1), date(2026, 9, 30))
    assert analysis.parse_period("this_week", today)[0] == date(2026, 10, 5)
    assert analysis.parse_period("30d", today)[0] == date(2026, 9, 11)
    assert analysis.parse_period("2026-02", today)[1] == date(2026, 2, 28)
    with pytest.raises(ValueError):
        analysis.parse_period("someday", today)
    for i in range(30):
        day = date(2026, 9, 1) + timedelta(days=i)
        store.put_daily(day.isoformat(), "resting_hr", 50 + i * 0.1, "watch")
        store.put_daily((day + timedelta(days=30)).isoformat(), "resting_hr", 55, "watch")
    summary = analysis.summarise("resting_hr", store.daily("resting_hr", "2026-09-01", "2026-09-30"))
    assert summary.n == 30 and summary.mean == pytest.approx(51.45)
    assert summary.slope_per_week == pytest.approx(0.7)                         # 0.1 a day
    row = analysis.compare(store, ["resting_hr"], (date(2026, 10, 1), date(2026, 10, 30)),
                           (date(2026, 9, 1), date(2026, 9, 30)))[0]
    assert row["change"] == pytest.approx(3.55) and row["pct"] == pytest.approx(3.55 / 51.45 * 100)


def test_alerts_relative_to_the_baseline(store):
    today = date(2026, 10, 10)
    assert analysis.alerts(store, today) == []
    for i in range(1, 29):
        day = (today - timedelta(days=2 + i)).isoformat()
        store.put_daily(day, "resting_hr", 49 + i % 3, "watch")
        store.put_daily(day, "hrv_last_night", 58 + 2 * (i % 3), "watch")
        store.put_daily(day, "sleep_total_min", 420, "watch")
    for offset, (rate, hrv) in enumerate(((58, 41), (59, 40), (60, 39))):
        day = (today - timedelta(days=2 - offset)).isoformat()
        store.put_daily(day, "resting_hr", rate, "watch")
        store.put_daily(day, "hrv_last_night", hrv, "watch")
        store.put_daily(day, "sleep_total_min", 415, "watch")
    kinds = {a["kind"] for a in analysis.alerts(store, today)}
    assert kinds == {"resting_hr_up", "hrv_low", "recovery"}                   # sleep within the usual range
    alert = next(a for a in analysis.alerts(store, today) if a["kind"] == "resting_hr_up")
    assert alert["baseline"] == 50 and alert["values"] == [58, 59, 60]


def test_not_enough_baseline_says_nothing(store):
    today = date(2026, 10, 10)
    for i in range(6):
        store.put_daily((today - timedelta(days=i)).isoformat(), "resting_hr", 50 if i > 2 else 70, "watch")
    assert analysis.alerts(store, today) == []


def test_correlation_and_p_values():
    assert analysis.p_value(0.5, 10) == pytest.approx(0.1411, abs=5e-4)        # t = 1.633, df = 8
    assert analysis.p_value(0.8, 12) == pytest.approx(0.00177, abs=1e-4)       # t = 4.216, df = 10
    assert analysis.p_value(0.0, 20) == pytest.approx(1.0)
    a = {f"2026-09-{d:02d}": float(d) for d in range(1, 21)}
    b = {f"2026-09-{d:02d}": 2.0 * (d - 1) + 1 for d in range(2, 22)}          # b of the next day = 2a + 1
    result = analysis.correlate(a, b, lag=1)
    assert result["n"] == 20 and result["pearson"] == pytest.approx(1.0) and result["spearman"] == pytest.approx(1.0)
    assert analysis._ranks([3, 1, 3, 2]) == [3.5, 1, 3.5, 2]


def test_zones_trimp_load_and_records(store):
    limits = {"max_hr": 190.0, "rest_hr": 50.0, "gender": "male"}
    assert analysis.zones(limits) == [(1, 95.0, 114.0), (2, 114.0, 133.0), (3, 133.0, 152.0), (4, 152.0, 171.0),
                                      (5, 171.0, 190.0)]
    assert analysis.zones(limits, "hrr")[0] == (1, 120.0, 134.0)                # 50 + 0.5 x 140
    assert analysis.zone_of(200, analysis.zones(limits)) == 5 and analysis.zone_of(90, analysis.zones(limits)) == 0
    reserve = 100 / 140
    assert analysis.trimp({"150": 600}, 50, 190) == pytest.approx(10 * reserve * 0.64 * math.exp(1.92 * reserve))
    assert analysis.trimp({"150": 600}, 50, 190, "female") == pytest.approx(10 * reserve * 0.86 * math.exp(1.67 * reserve))
    today = date(2026, 10, 10)
    start = to_ts(datetime(2026, 10, 9, 7, 0, tzinfo=UTC))
    store.put_activity({"id": f"act:{start}", "start": start, "sport": "running", "duration_s": 1800,
                        "distance_m": 6000, "max_hr": 185, "hr_seconds": {"150": 1800},
                        "best_efforts": {"1000": 290.0, "5000": 1500.0}})
    status = analysis.load_status(store, today, limits)
    one = 30 * reserve * 0.64 * math.exp(1.92 * reserve)
    assert status["week_trimp"] == pytest.approx(one) and status["acwr"] == pytest.approx(4.0)   # one session only
    assert status["acute"] > status["chronic"] > 0
    records = analysis.records(store)
    assert records["best_efforts"] == {"1000 m": (290.0, "2026-10-09"), "5000 m": (1500.0, "2026-10-09")}
    assert records["longest_distance"] == (6000, "2026-10-09", "running")
    store.put_meta("profile", {"age": 40})
    assert analysis.heart_limits(store, today)["max_source"].startswith("the highest heart rate")
    assert analysis.heart_limits(store, today, configured_max=180)["max_hr"] == 180


# --------------------------------------------------------------------------- #
# Gadgetbridge, Garmin Connect export and online sync
# --------------------------------------------------------------------------- #

def gadgetbridge_db(path: Path) -> Path:
    conn = sqlite3.connect(path)
    base = int(datetime(2026, 9, 20, 0, 0, tzinfo=UTC).timestamp())
    conn.execute("CREATE TABLE GARMIN_ACTIVITY_SAMPLE (TIMESTAMP INTEGER, DEVICE_ID INTEGER, HEART_RATE INTEGER, "
                 "STEPS INTEGER)")
    conn.executemany("INSERT INTO GARMIN_ACTIVITY_SAMPLE VALUES (?, 1, ?, ?)",
                     [(base + 60 * i, 255 if i == 5 else 55 + (i % 2), 10) for i in range(60)])
    conn.execute("CREATE TABLE GARMIN_STRESS_SAMPLE (TIMESTAMP INTEGER, STRESS INTEGER)")
    conn.executemany("INSERT INTO GARMIN_STRESS_SAMPLE VALUES (?, ?)",
                     [((base + 600) * 1000, 30), ((base + 1200) * 1000, -2), ((base + 1800) * 1000, 50)])
    conn.execute("CREATE TABLE GARMIN_BODY_ENERGY_SAMPLE (TIMESTAMP INTEGER, ENERGY INTEGER)")
    conn.executemany("INSERT INTO GARMIN_BODY_ENERGY_SAMPLE VALUES (?, ?)", [((base + 60) * 1000, 85), ((base + 7200) * 1000, 40)])
    conn.execute("CREATE TABLE GARMIN_HRV_SUMMARY_SAMPLE (TIMESTAMP INTEGER, WEEKLY_AVERAGE INTEGER, "
                 "LAST_NIGHT_AVERAGE INTEGER, STATUS_NUM INTEGER)")
    conn.execute("INSERT INTO GARMIN_HRV_SUMMARY_SAMPLE VALUES (?, 44, 47, 2)", ((base + 3600) * 1000,))
    conn.execute("CREATE TABLE BASE_ACTIVITY_SUMMARY (START_TIME INTEGER, END_TIME INTEGER, NAME TEXT)")
    conn.execute("INSERT INTO BASE_ACTIVITY_SUMMARY VALUES (?, ?, 'Walk')", ((base + 900) * 1000, (base + 2700) * 1000))
    conn.commit()
    conn.close()
    return path


def test_gadgetbridge_read_only_import(store, tmp_path):
    from engine.domains.everyday.garmin.gadgetbridge import import_database

    db = gadgetbridge_db(tmp_path / "Gadgetbridge")
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    report = import_database(db, store)
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Gadgetbridge", "garmin.sqlite3"]   # no journal left
    day = "2026-09-20"
    assert report["tables"]["GARMIN_ACTIVITY_SAMPLE"] == 59                     # 255 = invalid
    assert store.daily("steps")[day] == 600 and store.daily("stress_avg")[day] == 40.0
    assert store.daily("body_battery_max")[day] == 85 and store.daily("body_battery_min")[day] == 40
    assert store.daily("hrv_last_night")[day] == 47 and store.daily("hrv_status")[day] == 2
    start = int(datetime(2026, 9, 20, 0, 15, tzinfo=UTC).timestamp())
    assert store.activity(f"act:{start}")["duration_s"] == 1800


def test_connect_export_json_and_csv(store, tmp_path):
    from engine.domains.everyday.garmin.connect import import_export

    folder = tmp_path / "export" / "DI_CONNECT"
    folder.mkdir(parents=True)
    (folder / "2026_sleepData.json").write_text(json.dumps([{
        "calendarDate": "2026-09-21", "deepSleepSeconds": 3600, "lightSleepSeconds": 14400, "remSleepSeconds": 5400,
        "awakeSleepSeconds": 600, "sleepScores": {"overallScore": 77}}]))
    (folder / "UDSFile_2026.json").write_text(json.dumps([{
        "calendarDate": "2026-09-21", "totalSteps": 9876, "restingHeartRate": 51,
        "allDayStress": {"aggregatorList": [{"type": "TOTAL", "averageStressLevel": 28}]},
        "bodyBattery": {"bodyBatteryStatList": [{"bodyBatteryStatType": "HIGHEST", "statsValue": 90}]}}]))
    (folder / "x_summarizedActivities.json").write_text(json.dumps([{"summarizedActivitiesExport": [{
        "activityId": 1, "name": "Ride", "activityType": "cycling", "startTimeGmt": 1789970400000,
        "duration": 3600000, "distance": 3000000, "avgHr": 130, "elevationGain": 25000}]}]))
    (folder / "Activities.csv").write_text("Activity Type,Date,Title,Distance,Time,Avg HR,Max HR,Calories\n"
                                           "Running,2026-09-22 07:30:00,Morning,10.02,00:50:10,150,171,\"1,234\"\n")
    (folder / "notes.json").write_text("{}")
    report = import_export([tmp_path / "export"], store)
    assert report["files"] == 4 and report["skipped"] == ["notes.json"]
    assert store.daily("sleep_total_min")["2026-09-21"] == 390 and store.daily("sleep_score")["2026-09-21"] == 77
    assert store.daily("steps")["2026-09-21"] == 9876 and store.daily("stress_avg")["2026-09-21"] == 28
    ride = store.activity("act:1789970400")
    assert ride["distance_m"] == 30000 and ride["duration_s"] == 3600 and ride["ascent_m"] == 250
    run = store.activity(f"act:{to_ts(datetime(2026, 9, 22, 7, 30, tzinfo=UTC))}")
    assert run["distance_m"] == pytest.approx(10020) and run["duration_s"] == 3010 and run["calories"] == 1234


class FakeGarth:
    def __init__(self):
        self.dumped = []

    def dump(self, folder):
        self.dumped.append(folder)
        Path(folder, "oauth2_token.json").write_text("{}")


class FakeGarmin:
    instances: list = []
    calls: list = []

    def __init__(self, email=None, password=None, return_on_mfa=False):
        self.email, self.password, self.garth = email, password, FakeGarth()
        FakeGarmin.instances.append(self)

    def login(self, tokenstore=None):
        FakeGarmin.calls.append(("login", tokenstore))
        if tokenstore:
            return None
        return ("needs_mfa", {"state": 1})

    def resume_login(self, state, code):
        FakeGarmin.calls.append(("resume", code))

    def get_stats(self, day):
        FakeGarmin.calls.append(("stats", day))
        return {"totalSteps": 8000, "restingHeartRate": 52, "averageStressLevel": -1,
                "bodyBatteryHighestValue": 80, "moderateIntensityMinutes": 10, "vigorousIntensityMinutes": 5}

    def get_sleep_data(self, day):
        return {"dailySleepDTO": {"sleepTimeSeconds": 25200, "deepSleepSeconds": 3600,
                                  "sleepScores": {"overall": {"value": 80}}}}

    def get_hrv_data(self, day):
        return {"hrvSummary": {"lastNightAvg": 50, "weeklyAvg": 48, "status": "BALANCED"}}

    def get_training_readiness(self, day):
        raise RuntimeError("HTTP 500 password=hunter2")

    def get_activities_by_date(self, start, end):
        return [{"activityId": 7, "startTimeGMT": "2026-09-23 06:00:00", "activityType": {"typeKey": "running"},
                 "duration": 1800.0, "distance": 5000.0, "averageHR": 140, "activityTrainingLoad": 85.0}]


class FakeModule:
    Garmin = FakeGarmin


def test_connect_sync_with_mfa_tokens_and_reported_failures(store, tmp_path, monkeypatch):
    from engine.domains.everyday.garmin.connect import ConnectError, ConnectSession, credentials_help, sync

    data = tmp_path / "data"
    monkeypatch.delenv("CARLEGID_GARMIN_EMAIL", raising=False)
    monkeypatch.delenv("CARLEGID_GARMIN_PASSWORD", raising=False)
    with pytest.raises(ConnectError) as missing:
        ConnectSession(data, FakeModule).login()
    assert str(missing.value) == credentials_help(data)
    monkeypatch.setenv("CARLEGID_GARMIN_EMAIL", "me@example.org")
    monkeypatch.setenv("CARLEGID_GARMIN_PASSWORD", "secret-pass")
    FakeGarmin.calls.clear()
    assert ConnectSession(data, FakeModule).login() == "needs_mfa"
    session = ConnectSession(data, FakeModule)
    assert session.login("123456") == "ok"
    assert ("resume", "123456") in FakeGarmin.calls
    tokens = data / "secrets" / "garmin_tokens"
    assert (tokens / "oauth2_token.json").exists() and (tokens.stat().st_mode & 0o777) == 0o700
    again = ConnectSession(data, FakeModule)
    assert again.login() == "ok" and FakeGarmin.calls[-1] == ("login", str(tokens))   # tokens, no password
    report = sync(again, store, date(2026, 9, 22), date(2026, 9, 23))
    assert store.daily("steps")["2026-09-22"] == 8000 and "2026-09-22" not in store.daily("stress_avg")
    assert store.daily("intensity_minutes")["2026-09-23"] == 20                 # moderate + 2 x vigorous
    assert store.daily("sleep_total_min")["2026-09-23"] == 420 and store.daily("hrv_status")["2026-09-23"] == 4
    assert report["activities"] == 1 and store.activity("act:1790143200")["training_load"] == 85.0
    assert any("get_training_readiness: RuntimeError" in p for p in report["problems"])
    assert not any("hunter2" in p for p in report["problems"])                   # no secret in a message
    assert any("get_max_metrics: not in the installed" in p for p in report["problems"])


# --------------------------------------------------------------------------- #
# Live
# --------------------------------------------------------------------------- #

def test_live_parsers():
    from engine.domains.everyday.garmin import live

    assert live.parse_hr_measurement(bytes([0x16, 72, 0x00, 0x04])) == {"heart_rate": 72, "contact": True,
                                                                        "energy_kj": None, "rr_ms": [1000.0]}
    assert live.parse_hr_measurement(bytes([0x01, 0x2C, 0x01]))["heart_rate"] == 300
    assert live.parse_hr_measurement(bytes([0x08, 80, 0x10, 0x00]))["energy_kj"] == 16
    assert live.parse_hr_measurement(bytes([0x04, 60]))["contact"] is False
    rsc = live.parse_rsc_measurement(bytes([0x00, 0x00, 0x03, 180]))
    assert rsc["speed"] == 3.0 and rsc["cadence"] == 180
    assert live.parse_cycling_power(bytes([0, 0, 0xFA, 0x00])) == {"power": 250}
    assert live.parse_ant_hr_page(bytes([0x84, 0, 0, 0, 0x00, 0x04, 7, 65])) == {
        "page": 4, "beat_time_s": 1.0, "beat_count": 7, "heart_rate": 65}


def test_live_cues_hold_interval_and_listeners():
    from engine.domains.everyday.garmin import live

    events = []
    live.add_listener(events.append)
    try:
        session = live.LiveSession(analysis.zones({"max_hr": 200.0}), cue_hold_s=10, cue_interval_s=30)
        cues = [session.add({"heart_rate": 165}, t) for t in range(0, 12)]
        assert cues[10] == "You're in zone 4 (165 bpm)" and [c for c in cues if c] == [cues[10]]
        assert session.add({"heart_rate": 145}, 12) == "" and session.add({"heart_rate": 145}, 25) == ""   # interval
        assert session.add({"heart_rate": 145}, 40) == "You're in zone 3 (145 bpm)"
        assert [e["text"] for e in events if e["type"] == "cue"] == [cues[10], "You're in zone 3 (145 bpm)"]
        assert sum(e["type"] == "sample" for e in events) == 15
    finally:
        live.remove_listener(events.append)


class FakeClient:
    handlers: dict = {}

    def __init__(self, address):
        self.address = address

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def start_notify(self, uuid, handler):
        if uuid.startswith("00002a53"):
            raise RuntimeError("not broadcast")
        FakeClient.handlers[uuid] = handler


class FakeBleak:
    BleakClient = FakeClient

    class BleakScanner:
        @staticmethod
        async def discover(timeout, service_uuids):
            from types import SimpleNamespace
            return [SimpleNamespace(address="AA:BB", name="Forerunner 265")]


def test_live_manager_with_fake_bleak(tmp_path):
    from engine.domains.everyday.garmin import live

    async def scenario():
        assert await live.scan_ble(1, FakeBleak) == [{"address": "AA:BB", "name": "Forerunner 265"}]
        manager = live.LiveManager()
        session = live.LiveSession(analysis.zones({"max_hr": 200.0}))
        await manager.start("ble", session, "AA:BB", 5, FakeBleak)
        for _ in range(20):
            await asyncio.sleep(0)
        FakeClient.handlers[live.HR_MEASUREMENT](None, bytearray([0x00, 150]))
        assert manager.running and manager.session.status()["heart_rate"] == 150
        with pytest.raises(RuntimeError):
            await manager.start("ble", session, "AA:BB", 5, FakeBleak)
        stopped = await manager.stop()
        assert stopped is session and not manager.running
        return stopped

    session = asyncio.run(scenario())
    csv_file = session.write_csv(tmp_path / "live.csv")
    assert csv_file.read_text().splitlines()[1].split(",")[1] == "150"


# --------------------------------------------------------------------------- #
# USB and reports
# --------------------------------------------------------------------------- #

def test_usb_watch_import_and_workout_delivery(store, tmp_path):
    from engine.domains.everyday.garmin import usb
    from engine.domains.everyday.garmin.workouts import workout_fit

    mount = tmp_path / "media" / "WATCH"
    garmin = mount / "GARMIN"
    write(garmin / "Monitor" / "m1.fit", monitoring_fit())
    write(garmin / "Activity" / "run.fit", geo.running_fit())
    (garmin / "GarminDevice.xml").write_text("<Device><Model><Description>Forerunner 265</Description></Model></Device>")
    watches = usb.find_watches([str(mount)])
    assert len(watches) == 1 and watches[0].model == "Forerunner 265"
    before = {p: p.read_bytes() for p in garmin.rglob("*.fit")}
    results = usb.import_folder(watches[0].garmin, store, tmp_path / "copies")
    assert sorted(r.kind for r in results) == ["activity", "monitoring"]
    assert all(p.read_bytes() == data for p, data in before.items())             # the watch is unchanged
    assert (tmp_path / "copies" / "Activity" / "run.fit").exists()
    assert all(r.skipped == "already imported" for r in usb.import_folder(garmin, store, tmp_path / "copies"))
    workout = write(tmp_path / "out" / "intervals.fit", workout_fit(SPEC))
    first = usb.send_workout(workout, watches[0])
    second = usb.send_workout(workout, watches[0])
    assert first.parent == garmin / "NewFiles" and first != second and first.read_bytes() == second.read_bytes()


def test_reports_csv_chart_html(store, tmp_path):
    from PIL import Image

    from engine.domains.everyday.garmin import report

    for i in range(10):
        day = (date(2026, 9, 1) + timedelta(days=i)).isoformat()
        store.put_daily(day, "resting_hr", 50 + i, "watch")
        store.put_daily(day, "sleep_total_min", 400 + i, "watch")
    first, last = date(2026, 9, 1), date(2026, 9, 10)
    csv_file = report.write_daily_csv(store, first, last, ["resting_hr", "steps"], tmp_path / "d.csv")
    assert csv_file.read_text().splitlines()[:2] == ["day,resting_hr,steps", "2026-09-01,50.0,"]
    chart = report.trend_chart(store, first, last, ["resting_hr", "sleep_total_min"], tmp_path / "c.png")
    assert Image.open(chart).size[0] == 1000
    html = report.monthly_report(store, first, last, tmp_path / "r.html", chart, {"max_hr": None}, []).read_text()
    assert "CarlEgid is not a medical device" in html and "data:image/png;base64," in html and "resting_hr" in html
    with pytest.raises(ValueError):
        report.trend_chart(store, first, last, ["vo2max"], tmp_path / "none.png")


def test_fit_profile_still_reads_unknown_fields_by_number():
    from engine.formats.geodata.fit import parse_fit

    writer = FitWriter()
    writer.define(0, 55, [(253, 4, UINT32), (99, 2, UINT16)]).data(0, fit_time(datetime(2026, 1, 1, tzinfo=UTC)), 7)
    message = parse_fit(writer.build()).of("monitoring")[0]
    assert message.fields["field_99"] == 7 and struct.calcsize("<H") == 2
