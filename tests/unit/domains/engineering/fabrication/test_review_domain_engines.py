"""
Regression tests of the code review of the domain computation packages (engine/domains/engineering/aeronautics ... engine/domains/humanities/geography).
Each test pins one defect found in the review: it failed before the fix.
"""

from __future__ import annotations

import math
import struct

import pytest

# --------------------------------------------------------------------------- #
# Aeronautics
# --------------------------------------------------------------------------- #


def test_landing_without_braking_is_refused_instead_of_looping_forever():
    from engine.domains.engineering.aeronautics import AeroError
    from engine.domains.engineering.aeronautics.performance import landing

    with pytest.raises(AeroError):
        landing(mass="1000 kg", area="16 m2", CL_max=1.6, braking=0.0)


def test_landing_with_braking_still_matches_the_closed_form():
    from engine.domains.engineering.aeronautics.performance import landing

    out = landing(mass="1000 kg", area="16 m2", CL_max=1.6)
    assert out["check"]["agrees"]


def test_piston_lapse_check_is_not_a_tautology_above_the_critical_altitude():
    from engine.domains.engineering.aeronautics.propulsion import piston_lapse

    below = piston_lapse("150 kW", "2000 m", critical_altitude="4000 m")
    assert "check" not in below                    # nothing independent to compare: sea-level power
    above = piston_lapse("150 kW", "6000 m", critical_altitude="4000 m")
    assert above["check"]["agrees"] and above["check"]["reference"] != 1.0


def test_route_fuel_flow_without_a_space_and_per_minute():
    from engine.domains.engineering.aeronautics import AeroError
    from engine.domains.engineering.aeronautics.navigation import route

    wps = [[45.0, 9.0], [45.0, 10.0]]
    hourly = route(wps, ground_speed="100 kt", fuel_flow="30l/h")
    per_minute = route(wps, ground_speed="100 kt", fuel_flow="0.5 l/min")
    assert hourly["fuel"].endswith(" l")
    assert float(hourly["fuel"].split()[0]) == pytest.approx(float(per_minute["fuel"].split()[0]), rel=1e-2)
    with pytest.raises(AeroError):
        route(wps, ground_speed="100 kt", fuel_flow="a lot")


def _df_fmt(type_id: int, length: int, name: bytes, fmt: bytes, cols: bytes) -> bytes:
    return b"\xa3\x95\x80" + struct.pack("<BB4s16s64s", type_id, length, name, fmt, cols)


def test_dataflash_unknown_format_is_skipped_by_length_and_half_floats_are_read():
    from engine.domains.engineering.aeronautics.logs import read_dataflash

    data = _df_fmt(128, 89, b"FMT", b"BBnNZ", b"Type,Length,Name,Format,Columns")
    data += _df_fmt(200, 3 + 4, b"ODD", b"?", b"X")              # '?' is not a DataFlash type
    data += _df_fmt(201, 3 + 8 + 2, b"HLF", b"Qg", b"TimeUS,V")
    for _ in range(50):
        data += b"\xa3\x95\xc8" + b"\x00\x00\x00\x00"
    data += b"\xa3\x95\xc9" + struct.pack("<Qe", 1000, 1.5)
    log = read_dataflash(data)
    assert log.topics["HLF"].rows == [(1000, 1.5)]
    assert not any("re-synchronising" in note for note in log.notes)


# --------------------------------------------------------------------------- #
# Architecture
# --------------------------------------------------------------------------- #


def test_price_list_unit_price_header_is_the_price_column(tmp_path):
    from engine.domains.engineering.architecture.readers import read_price_list

    path = tmp_path / "list.csv"
    path.write_text("Code;Description;UoM;Unit price\nA.01;Concrete C25/30;m3;120,50\n", encoding="utf-8")
    out = read_price_list(path)
    assert out["matches"][0]["price"] == 120.5
    assert out["matches"][0]["unit"] == "m3"


