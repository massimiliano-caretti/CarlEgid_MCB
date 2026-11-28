"""
engine/domains/engineering/vehicles (the "vehicles" agent's logic), no hardware, no network: trouble-code decoding (two-byte encoding,
generic table, manufacturer codes only from a declared table), PID formulas and readiness, a scripted ELM327 session
(answers parsed, the read-only whitelist, clearing refused without confirmation), OBD logs (Torque wide CSV, Car
Scanner long CSV), tyres, consumption, trip cost, quotes, the garage store (plan due, full-to-full consumption,
Italian deadlines). Expected values computed by hand.
"""

from __future__ import annotations

from datetime import date

import pytest

from engine.domains.engineering.vehicles import VehicleError, calc, dtc, elm327, garage, logs, pids


# --------------------------------------------------------------------------- #
# Trouble codes
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("pair, code", [((0x04, 0x20), "P0420"), ((0x01, 0x33), "P0133"), ((0x03, 0x01), "P0301"),
                                        ((0xC1, 0x00), "U0100"), ((0x40, 0x35), "C0035"), ((0x92, 0x34), "B1234"),
                                        ((0x24, 0x2F), "P242F"), ((0x11, 0x23), "P1123")])
def test_two_byte_encoding_both_ways(pair, code):
    assert dtc.from_bytes(*pair) == code
    assert dtc.to_bytes(code) == pair


def test_padding_and_parsing():
    assert dtc.from_bytes(0, 0) is None
    assert dtc.normalise(" p 0420 ") == "P0420"
    assert dtc.codes_in("ho P0171 e p0300, poi ancora P0171") == ["P0171", "P0300"]
    with pytest.raises(VehicleError):
        dtc.normalise("X1234")


def test_generic_vs_manufacturer():
    assert dtc.is_generic("P0420") and dtc.is_generic("P2002") and dtc.is_generic("P3400")
    assert not dtc.is_generic("P1234") and not dtc.is_generic("P3000") and not dtc.is_generic("B1234")
    assert dtc.is_generic("U0100") and dtc.is_generic("C0035") and not dtc.is_generic("U1000")


def test_generic_descriptions_from_the_table():
    row = dtc.describe("P0420")
    assert row["description"] == "Catalyst System Efficiency Below Threshold (Bank 1)"
    assert "SAE J2012" in row["source"] and row["area"] == "auxiliary emission controls" and not row["safety"]
    assert dtc.describe("P0305")["description"] == "Cylinder 5 Misfire Detected"
    assert dtc.describe("P0141")["description"] == "O2 Sensor Heater Circuit Malfunction (Bank 1 Sensor 2)"
    assert dtc.describe("P0204")["description"] == "Injector Circuit Malfunction - Cylinder 4"
    unknown = dtc.describe("P0999")
    assert unknown["description"] == "" and "only its structure" in unknown["source"]


def test_manufacturer_codes_only_from_a_declared_table(tmp_path):
    row = dtc.describe("P1234")
    assert row["description"] == "" and "never guess" in row["source"]
    table = tmp_path / "fiat.csv"
    table.write_text("code,description,make\nP1234,Example sensor circuit,Fiat\nP1234,Other meaning,Ford\n",
                     encoding="utf-8")
    loaded = dtc.load_manufacturer_tables([table, tmp_path / "missing.csv"])
    row = dtc.describe("P1234", loaded, make="Ford")
    assert row["description"] == "Other meaning" and str(table) in row["source"]
    both = dtc.describe("P1234", loaded)
    assert both["description"] == "Example sensor circuit" and both["other_descriptions"] == ["Ford: Other meaning"]


def test_safety_codes():
    assert dtc.describe("C0035")["safety"] and dtc.describe("B0001")["safety"] and dtc.describe("U0121")["safety"]
    assert not dtc.describe("P0171")["safety"]


# --------------------------------------------------------------------------- #
# Parameters and readiness
# --------------------------------------------------------------------------- #

