"""
I45 sport files (engine/formats/geodata/fit.py, engine/formats/geodata/sport.py):

  - FIT files built in the test by a tiny writer of the protocol (header with CRC, definition and data messages,
    little- and big-endian definitions, a compressed-timestamp record, developer fields, invalid values, the file
    CRC): records / laps / session decoded with scale, offset and units; developer fields skipped safely; CRC
    mismatch, truncation, chained files, non-FIT bytes; an indoor activity without positions;
  - TCX read (laps, trackpoints, ActivityExtension) and written (from FIT, from a timed GPX track), refused without
    times; FIT -> GPX / GeoJSON keep heart rate and power;
  - the activity summary (distance, time, pace or speed, heart rate, power, laps) and the charts PNG;
  - inspect_file / convert_geo_file on a .fit, the upload description, the tool selection (".fit" and "TCX" select
    the tools; "fit" as a word does not), an astronomy FITS file named .fit is not taken for a sport file.
"""

from __future__ import annotations

import asyncio
import json
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from engine.formats.geodata import fit as fitlib
from engine.formats.geodata import measure
from engine.formats.geodata.files import describe, read_geo, write_geo
from engine.formats.geodata.model import GeoError
from engine.formats.geodata.sport import summary

EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)
START = datetime(2026, 5, 1, 7, 0, tzinfo=timezone.utc)
SEMI = 2 ** 31 / 180

# base types
ENUM, UINT8, UINT16, SINT32, UINT32, STRING, UINT16Z = 0x00, 0x02, 0x84, 0x85, 0x86, 0x07, 0x8B
CODES = {ENUM: "B", UINT8: "B", UINT16: "H", SINT32: "i", UINT32: "I", UINT16Z: "H"}


class FitWriter:
    """A tiny writer of the FIT protocol, enough to build test files (the reader under test is engine/formats/geodata/fit.py)."""

    def __init__(self):
        self.body = bytearray()
        self.definitions: dict[int, tuple[str, list[tuple[int, int, int]], int]] = {}

    def define(self, local: int, global_number: int, fields: list[tuple[int, int, int]], big_endian: bool = False,
               developer: list[tuple[int, int, int]] | None = None) -> "FitWriter":
        header = 0x40 | local | (0x20 if developer else 0)
        endian = ">" if big_endian else "<"
        self.body += bytes([header, 0, 1 if big_endian else 0]) + struct.pack(endian + "H", global_number) + bytes([len(fields)])
        for number, size, base in fields:
            self.body += bytes([number, size, base])
        if developer:
            self.body += bytes([len(developer)])
            for number, size, index in developer:
                self.body += bytes([number, size, index])
        self.definitions[local] = (endian, fields, sum(size for _, size, _ in developer or []))
        return self

    def data(self, local: int, *values, compressed_offset: int | None = None) -> "FitWriter":
        endian, fields, developer_bytes = self.definitions[local]
        self.body += bytes([0x80 | (local << 5) | compressed_offset]) if compressed_offset is not None else bytes([local])
        for (number, size, base), value in zip(fields, values):
            if base == STRING:
                self.body += value.encode("utf-8").ljust(size, b"\x00")
            else:
                self.body += struct.pack(endian + CODES[base], value)
        self.body += b"\xAB" * developer_bytes
        return self

    def build(self, header_size: int = 14) -> bytes:
        header = struct.pack("<BBHI4s", header_size, 0x20, 2132, len(self.body), b".FIT")
        if header_size == 14:
            header += struct.pack("<H", fitlib.crc16(header))
        content = header + bytes(self.body)
        return content + struct.pack("<H", fitlib.crc16(content))


def fit_time(moment: datetime) -> int:
    return int((moment - EPOCH).total_seconds())


RECORD_FIELDS = [(253, 4, UINT32), (0, 4, SINT32), (1, 4, SINT32), (2, 2, UINT16), (3, 1, UINT8), (4, 1, UINT8),
                 (5, 4, UINT32), (6, 2, UINT16), (7, 2, UINT16)]