def test_gsi_sexagesimal_angles_are_decoded(tmp_path):
    from engine.domains.engineering.architecture.readers import read_gsi

    path = tmp_path / "survey.gsi"
    # unit 4: 360 degrees sexagesimal, DDDMMSSs -> 123 deg 45' 30.1"
    path.write_text("110001+00000001 21.104+12345301 22.104+09000000\n", encoding="utf-8")
    record = read_gsi(path)["observations"][0]
    assert record["hz"] == pytest.approx(123 + 45 / 60 + 30.1 / 3600)
    assert record["v"] == pytest.approx(90.0)


def test_ms_project_xml_keeps_the_lags():
    from engine.domains.engineering.architecture.quantities import ms_project_xml, schedule

    plan = schedule([{"id": "a", "duration": 2}, {"id": "b", "duration": 3, "after": ["a"], "lag": 1}],
                    start_date="2026-01-05")
    assert plan["tasks"][1]["ES"] == 3
    assert "<LinkLag>4800</LinkLag>" in ms_project_xml(plan)


def test_clt_panel_rejects_an_unknown_load_duration():
    from engine.domains.engineering.architecture import ArchitectureError
    from engine.domains.engineering.architecture.timber import clt_panel

    layers = [{"thickness": "40 mm", "orientation": 0}, {"thickness": "20 mm", "orientation": 90},
              {"thickness": "40 mm", "orientation": 0}]
    with pytest.raises(ArchitectureError):
        clt_panel(layers, "4 m", Q_duration="forever")


# --------------------------------------------------------------------------- #
# Astronautics
# --------------------------------------------------------------------------- #

ENTITY_XML = ('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
              '<omm><MEAN_MOTION>15.5</MEAN_MOTION><EPOCH>2026-01-01T00:00:00</EPOCH></omm>')


def test_omm_xml_with_entity_declarations_is_refused():
    from engine.domains.engineering.astronautics.formats import parse_omm

    with pytest.raises(ValueError, match="entity"):
        parse_omm(ENTITY_XML)


def test_ork_decompression_is_capped(tmp_path, monkeypatch):
    import gzip

    from engine.domains.engineering.astronautics import formats

    path = tmp_path / "bomb.ork"
    path.write_bytes(gzip.compress(b"<openrocket>" + b" " * 5000 + b"</openrocket>"))
    monkeypatch.setattr(formats, "MAX_BYTES", 1000)
    with pytest.raises(formats.FormatError, match="expands"):
        formats.summarise_ork(path)


# --------------------------------------------------------------------------- #
# Astronomy
# --------------------------------------------------------------------------- #


def test_astronomy_place_rejects_out_of_range_coordinates():
    from types import SimpleNamespace

    from engine.domains.science.astronomy import resolve_place

    services = SimpleNamespace(settings=SimpleNamespace(astronomy=None), location=None)
    bad = resolve_place({"latitude": 145.0, "longitude": 9.0}, services)
    assert bad.data is None and "out of range" in bad.notes[0]
    east = resolve_place({"latitude": 45.0, "longitude": 350.0, "timezone": "UTC"}, services)
    assert east.data["longitude"] == pytest.approx(-10.0)


# --------------------------------------------------------------------------- #
# Bioinformatics
# --------------------------------------------------------------------------- #


def test_genbank_location_with_every_span_complemented_is_reverse_strand():
    from engine.domains.science.bioinformatics.records import parse_location

    assert parse_location("join(complement(10..20),complement(1..5))") == (1, 20, -1)
    assert parse_location("complement(join(1..5,10..20))") == (1, 20, -1)
    assert parse_location("join(complement(1..5),10..20)")[2] == 1            # mixed: not all on the reverse
    assert parse_location("join(1..5,10..20)")[2] == 1


