"""
Garmin Connect's Activities.csv distances (I177, the owner 2026-10-19: the source is km, and "voglio tutto in
metri"): a bare "Distance" column is read as km; a header naming its unit ("Distance (mi)", "Distance (m)",
"Distance (km)") is read in that unit; a header with a unit CarlEgid does not know is not read as a distance (no
wrong number stored). Whatever the source unit, every distance is stored, returned and shown in metres.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.domains.everyday.garmin.connect import _activities_csv
from engine.domains.everyday.garmin.store import GarminStore, to_ts

UTC = timezone.utc
START = f"act:{to_ts(datetime(2026, 9, 22, 7, 30, tzinfo=UTC))}"


@pytest.fixture()
def store(tmp_path):
    return GarminStore(tmp_path / "garmin.sqlite3", UTC)


def _read(tmp_path, store, header: str, value: str) -> dict:
    path = tmp_path / "Activities.csv"
    path.write_text(f"Activity Type,Date,Title,{header},Time\nRunning,2026-09-22 07:30:00,Morning,{value},00:50:10\n",
                    encoding="utf-8")
    assert _activities_csv(path, store) == 1
    return store.activity(START)


@pytest.mark.parametrize(("header", "value", "metres"), [
    ("Distance", "10.02", 10020),
    ("Distance (km)", "10.02", 10020),
    ("DISTANCE (KM)", "5", 5000),
    ("Distance (mi)", "6.2", 6.2 * 1609.344),
    ("Distance (miles)", "1", 1609.344),
    ("Distance (m)", "\"1,500\"", 1500),
    ("Distance (yd)", "100", 91.44),
])
def test_distance_units(tmp_path, store, header, value, metres):
    activity = _read(tmp_path, store, header, value)
    assert activity["distance_m"] == pytest.approx(metres)
    assert activity["duration_s"] == 3010


def test_unknown_unit_not_read_as_distance(tmp_path, store):
    assert _read(tmp_path, store, "Distance (furlongs)", "3")["distance_m"] is None


@pytest.mark.parametrize(("sport", "header", "value", "metres"), [
    ("Pool Swimming", "Distance", "\"1,500\"", 1500),        # Garmin's pool swims: metres in the km column
    ("Open Water Swimming", "Distance", "2.4", 2400),        # a km value stays km
    ("Pool Swimming", "Distance (km)", "1.5", 1500),         # a stated unit wins
    ("Running", "Distance", "\"1,500\"", 1_500_000),         # only swims: a run's value is km as the owner said
])
def test_swim_metres(tmp_path, store, sport, header, value, metres):
    path = tmp_path / "Activities.csv"
    path.write_text(f"Activity Type,Date,{header}\n{sport},2026-09-22 07:30:00,{value}\n", encoding="utf-8")
    assert _activities_csv(path, store) == 1
    assert store.activity(START)["distance_m"] == pytest.approx(metres)


def test_other_columns_with_units_still_matched(tmp_path, store):
    path = tmp_path / "Activities.csv"
    path.write_text("Activity Type,Date,Distance,Avg HR (bpm)\nRunning,2026-09-22 07:30:00,3.5,141\n", encoding="utf-8")
    assert _activities_csv(path, store) == 1
    activity = store.activity(START)
    assert activity["distance_m"] == pytest.approx(3500) and activity["avg_hr"] == 141


def test_distances_shown_in_metres(tmp_path, store):
    """The stored value is metres, and the report and the records name distances in metres, never km."""
    from datetime import date

    from engine.domains.everyday.garmin import analysis, report

    _read(tmp_path, store, "Distance", "10.02")
    store.put_activity({**store.activity(START), "best_efforts": {"1000": 250.0, "5000": 1400.0}})
    records = analysis.records(store)
    assert set(records["best_efforts"]) == {"1000 m", "5000 m"}
    assert records["longest_distance"][0] == pytest.approx(10020)
    html = report.monthly_report(store, date(2026, 9, 1), date(2026, 9, 30), tmp_path / "r.html", None,
                                 {"max_hr": None}, []).read_text()
    assert "<th>distance m</th>" in html and "<td>10020</td>" in html and "km" not in html