def test_pid_formulas():
    assert pids.decode(0x0C, [0x1A, 0xF8])["value"] == 1726.0            # (26*256+248)/4
    assert pids.decode(0x05, [0x7B])["value"] == 83                        # 123-40
    assert pids.decode(0x06, [0x80])["value"] == 0.0
    assert pids.decode(0x07, [0x94])["value"] == pytest.approx(15.625)     # (148-128)*100/128
    assert pids.decode(0x07, [0x94])["outside_typical"] is True
    assert pids.decode(0x42, [0x37, 0x6E])["value"] == pytest.approx(14.19)  # 14190/1000
    assert pids.decode(0x14, [0x5A, 0x80])["value"] == 0.45
    assert pids.lookup("010C").name == "rpm" and pids.lookup("0x05").name == "coolant_temp"
    assert pids.supported([0xBE, 0x1F, 0xA8, 0x13], 0) == [1, 3, 4, 5, 6, 7, 12, 13, 14, 15, 16, 17, 19, 21, 28,
                                                            31, 32]


def test_readiness_spark_and_compression():
    spark = pids.readiness([0x82, 0x07, 0x65, 0x04])
    assert spark["mil_on"] and spark["stored_codes"] == 2 and spark["engine"].startswith("spark")
    names = {m["monitor"]: m["complete"] for m in spark["monitors"]}
    assert names["catalyst"] and not names["evaporative system"] and names["oxygen sensor"]
    assert spark["incomplete"] == ["evaporative system"] and not spark["ready"]
    diesel = pids.readiness([0x00, 0x0F, 0x40, 0x00])
    assert diesel["engine"].startswith("compression") and diesel["ready"]
    assert {m["monitor"] for m in diesel["monitors"]} == {"misfire", "fuel system", "comprehensive components",
                                                          "particulate filter"}


# --------------------------------------------------------------------------- #
# A scripted ELM327 session
# --------------------------------------------------------------------------- #

class ScriptedAdapter:
    """Answers like a CAN car through an ELM327 (echo off); records every request."""

    def __init__(self, answers: dict[str, str] | None = None):
        self.sent: list[str] = []
        self.pending = ""
        self.answers = {
            "ATZ": "\r\rELM327 v1.5\r", "ATE0": "OK", "ATL0": "OK", "ATS0": "OK", "ATH0": "OK", "ATSP0": "OK",
            "0100": "SEARCHING...\r41 00 BE 1F A8 13", "ATDPN": "A6", "ATRV": "12.4V",
            "0120": "41 20 80 00 00 00", "0101": "41 01 82 07 65 04",
            "03": "43 02 04 20 01 71", "07": "47 01 03 01", "0A": "4A 00",
            "0902": "014\r0: 49 02 01 57 46 30\r1: 58 58 58 47 41 4A 44\r2: 31 32 33 34 35 36 37",
            "020200": "42 02 00 04 20", "020C00": "42 0C 00 0B B8", "020500": "42 05 00 6E",
            "010C": "41 0C 0B B8", "0105": "41 05 6E", "0106": "41 06 94", "0107": "41 07 88",
            "04": "44",
        }
        self.answers.update(answers or {})

    def write(self, data: bytes) -> None:
        command = data.decode().strip()
        self.sent.append(command)
        self.pending = self.answers.get(command, "NO DATA")

    def read_until_prompt(self, timeout: float) -> bytes:
        return (self.pending + "\r\r>").encode()

    def close(self) -> None:
        self.closed = True


def test_session_scan_reads_and_decodes():
    adapter = ScriptedAdapter()
    session = elm327.Elm327(adapter)
    info = session.connect()
    assert info["adapter"] == "ELM327 v1.5" and "CAN (11 bit, 500" in info["protocol"]
    assert info["battery_voltage"] == 12.4 and session.is_can
    assert session.codes(0x03) == ["P0420", "P0171"]
    assert session.codes(0x07) == ["P0301"] and session.codes(0x0A) == []
    assert session.vin() == "WF0XXXGAJD1234567"
    assert session.readiness()["incomplete"] == ["evaporative system"]
    frame = session.freeze_frame(("rpm", "coolant_temp"))
    assert frame["code"] == "P0420" and frame["values"]["rpm"]["value"] == 750.0
    assert frame["values"]["coolant_temp"]["value"] == 70
    assert session.supported_pids()[:3] == [1, 3, 4]
    assert "04" not in adapter.sent