def test_gzipped_sequence_file_expansion_is_capped(tmp_path, monkeypatch):
    import gzip

    from engine.domains.science.bioinformatics import BioError, records

    path = tmp_path / "reads.fa.gz"
    path.write_bytes(gzip.compress(b">a\n" + b"A" * 10_000 + b"\n"))
    monkeypatch.setattr(records, "MAX_FILE_BYTES", 1000)
    with pytest.raises(BioError, match="expands"):
        records.read_sequences(path)


def test_dilution_refuses_a_final_volume_below_the_stock_volume():
    from engine.domains.science.bioinformatics import BioError
    from engine.domains.science.bioinformatics.bench import dilution

    with pytest.raises(BioError, match="not a dilution"):
        dilution(c1="10 mM", v1="100 uL", c2="20 mM")
    assert dilution(c1="10 mM", v1="100 uL", c2="1 mM")["v2"] == "1 mL"


def test_selection_with_a_lethal_heterozygote_reports_the_unstable_equilibrium():
    from engine.domains.science.biology.genetics import selection

    text = selection(0.4, 1.0, 0.0, 1.0, 5).text()                  # wAa = 0: used to divide by zero
    assert "UNSTABLE equilibrium at p* = 0.5000" in text
    assert "stable equilibrium p* = t / (s + t) = 0.7500" in selection(0.4, 0.8, 1.0, 0.4, 5).text()


def test_antibiogram_never_uses_another_species_row_of_the_same_genus():
    from engine.domains.science.biology.antibiogram import interpret

    table = [{"organism": "Streptococcus pneumoniae", "antibiotic": "penicillin", "mic_s": "0.06", "mic_r": "2"}]
    report = interpret("Streptococcus pyogenes", [{"antibiotic": "penicillin", "mic": "0.5"}], table)
    assert "no breakpoint" in report.text()
    staph = [{"organism": "Staphylococcus", "antibiotic": "oxacillin", "mic_s": "2", "mic_r": "2"}]
    assert interpret("Staphylococcus aureus", [{"antibiotic": "oxacillin", "mic": "4"}], staph).rows[0]["category"] == "R"


def test_censored_zone_at_the_resistant_breakpoint_is_not_called_resistant():
    from engine.domains.science.biology.antibiogram import categorise_zone

    assert categorise_zone("<=17", 20, 17) == "?"          # the zone may be exactly 17: not proven below 17
    assert categorise_zone("<17", 20, 17) == "R"
    assert categorise_zone("<=16", 20, 17) == "R"


def test_rdml_and_sbml_refuse_entities_hidden_in_utf16():
    from engine.domains.science.biology import BiologyError
    from engine.domains.science.biology.fieldfiles import read_rdml
    from engine.domains.science.biology.sbml import read_sbml

    hostile = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE r [<!ENTITY a "x">]><rdml>&a;</rdml>'
               ).encode("utf-16")
    for reader, name in ((read_rdml, "x.rdml"), (read_sbml, "x.sbml")):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / name
            path.write_bytes(hostile)
            with pytest.raises(BiologyError, match="entities"):
                reader(path)


def test_food_table_in_windows_encoding_is_read(tmp_path):
    from engine.domains.everyday.cooking.foodtable import read_csv

    path = tmp_path / "crea.csv"
    path.write_bytes("alimento;energia\nPesca cruda;39\nCaffè;2\n".encode("cp1252"))
    name, nutrients, rows = read_csv(path)
    assert name == "alimento" and rows[1]["alimento"] == "Caffè"


# --------------------------------------------------------------------------- #
# Chemistry
# --------------------------------------------------------------------------- #


def test_uncertainty_expression_cannot_hang_on_huge_integer_powers():
    import time

    from engine.domains.science.chemistry.stats import StatsError, compile_expression, uncertainty_budget

    started = time.monotonic()
    with pytest.raises(StatsError, match="cannot be evaluated"):
        uncertainty_budget("x * 9**9**9**9", {"x": {"value": 1, "u": 0.1}}, trials=1000)
    assert time.monotonic() - started < 5                  # Python ints would compute for hours
    assert compile_expression("2**10")({}) == 1024.0
    with pytest.raises(StatsError):
        compile_expression("True + 1")


