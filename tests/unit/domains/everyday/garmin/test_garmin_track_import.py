"""
GPX / KML import into the Garmin store (agent review I181): a timed track of another app becomes an activity (start,
duration, distance, heart rate, the sport from the track's type), a route without times is skipped with the reason
and never marked as imported, a second import of the same file is skipped, and a folder of the user's brings in its
tracks while a watch's GARMIN folder (its saved routes) does not.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.domains.everyday.garmin import usb
from engine.domains.everyday.garmin.health_fit import import_file
from engine.domains.everyday.garmin.store import GarminStore

UTC = timezone.utc


def _gpx(timed: bool = True) -> str:
    points = []
    for i in range(11):                                   # 10 steps of 0.001 deg of latitude = about 1112 m
        time = f"<time>2026-05-01T07:{i:02d}:00Z</time>" if timed else ""
        hr = f"<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>{140 + i}</gpxtpx:hr>" \
             "</gpxtpx:TrackPointExtension></extensions>" if timed else ""
        points.append(f'<trkpt lat="{45 + i * 0.001:.3f}" lon="9.0"><ele>100</ele>{time}{hr}</trkpt>')
    return ('<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="another app" '
            'xmlns="http://www.topografix.com/GPX/1/1" '
            'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">'
            f'<trk><name>Morning run</name><type>running</type><trkseg>{"".join(points)}</trkseg></trk></gpx>')


@pytest.fixture()
def store(tmp_path):
    return GarminStore(tmp_path / "garmin.sqlite3", UTC)


def test_a_timed_gpx_track_becomes_an_activity(store, tmp_path):
    path = tmp_path / "run.gpx"
    path.write_text(_gpx())
    result = import_file(path, store, tmp_path / "copies", "files")
    assert result.kind == "activity" and not result.skipped
    (activity,) = store.activities()
    assert activity["sport"] == "running" and activity["max_hr"] == 150 and activity["avg_hr"] == pytest.approx(145)
    assert activity["start"] == int(datetime(2026, 5, 1, 7, 0, tzinfo=UTC).timestamp())
    assert activity["distance_m"] == pytest.approx(1112, abs=5)
    assert import_file(path, store, tmp_path / "copies", "files").skipped == "already imported"


def test_a_route_without_times_is_skipped_and_folders(store, tmp_path):
    route = tmp_path / "plan" / "route.gpx"
    route.parent.mkdir()
    route.write_text(_gpx(timed=False))
    skipped = import_file(route, store, tmp_path / "copies", "files")
    assert "no timed track" in skipped.skipped and not store.activities()
    assert "no timed track" in import_file(route, store, tmp_path / "copies", "files").skipped    # not marked

    folder = tmp_path / "exports"
    folder.mkdir()
    (folder / "run.gpx").write_text(_gpx())
    assert [p.name for p in usb.fit_files(folder, tracks=True)] == ["run.gpx"]
    assert usb.fit_files(folder) == []                                     # a watch's folder: no GPX routes
    results = usb.import_folder(folder, store, tmp_path / "copies", "files")
    assert [r.kind for r in results] == ["activity"] and len(store.activities()) == 1