def test_non_can_answers_have_no_count_byte():
    session = elm327.Elm327(ScriptedAdapter({"ATDPN": "A3", "03": "43 04 20 01 71 00 00"}))
    session.connect()
    assert not session.is_can and session.codes(0x03) == ["P0420", "P0171"]


def test_live_sample_with_a_fake_clock():
    session = elm327.Elm327(ScriptedAdapter())
    session.connect()
    ticks = iter([0, 0, 0.1, 0.5, 0.5, 0.6, 1.0, 1.0])
    rows = session.sample(["rpm", "coolant_temp"], 1.0, 0.5, clock=lambda: next(ticks), sleep=lambda s: None)
    assert len(rows) == 2 and rows[0]["rpm"] == 750.0 and rows[0]["coolant_temp"] == 70


@pytest.mark.parametrize("command", ["04", "ATMA", "ATPP 0C SV 23", "2E F1 90 00", "10 03", "31 01 FF 00", "ATWM",
                                     "0100 extra", "27 01", "3E 00", "08 01"])
def test_whitelist_refuses_everything_but_reads(command):
    adapter = ScriptedAdapter()
    session = elm327.Elm327(adapter)
    with pytest.raises(VehicleError, match="refused"):
        session.send(command)
    assert adapter.sent == []                                   # nothing reached the adapter


def test_clearing_needs_explicit_confirmation():
    adapter = ScriptedAdapter()
    session = elm327.Elm327(adapter)
    with pytest.raises(VehicleError, match="confirmation"):
        session.clear_codes()
    with pytest.raises(VehicleError):
        session.clear_codes(confirmed="yes")
    assert "04" not in adapter.sent
    assert session.clear_codes(confirmed=True)["cleared"] and adapter.sent == ["04"]


def test_adapter_errors_and_ports():
    session = elm327.Elm327(ScriptedAdapter({"0100": "UNABLE TO CONNECT"}))
    with pytest.raises(VehicleError, match="ignition"):
        session.connect()
    assert elm327.describe_port("192.168.0.10:35000") == {"kind": "tcp", "host": "192.168.0.10", "port": 35000}
    assert elm327.describe_port("ble:AA:BB:CC:DD:EE:FF")["kind"] == "ble"
    assert elm327.describe_port("COM5")["kind"] == "serial" and elm327.describe_port("/dev/rfcomm0")["kind"] == "serial"
    with pytest.raises(VehicleError):
        elm327.describe_port("rm -rf /")


# --------------------------------------------------------------------------- #
# Logs
# --------------------------------------------------------------------------- #

TORQUE = ("GPS Time, Device Time, Longitude, Latitude,GPS Speed (Meters/second), Engine RPM(rpm),"
          "Engine Coolant Temperature(°C),Fuel Trim Bank 1 Short Term(%),Fuel Trim Bank 1 Long Term(%),"
          "Voltage (Control Module)(V),Speed (OBD)(km/h)\n")


def _torque(rows: int = 30) -> str:
    lines = [TORQUE]
    for i in range(rows):
        lines.append(f"x,01-Oct-2026 10:00:{i:02d}.000,10.5,43.8,0,800,{85 + i % 2},6,8,14.1,0\n")
    return "".join(lines)