LAP_FIELDS = [(253, 4, UINT32), (2, 4, UINT32), (7, 4, UINT32), (8, 4, UINT32), (9, 4, UINT32), (11, 2, UINT16),
              (13, 2, UINT16), (15, 1, UINT8), (16, 1, UINT8), (19, 2, UINT16), (24, 1, ENUM)]
SESSION_FIELDS = [(253, 4, UINT32), (2, 4, UINT32), (5, 1, ENUM), (6, 1, ENUM), (7, 4, UINT32), (8, 4, UINT32),
                  (9, 4, UINT32), (11, 2, UINT16), (14, 2, UINT16), (15, 2, UINT16), (16, 1, UINT8), (17, 1, UINT8),
                  (20, 2, UINT16), (21, 2, UINT16), (22, 2, UINT16), (26, 2, UINT16)]


def record_values(index: int, lat0: float = 45.0, positions: bool = True) -> tuple:
    """One record every 10 s, 0.0001 degrees north each (11.12 m), climbing 2 m, at 4:30 /km speed (3.704 m/s)."""
    lat = lat0 + index * 0.0001
    return (fit_time(START + timedelta(seconds=10 * index)),
            round(lat * SEMI) if positions else 0x7FFFFFFF, round(9.0 * SEMI) if positions else 0x7FFFFFFF,
            round((100 + 2 * index + 500) * 5), 140 + index, 85, round(index * 11.12 * 100), 3704,
            0xFFFF if index == 2 else 250 + index)            # power invalid in record 2


def running_fit(positions: bool = True, developer: bool = True) -> bytes:
    writer = FitWriter()
    writer.define(0, 0, [(0, 1, ENUM), (1, 2, UINT16), (2, 2, UINT16), (4, 4, UINT32), (8, 12, STRING)])
    writer.data(0, 4, 1, 3121, fit_time(START), "Forerunner")
    writer.define(1, 20, RECORD_FIELDS, developer=[(0, 2, 0)] if developer else None)
    for index in range(4):
        writer.data(1, *record_values(index, positions=positions))
    # a big-endian record definition, then a compressed-timestamp record (local type 2: 10 s after the last record)
    writer.define(2, 20, RECORD_FIELDS[1:], big_endian=True)
    writer.data(2, *record_values(4, positions=positions)[1:], compressed_offset=(fit_time(START) + 40) & 0x1F)
    writer.define(3, 19, LAP_FIELDS)
    writer.data(3, fit_time(START + timedelta(seconds=20)), fit_time(START), 20000, 20000, 2224, 10, 3704, 141, 142, 251, 2)
    writer.data(3, fit_time(START + timedelta(seconds=40)), fit_time(START + timedelta(seconds=20)), 20000, 20000, 2224,
                11, 3704, 143, 144, 253, 7)
    writer.define(4, 18, SESSION_FIELDS)
    writer.data(4, fit_time(START + timedelta(seconds=40)), fit_time(START), 1, 3, 45000, 40000, 4448, 21, 3704, 3800,
                142, 144, 252, 254, 8, 2)
    return writer.build()


# --------------------------------------------------------------------------- #
# The FIT protocol
# --------------------------------------------------------------------------- #