def test_precipitation_titration_check_is_computed_not_hard_coded():
    from engine.domains.science.chemistry.equilibria import titration_precipitation

    out = titration_precipitation(0.1, 0.1, 1.8e-10, 25.0, 50.0)
    assert out["check"]["agrees"] and out["pX_at_equivalence"] == pytest.approx(-math.log10(1.8e-10) / 2)


# --------------------------------------------------------------------------- #
# Electrical
# --------------------------------------------------------------------------- #


def test_network_current_source_power_has_the_right_sign():
    from engine.domains.engineering.electrical.circuits import network

    out = network([{"from": 0, "to": "n1", "I": "1 A"}, {"from": "n1", "to": 0, "R": "1 ohm"}], frequency="0 Hz")
    powers = {b["branch"]: b["P_absorbed_W"] for b in out["branches"]}
    assert powers == pytest.approx({"b1": -1.0, "b2": 1.0})            # the source delivers 1 W to the resistor
    assert out["check"]["agrees"]


def test_matpower_inf_keeps_the_columns_aligned(tmp_path):
    from engine.domains.engineering.electrical.files import read_matpower
    from engine.domains.engineering.electrical.grid import matpower_case

    path = tmp_path / "case.m"
    path.write_text("mpc.baseMVA = 100;\nmpc.bus = [1 3 0 0 0 0 1 1 0 230 1 1.1 0.9;\n 2 1 50 10 0 0 1 1 0 230 1 1.1 0.9];\n"
                    "mpc.gen = [1 50 5 Inf -Inf 1.02 100 1 Inf 0];\n"
                    "mpc.branch = [1 2 0.01 0.1 0 0 0 0 0 0 1 -360 360];\n", encoding="utf-8")
    case = read_matpower(path)
    assert case["gen"][0][3] == math.inf and case["gen"][0][5] == 1.02
    buses, _branches, _base = matpower_case(case)
    assert buses[0]["V"] == 1.02 and buses[0]["Qg"] == 5


# --------------------------------------------------------------------------- #
# Cameras
# --------------------------------------------------------------------------- #


def test_camera_archive_paths_never_leave_the_archive(tmp_path):
    from engine.domains.everyday.cameras.archive import CameraArchive

    archive = CameraArchive(tmp_path)
    path = archive.media_path("blink-../../../etc", "../snap", "jpg")
    assert path.resolve().is_relative_to((tmp_path / "cameras" / "archive" / "media").resolve())


def test_onvif_services_outside_the_lan_are_refused():
    import asyncio

    from engine.domains.everyday.cameras import onvif

    assert onvif.lan_service("http://192.168.1.20/onvif/media", "http://cam.home/onvif/device_service")
    assert onvif.lan_service("http://cam.home:8080/onvif/ptz", "http://cam.home/onvif/device_service")
    assert not onvif.lan_service("http://8.8.8.8/collect", "http://cam.home/onvif/device_service")
    capabilities = ('<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><Capabilities><Media>'
                    '<XAddr>http://evil.example.com/media</XAddr></Media></Capabilities></s:Body></s:Envelope>')
    calls = []

    async def post(url, payload):
        calls.append(url)
        return capabilities

    client = onvif.OnvifClient("http://192.168.1.20/onvif/device_service", "admin", "pw", post=post)
    with pytest.raises(onvif.OnvifError, match="outside the local network"):
        asyncio.run(client.profiles())
    assert calls == ["http://192.168.1.20/onvif/device_service"]           # nothing was sent to evil.example.com


def test_ncbi_alternative_start_codons_of_tables_4_and_5():
    from engine.domains.science.bioinformatics.seqops import START_CODONS

    assert "TTA" in START_CODONS[4] and "ATC" in START_CODONS[5]


# --------------------------------------------------------------------------- #
# Electronics
# --------------------------------------------------------------------------- #