def test_torque_wide_log_and_checks():
    log = logs.parse_log(_torque())
    assert log["columns"]["Engine RPM(rpm)"] == "rpm" and "GPS Speed (Meters/second)" in log["unknown"]
    assert log["time_column"] == "Device Time" and log["rows"][-1]["t"] == 29
    report = logs.analyse(log)
    checks = {c["check"]: c for c in report["checks"]}
    assert checks["total fuel trim bank 1"]["value_percent"] == 14.0
    assert checks["total fuel trim bank 1"]["result"].startswith("lean")
    assert checks["charging voltage (engine running)"]["result"] == "ok"
    assert checks["warm idle speed"]["mean_rpm"] == 800
    assert report["parameters"]["coolant_temp"]["max"] == 86


def test_car_scanner_long_log_with_decimal_comma_and_fahrenheit():
    text = ("SECONDS;PID;VALUE;UNITS\n0;Engine RPM;800;rpm\n0;Engine coolant temperature;185;°F\n"
            "1;Engine RPM;820,5;rpm\n1;Engine coolant temperature;187;°F\n1;Something odd;3;x\n")
    log = logs.parse_log(text)
    assert log["format"].startswith("long") and log["unknown"] == ["Something odd"]
    assert log["rows"][1]["rpm"] == 820.5 and log["rows"][0]["coolant_temp"] == pytest.approx(85.0)


def test_live_log_round_trip_and_charts(tmp_path):
    rows = [{"t": i * 0.5, "rpm": 800 + i, "stft_b1": 1.0, "ltft_b1": 2.0} for i in range(10)]
    target = logs.write_live_log(rows, tmp_path / "obd_live.csv")
    again = logs.read_log(target)
    assert again["rows"][3]["rpm"] == 803 and again["rows"][3]["t"] == 1.5
    files = logs.charts(rows, tmp_path / "out", "obd_live")
    assert {f.name for f in files} == {"obd_live_speed_rpm.png", "obd_live_fuel_trims.png"}


def test_gpx_trip(tmp_path):
    gpx = tmp_path / "trip.gpx"
    gpx.write_text('<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
                   '<trkpt lat="43.8" lon="10.5"><time>2026-10-01T10:00:00Z</time></trkpt>'
                   '<trkpt lat="43.9" lon="10.5"><time>2026-10-01T10:10:00Z</time></trkpt>'
                   '</trkseg></trk></gpx>', encoding="utf-8")
    result = logs.trip(gpx)
    assert result["distance_km"] == pytest.approx(11.12, abs=0.02) and result["duration_min"] == 10.0


# --------------------------------------------------------------------------- #
# Calculations
# --------------------------------------------------------------------------- #

def test_tyres():
    tyre = calc.parse_tyre("205/55 R16 91V")
    assert tyre["diameter_mm"] == pytest.approx(631.9) and tyre["load_kg"] == 615 and tyre["max_speed_km_h"] == 240
    assert calc.parse_tyre("120/70 ZR17 58W")["load_kg"] == 236
    compare = calc.tyre_compare("205/55 R16 91V", "225/45 R17 91W")
    assert compare["diameter_difference_percent"] == pytest.approx((634.3 / 631.9 - 1) * 100, abs=0.01)
    assert compare["true_speed_when_speedometer_shows_100"] == pytest.approx(100.4, abs=0.05)
    assert "warning" in calc.tyre_compare("205/55 R16 91V", "205/55 R16 88T")
    sizes = [row["size"] for row in calc.tyre_equivalents("205/55 R16 91V")["equivalents"]]
    assert "225/45 R17" in sizes and "205/55 R16" not in sizes
    with pytest.raises(VehicleError):
        calc.parse_tyre("big tyres")


def test_consumption_trip_and_quote():
    result = calc.consumption(500, 30, price=1.8)
    assert result["L_per_100_km"] == 6.0 and result["km_per_L"] == pytest.approx(16.667, abs=0.001)
    assert result["cost_per_km"] == 0.108 and result["mpg_us"] == pytest.approx(39.2, abs=0.05)
    trip = calc.trip_cost(250, 6, 1.8, tolls=20, people=2, round_trip=True)
    assert trip["litres"] == 30.0 and trip["total"] == 74.0 and trip["per_person"] == 37.0 and trip["co2_kg"] == 69.3
    quote = calc.quote_compare([{"operation": "timing belt", "hours": 4.5, "parts": 180},
                                {"operation": "oil change", "hours": 0.5}],
                               {"Timing belt": 3.0}, hourly_rate=50)
    belt = quote["lines"][0]
    assert belt["difference_hours"] == 1.5 and belt["difference_cost"] == 75.0 and "flag" in belt
    assert quote["lines"][1]["standard_hours"] is None and quote["labour_at_rate"] == 250.0