def test_fit_header_definitions_scale_offset_and_developer_fields():
    fit = fitlib.parse_fit(running_fit())
    assert (fit.protocol, fit.profile, fit.crc_ok, fit.header_crc_ok, fit.chained) == ("2.0", "21.32", True, True, 1)
    assert fit.developer_fields == 4                                       # 4 records with one developer field each
    records = fit.of("record")
    assert len(records) == 5
    first, last = records[0].fields, records[4].fields
    assert first["timestamp"] == START and last["timestamp"] == START + timedelta(seconds=40)   # compressed header
    assert first["position_lat"] == pytest.approx(45.0, abs=1e-6) and first["position_long"] == pytest.approx(9.0, abs=1e-6)
    assert first["altitude"] == pytest.approx(100.0) and last["altitude"] == pytest.approx(108.0)  # /5 - 500
    assert (first["heart_rate"], first["cadence"], first["speed"]) == (140, 85, pytest.approx(3.704))
    assert last["distance"] == pytest.approx(44.48) and last["power"] == 254                     # big-endian definition
    assert "power" not in records[2].fields                                # 0xFFFF = invalid
    file_id = fit.of("file_id")[0].fields
    assert file_id["manufacturer"] == "Garmin" and file_id["product_name"] == "Forerunner" and file_id["product"] == 3121
    laps = fit.of("lap")
    assert laps[0].fields["total_timer_time"] == 20.0 and laps[1].fields["lap_trigger"] == "session_end"
    session = fit.of("session")[0].fields
    assert (session["sport"], session["sub_sport"], session["total_distance"], session["total_timer_time"]) == \
        ("running", "trail", 44.48, 40.0)


def test_crc_known_value_mismatch_truncation_chaining_and_non_fit():
    assert fitlib.crc16(b"123456789") == 0xBB3D                            # CRC-16/ARC, the FIT CRC
    data = running_fit()
    damaged = bytearray(data)
    damaged[40] ^= 0x01
    result = fitlib.parse_fit(bytes(damaged))
    assert not result.crc_ok and any("CRC does not match" in n for n in result.notes)
    truncated = fitlib.parse_fit(data[:-30])
    assert not truncated.crc_ok and any("truncated" in n for n in truncated.notes) and truncated.of("record")
    chained = fitlib.parse_fit(data + data)
    assert chained.chained == 2 and len(chained.of("record")) == 10
    with pytest.raises(fitlib.FitError, match="not a FIT file"):
        fitlib.parse_fit(b"SIMPLE  =                    T" + b" " * 50)
    orphan = FitWriter()
    orphan.body += bytes([5]) + b"\x00" * 4                                  # a data message with no definition
    assert any("without a definition" in n for n in fitlib.parse_fit(orphan.build(12)).notes)


def test_fit_activity_summary_laps_and_track(tmp_path):
    path = tmp_path / "run.fit"
    path.write_bytes(running_fit())
    data = read_geo(path)
    assert data.source_format == "FIT (protocol 2.0, profile 21.32)" and data.notes[0] == "CRC checked: valid"
    activity = data.activity
    assert (activity.sport, activity.sub_sport, activity.device) == ("running", "trail", "Garmin product Forerunner")
    assert len(activity.samples) == 5 and len(activity.laps) == 2 and len(data.tracks) == 1
    facts = summary(data)
    assert facts["distance_m"] == pytest.approx(44.48) and facts["timer_s"] == 40 and facts["elapsed_s"] == 45
    assert facts["avg_heart_rate"] == 142 and facts["max_power"] == 254 and facts["calories"] == 21
    assert facts["source"] == "the device's session"
    text = describe(data, file_name="run.fit")
    for expected in ("Activity: running (trail), started 2026-05-01T07:00:00Z, device Garmin product Forerunner",
                     "Distance 44 m, time 0:40 (elapsed 0:45), average pace 4:30 /km (13.3 km/h)",
                     "Heart rate average 142 bpm, max 144 bpm; power average 252 W, max 254 W",
                     "Laps (2):", "1. 22 m in 0:20, 4:30 /km (13.3 km/h), HR 141/142 bpm, 251 W, trigger distance",
                     "Cadence average 85; climb 8 m up, 0 m down; 21 kcal".lower(), "(Totals from the device's session.)",
                     "4 developer field values skipped", "CRC checked: valid", "record 5"):
        assert expected in text, expected
    # Without a session: computed from the samples and laps
    stats = measure.track_stats(data.tracks[0])
    assert stats.length_m == pytest.approx(4 * measure.haversine_m(45, 9, 45.0001, 9), rel=1e-4)   # semicircle rounding