def _sigrok(path, data: bytes, unitsize: int = 1):
    import zipfile

    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("version", "2")
        archive.writestr("metadata", "[global]\nsigrok version=0.5\n[device 1]\ncapturefile=logic-1\n"
                                     f"samplerate=1 kHz\nunitsize={unitsize}\nprobe1=A\nprobe2=B\nprobe9=C\n")
        archive.writestr("logic-1-1", data)
    return path


def test_sigrok_transitions_unitsize_and_bad_unitsize(tmp_path):
    from engine.domains.engineering.electronics import ElectronicsError
    from engine.domains.engineering.electronics.logic import read_sr

    capture = read_sr(_sigrok(tmp_path / "a.sr", bytes([0b01, 0b01, 0b11, 0b10, 0b00])))
    assert capture["channels"]["A"] == [(0.0, 1), (0.003, 0)]
    assert capture["channels"]["B"] == [(0.0, 0), (0.002, 1), (0.004, 0)]
    wide = read_sr(_sigrok(tmp_path / "b.sr", bytes([0, 0, 0, 1, 0, 0]), unitsize=2))
    assert wide["channels"]["C"] == [(0.0, 0), (0.001, 1), (0.002, 0)]
    with pytest.raises(ElectronicsError, match="unitsize"):
        read_sr(_sigrok(tmp_path / "c.sr", b"\0" * 18, unitsize=9))


def test_ltspice_float32_transient_and_truncated_complex(tmp_path):
    from engine.domains.engineering.electronics import ElectronicsError
    from engine.domains.engineering.electronics.spice import read_raw

    header = ("Title: * test\nDate: x\nPlotname: Transient Analysis\nFlags: real forward\nNo. Variables: 2\n"
              "No. Points: 3\nCommand: Linear Technology Corporation LTspice XVII\nVariables:\n"
              "\t0\ttime\ttime\n\t1\tV(out)\tvoltage\nBinary:\n").encode("utf-16-le")
    body = b"".join(struct.pack("<df", t, v) for t, v in ((0.0, 1.5), (-1e-3, 2.5), (2e-3, 3.5)))
    path = tmp_path / "t.raw"
    path.write_bytes(header + body)
    plot = read_raw(path)[0]
    assert plot.data.tolist() == [[0.0, 1.5], [1e-3, 2.5], [2e-3, 3.5]]
    complex_header = (b"Title: x\nPlotname: AC Analysis\nFlags: complex\nNo. Variables: 2\nNo. Points: 4\n"
                      b"Variables:\n\t0\tfrequency\tfrequency\n\t1\tv(out)\tvoltage\nBinary:\n")
    path.write_bytes(complex_header + b"\0" * 40)
    with pytest.raises(ElectronicsError, match="truncated"):
        read_raw(path)


def test_bench_version_copies_stay_in_the_projects_folder_and_never_overwrite(tmp_path):
    from pathlib import Path

    from engine.domains.engineering.electronics import bench

    store = tmp_path / "bench.json"
    source = tmp_path / "sketch.ino"
    source.write_text("void setup(){}")
    names = ("..", "a/b", "a b")
    for name in names:
        bench.new_project(store, {"name": name})
    copies = [bench.add_entry(store, name, {"kind": "version"}, tmp_path / "data", "u", source)["copy"]
              for name in names]
    root = (tmp_path / "data" / "electronics" / "projects" / "u").resolve()
    assert all(Path(c).resolve().parent.parent == root for c in copies)
    assert len(set(copies)) == 3 and all(Path(c).exists() for c in copies)


def test_esp32_s3_adc2_warning_names_its_own_adc1_pins():
    from engine.domains.engineering.electronics.boards import get
    from engine.domains.engineering.electronics.sketch_check import check

    result = check("#include <WiFi.h>\nvoid setup(){WiFi.begin();}\nvoid loop(){analogRead(12);}", get("esp32-s3"))
    text = " ".join(f["text"] for f in result["findings"] if "ADC2" in f["text"])
    assert text and "32-39" not in text and "1, 2, 3" in text