# --------------------------------------------------------------------------- #
# Garage
# --------------------------------------------------------------------------- #

def test_garage_plan_consumption_and_deadlines(tmp_path):
    store = garage.GarageStore(tmp_path, "owner")
    store.add_vehicle({"name": "Panda", "fuel": "petrol", "first_registration": "2022-03-15", "km": 40000})
    with pytest.raises(VehicleError):
        store.add_vehicle({"name": "Panda"})
    store.update("Panda", lambda v: v["services"].append({"date": "2026-01-10", "km": 30000,
                                                          "items": ["engine oil and filter"]}))
    for day, km, litres in (("2026-09-01", 40000, 30), ("2026-09-10", 40500, 31), ("2026-09-20", 41000, 29),
                            ("2026-09-30", 41600, 36)):
        store.update("Panda", lambda v, d=day, k=km, a=litres: v["fuel_log"].append(
            {"date": d, "km": k, "amount": a, "cost": a * 1.8, "full": True}))
    vehicle = store.vehicle(store.load(), "panda")
    rows = {r["item"]: r for r in garage.due(vehicle, today=date(2026, 10, 11))}
    oil = rows["engine oil and filter"]
    assert oil["next_km"] == 45000 and oil["km_left"] == 3400 and oil["next_date"] == "2027-01-10"
    assert oil["status"] == "ok"
    assert rows["timing belt"]["based_on"].startswith("first registration")
    assert "fuel filter" not in rows                                   # petrol: no fuel filter item
    result = garage.consumption(vehicle)
    assert [f["L_per_100_km"] for f in result["fills"]] == [6.2, 5.8, 6.0]
    assert result["average"] == pytest.approx(96 / 1600 * 100, abs=0.001)
    assert result["fills"][0]["cost_per_km"] == pytest.approx(31 * 1.8 / 500, abs=1e-4)

    store.update("Panda", lambda v: v["deadlines"].update({"bollo_expiry": "2026-09-30",
                                                           "insurance_expiry": "2026-11-05"}))
    deadlines = {d["what"]: d for d in garage.deadlines(store.vehicle(store.load(), "Panda"), date(2026, 10, 11))}
    assert deadlines["revisione"]["due"] == "2028-03-31"           # 4 years after 2022-03 rounded to month end
    assert deadlines["bollo"]["due"] == "2026-10-31" and deadlines["bollo"]["status"] == "within 30 days"
    assert deadlines["insurance"]["grace_until"] == "2026-11-20"
    store.update("Panda", lambda v: v["deadlines"].update({"last_revisione": "2026-02-10"}))
    again = {d["what"]: d for d in garage.deadlines(store.vehicle(store.load(), "Panda"))}
    assert again["revisione"]["due"] == "2028-02-29"
    assert (tmp_path / "vehicles" / "owner" / "garage.json").is_file()


def test_garage_ics_events():
    from engine.formats.pim.ics import write_calendar

    vehicle = {"name": "Panda"}
    events = garage.calendar_events(vehicle, [{"what": "bollo", "due": "2026-10-31", "rule": "r"}], 14)
    data = write_calendar(events, name="Panda").decode()
    assert "Panda: bollo" in data and "DTSTART;VALUE=DATE:20261031" in data and "TRIGGER:-P14D" in data


def test_unreadable_garage_is_left_alone(tmp_path):
    store = garage.GarageStore(tmp_path)
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{broken", encoding="utf-8")
    with pytest.raises(VehicleError, match="left as it is"):
        store.load()
    assert store.path.read_text(encoding="utf-8") == "{broken"