def test_indoor_activity_has_charts_but_no_track(tmp_path):
    from engine.formats.geodata.sport import activity_charts

    path = tmp_path / "indoor.fit"
    path.write_bytes(running_fit(positions=False, developer=False))
    data = read_geo(path)
    assert not data.tracks and any("indoor activity" in n for n in data.notes)
    assert data.activity.samples[0].lat is None and data.activity.samples[0].heart_rate == 140
    chart = activity_charts(data, tmp_path / "chart.png", 700)
    with Image.open(chart) as image:
        assert image.width == 700 and image.height > 400                  # elevation, HR, pace, power, cadence


# --------------------------------------------------------------------------- #
# TCX
# --------------------------------------------------------------------------- #

TCX = b"""<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2"
  xmlns:ns3="http://www.garmin.com/xmlschemas/ActivityExtension/v2">
 <Activities><Activity Sport="Biking"><Id>2026-05-02T09:00:00Z</Id>
  <Lap StartTime="2026-05-02T09:00:00Z"><TotalTimeSeconds>60</TotalTimeSeconds><DistanceMeters>500</DistanceMeters>
   <Calories>15</Calories><AverageHeartRateBpm><Value>130</Value></AverageHeartRateBpm><Intensity>Active</Intensity>
   <TriggerMethod>Manual</TriggerMethod><Track>
    <Trackpoint><Time>2026-05-02T09:00:00Z</Time><Position><LatitudeDegrees>45</LatitudeDegrees><LongitudeDegrees>9</LongitudeDegrees></Position>
     <AltitudeMeters>200</AltitudeMeters><DistanceMeters>0</DistanceMeters><HeartRateBpm><Value>125</Value></HeartRateBpm><Cadence>90</Cadence>
     <Extensions><ns3:TPX><ns3:Speed>8.3</ns3:Speed><ns3:Watts>200</ns3:Watts></ns3:TPX></Extensions></Trackpoint>
    <Trackpoint><Time>2026-05-02T09:01:00Z</Time><Position><LatitudeDegrees>45.0045</LatitudeDegrees><LongitudeDegrees>9</LongitudeDegrees></Position>
     <AltitudeMeters>210</AltitudeMeters><DistanceMeters>500</DistanceMeters><HeartRateBpm><Value>135</Value></HeartRateBpm>
     <Extensions><ns3:TPX><ns3:Watts>220</ns3:Watts></ns3:TPX></Extensions></Trackpoint>
   </Track><Extensions><ns3:LX><ns3:AvgWatts>210</ns3:AvgWatts></ns3:LX></Extensions></Lap>
 </Activity></Activities>
</TrainingCenterDatabase>"""


def test_tcx_read_and_write_round_trip(tmp_path):
    path = tmp_path / "ride.tcx"
    path.write_bytes(TCX)
    data = read_geo(path)
    assert data.source_format == "TCX" and data.activity.sport == "cycling"
    lap = data.activity.laps[0]
    assert (lap.timer_s, lap.distance_m, lap.calories, lap.avg_heart_rate, lap.avg_power) == (60, 500, 15, 130, 210)
    first, second = data.activity.samples
    assert (first.speed, first.power, first.cadence, second.power, second.ele) == (8.3, 200, 90, 220, 210)
    facts = summary(data)
    assert facts["distance_m"] == 500 and facts["timer_s"] == 60 and facts["avg_speed"] == pytest.approx(500 / 60)
    assert "average speed 30.0 km/h" in describe(data)                    # cycling: speed, not pace
    files, notes = write_geo(data, "tcx", tmp_path / "out" / "ride")
    again = read_geo(files[0])
    assert again.activity.laps[0].avg_power == 210 and [s.heart_rate for s in again.activity.samples] == [125, 135]
    assert again.activity.sport == "cycling" and again.activity.samples[1].distance == 500