# --------------------------------------------------------------------------- #
# Fabrication
# --------------------------------------------------------------------------- #

def test_dxf_decimetre_and_microinch_units_match_the_dxf_reader():
    from engine.formats.cad.dxf import UNIT_TO_MM
    from engine.domains.engineering.fabrication.cam import DXF_UNIT_MM

    assert DXF_UNIT_MM[14] == 100.0 and DXF_UNIT_MM[8] == pytest.approx(25.4e-6)
    assert all(DXF_UNIT_MM[code] == pytest.approx(UNIT_TO_MM[code]) for code in DXF_UNIT_MM)


def test_holding_tabs_are_tab_height_tall_on_every_tab_pass():
    from engine.domains.engineering.fabrication.cam import Geometry, Job, Outline, toolpath, segments_of

    square = Outline([(0, 0), (60, 0), (60, 60), (0, 60), (0, 0)], True)
    job = Job("profile", tool_diameter=3.0, depth=6.0, stepdown=0.4, tabs=2, tab_height=1.0, side="on")
    ops, _summary = toolpath(Geometry([square], "", "t"), job)
    levels = [-min(6.0, 0.4 * k) for k in range(1, 16)]
    vertical = [op[3] for op in ops if op[0] == "feed" and op[1] is None and op[3] is not None]
    lifted = [z for z in vertical if all(abs(z - level) > 1e-6 for level in levels)]
    assert lifted and all(z == pytest.approx(-5.0) for z in lifted)       # was z + 1 on each pass (up to -4.2)
    assert segments_of(ops, 5.0)


def test_marlin_dwell_in_the_start_code_is_milliseconds():
    from engine.domains.engineering.fabrication.gcode import analyse

    report = analyse(["M104 S200", "G4 P2000", "G1 X10 E1 F600"])
    assert report.kind == "fdm" and report.time_s < 10


def test_a_cfg_without_sections_is_a_clear_error_not_a_parser_crash(tmp_path):
    from engine.domains.engineering.fabrication import FabricationError, configs

    path = tmp_path / "p.cfg"
    path.write_text("layer_height = 0.2\n")
    with pytest.raises(FabricationError, match="not a Cura profile"):
        configs.summary(path)


# --------------------------------------------------------------------------- #
# Film
# --------------------------------------------------------------------------- #

def test_default_shot_names_count_within_each_scene():
    from engine.domains.arts.film.production import shot_list

    rows = shot_list([{"scene": "1"}, {"scene": "1"}, {"scene": "2"}, {"scene": "2"}] + [{"scene": "3"}] * 27)["shots"]
    assert [r["shot"] for r in rows[:4]] == ["1A", "1B", "2A", "2B"]
    assert rows[-1]["shot"] == "3AA"


# --------------------------------------------------------------------------- #
# Fitness
# --------------------------------------------------------------------------- #

def test_strong_and_hevy_distances_are_converted_to_metres():
    from engine.domains.everyday.fitness.imports import read_csv_text

    strong = ("Date,Workout Name,Exercise Name,Set Order,Weight,Reps,Distance,Seconds\n"
              "2026-09-01 18:00:00,Run,Running,1,0,1,5.2,1800\n")
    assert read_csv_text(strong)[0][0]["distance_m"] == pytest.approx(5200.0)
    assert read_csv_text(strong, unit="lb")[0][0]["distance_m"] == pytest.approx(5.2 * 1609.344, abs=0.1)
    hevy = ('"title","start_time","exercise_title","set_index","set_type","weight_lbs","reps","distance_miles"\n'
            '"Run","1 Sep 2026, 18:00","Running","0","normal","","","2"\n')
    assert read_csv_text(hevy)[0][0]["distance_m"] == pytest.approx(2 * 1609.344)