def test_fit_converts_to_tcx_gpx_geojson_keeping_laps_and_sensors(tmp_path):
    path = tmp_path / "run.fit"
    path.write_bytes(running_fit())
    data = read_geo(path)
    files, _ = write_geo(data, "tcx", tmp_path / "run")
    tcx = read_geo(files[0])
    assert len(tcx.activity.laps) == 2 and tcx.activity.sport == "running"
    assert [len(laps) for laps in (tcx.activity.laps,)] == [2]
    assert [s.heart_rate for s in tcx.activity.samples] == [140, 141, 142, 143, 144]
    assert tcx.activity.laps[1].trigger == "manual"                       # session_end has no TCX equivalent
    files, _ = write_geo(data, "gpx", tmp_path / "run")
    gpx = read_geo(files[0])
    points = gpx.tracks[0].points
    assert [p.heart_rate for p in points] == [140, 141, 142, 143, 144] and points[0].power == 250
    assert points[0].time == START and points[-1].ele == pytest.approx(108)
    files, _ = write_geo(data, "geojson", tmp_path / "run")
    geojson = json.loads(files[0].read_text())
    assert geojson["features"][0]["properties"]["coordinateProperties"]["heart"][:2] == [140, 141]
    # A GPX track with times becomes a TCX activity; without times TCX is refused
    from engine.formats.geodata.files import from_spec
    timed = from_spec({"tracks": [{"points": [[45, 9, 100, "2026-01-01T00:00:00Z"], [45.01, 9, 110, "2026-01-01T00:05:00Z"]]}]})
    files, _ = write_geo(timed, "tcx", tmp_path / "timed")
    assert summary(read_geo(files[0]))["distance_m"] == pytest.approx(1111.95, abs=0.1)
    with pytest.raises(GeoError, match="needs times"):
        write_geo(from_spec({"tracks": [{"points": [[45, 9], [45.01, 9]]}]}), "tcx", tmp_path / "untimed")


# --------------------------------------------------------------------------- #
# Tools, uploads, selection
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="sport"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def test_inspect_file_and_convert_on_a_fit_file(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.formats.geodata import ConvertGeoFileTool

    path = tmp_path / "run.fit"
    path.write_bytes(running_fit())
    context = make_context(services)
    result = asyncio.run(InspectFileTool().run({"path": str(path)}, context))
    assert result.ok, result.output
    assert "Activity: running (trail)" in result.output and "Laps (2):" in result.output
    assert [Path(f).name for f in result.files] == ["run_map.png", "run_charts.png"]
    converted = asyncio.run(ConvertGeoFileTool().run({"path": str(path), "formats": ["tcx", "gpx"]}, context))
    assert converted.ok, converted.output
    assert [Path(f).name for f in converted.files] == ["run.tcx", "run.gpx", "run_map.png", "run_charts.png"]
    # An astronomy FITS file called .fit is not a sport file
    fits = tmp_path / "galaxy.fit"
    fits.write_bytes(b"SIMPLE  =                    T / FITS" + b" " * 2843)
    from engine.tools.formats.geodata import is_geo_input
    assert not is_geo_input(fits) and is_geo_input(path)


def test_uploaded_fit_gets_a_description(services):
    from engine.api.routes.files.files import describe_geo_upload

    info = services.files.save_bytes("upload-sport", "run.fit", running_fit())
    described = asyncio.run(describe_geo_upload(services, info))
    assert described["description"].startswith("FIT (protocol 2.0, profile 21.32) file: 1 track, running 44 m in 0:40")


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(text):
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.tools.framework.registry import ToolRegistry

    selector = ToolSelector(ToolRegistry(), SameVector(), "embed-model")
    return [t.name for t in asyncio.run(selector.select(text, computer_access=True))]


@pytest.mark.parametrize("text", ["analizza corsa.fit", "convert my ride.tcx to gpx", "read this Garmin FIT file",
                                  "exporte mon activité en tcx", "il file fit del mio allenamento"])
def test_sport_requests_get_the_tools(text):
    names = selected(text)
    assert "convert_geo_file" in names and "inspect_file" in names


@pytest.mark.parametrize("text", ["I want to get fit this summer", "does this fit in the box?", "keep fit"])
def test_fit_as_a_word_does_not_select_them(text):
    assert "convert_geo_file" not in selected(text)
