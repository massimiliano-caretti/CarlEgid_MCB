"""
The engine of the "health" agent (engine/formats/health): every number computed by code, checked against independent values.

  - units: mg/dL <-> mmol/L per analyte (molar masses), mEq, counts, IU, HbA1c NGSP / IFCC, refused bridges;
  - labs: a report's text (pdftotext -layout style) to rows with the flag computed from the report's own range, the
    report's flag kept, the date found; CSV, FHIR (Bundle, components, LOINC), HL7 v2 OBX;
  - devices: blood-pressure / glucose / scale CSV exports, Apple Health export.xml and .zip, FHIR vital signs;
  - the encrypted record (nothing readable on disk, idempotent writes, wrong key refused, nothing removed);
  - trends (unit harmonisation, slope per year, chart), medicines (leaflet sections, lookup, interactions),
    vaccination / screening calendar (versioned table, country refused), red flags, visit page.
"""

from __future__ import annotations

import json
import zipfile
from datetime import date, timedelta

import pytest

from engine.formats.health import devices, labs, medicines, schedules, trends, triage, units, visit
from engine.formats.health.records import HealthRecord, RecordError

REPORT = """LABORATORIO ANALISI ROSSI           Tel 0583 123456
Data prelievo: 03/02/2025          Pag. 1 di 2
ESAME                     RISULTATO   UNITA'      VALORI DI RIFERIMENTO
Glucosio                     105 H    mg/dL       70 - 100
Colesterolo totale           245      mg/dl       < 200
Colesterolo HDL               55      mg/dL       > 40
Trigliceridi                 1,2      mmol/L      0,4 - 1,7
Emoglobina                  13,5      g/dL        13,0 - 17,0
Leucociti                    6,8      10^3/µL     4,0 - 10,0
25-OH Vitamina D              18      ng/mL       30 - 100       L
Emoglobina glicata            48      mmol/mol    20 - 42
TSH                         2,10      µUI/mL      0,27 - 4,20
Creatinina                  0.9       mg/dL       0.7-1.2
PCR                         < 0.5     mg/dL       < 0.5
Note: campione emolizzato
"""


# --------------------------------------------------------------------------- #
# Units
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("value, source, target, analyte, expected", [
    (100, "mg/dL", "mmol/L", "glucose", 1000 / 180.156),          # 5.551
    (5.551, "mmol/L", "mg/dL", "glicemia", 100.0),
    (200, "mg/dl", "mmol/L", "colesterolo totale", 2000 / 386.65),  # 5.173
    (1.0, "mg/dL", "µmol/L", "creatinine", 10000 / 113.12),         # 88.40
    (150, "mg/dL", "mmol/L", "triglycerides", 1500 / 885.7),        # 1.694
    (30, "ng/mL", "nmol/L", "vitamin_d", 30 / 400.64 * 1000),       # 74.88
    (140, "mEq/L", "mmol/L", "sodium", 140.0),
    (10, "mg/dL", "mEq/L", "calcium", 100 / 40.078 * 2),            # 4.99
    (6.8, "10^3/µL", "10^9/L", "", 6.8),
    (6.8, "x10*3/uL", "/mm3", "", 6800.0),
    (2.1, "µUI/mL", "mIU/L", "", 2.1),
    (35, "U/L", "UI/L", "", 35.0),
    (1.2, "g/dL", "g/L", "", 12.0),
    (5, "mg%", "mg/dL", "", 5.0),
])
def test_conversions_against_independent_values(value, source, target, analyte, expected):
    assert units.convert(value, source, target, analyte).value == pytest.approx(expected, rel=1e-4)


def test_hba1c_master_equation_both_ways():
    assert units.convert(6.5, "%", "mmol/mol").value == pytest.approx((6.5 - 2.15) * 10.929)     # 47.5
    assert units.convert(48, "mmol/mol", "%").value == pytest.approx(48 / 10.929 + 2.15)
    assert "10.929" in units.convert(7, "%", "mmol/mol").rule


def test_conversions_that_need_data_are_refused_not_guessed():
    with pytest.raises(units.UnitError, match="molar mass"):
        units.convert(100, "mg/dL", "mmol/L")                                      # which analyte?
    with pytest.raises(units.UnitError, match="molar mass"):
        units.convert(1, "mg/dL", "mmol/L", "alt")                                  # no molar mass for ALT
    with pytest.raises(units.UnitError, match="cannot be converted"):
        units.convert(30, "U/L", "mg/dL", "alt")
    with pytest.raises(units.UnitError, match="not understood"):
        units.parse_unit("furlongs")
    assert units.convert(100, "mg/dL", "mmol/L", molar_mass=180.156).value == pytest.approx(5.5507, rel=1e-4)


# --------------------------------------------------------------------------- #
# Lab reports
# --------------------------------------------------------------------------- #

def test_report_text_to_rows_with_computed_flags():
    report = labs.parse_text(REPORT, "referto.pdf")
    rows = {r.analyte or r.name: r for r in report.results}
    assert report.date == "2025-02-03" and report.unread_lines == 0
    assert len(report.results) == 11 and "Tel" not in json.dumps([r.name for r in report.results])
    glucose = rows["glucose"]
    assert (glucose.value, glucose.unit, glucose.low, glucose.high, glucose.flag, glucose.report_flag) == \
        (105, "mg/dL", 70, 100, "H", "H")
    assert rows["cholesterol_total"].flag == "H" and rows["cholesterol_total"].high == 200
    assert rows["cholesterol_hdl"].flag == "" and rows["cholesterol_hdl"].low == 40
    assert rows["triglycerides"].value == 1.2 and rows["triglycerides"].flag == ""
    assert rows["vitamin_d"].flag == "L" and rows["vitamin_d"].report_flag == "L"
    assert rows["hba1c"].flag == "H" and rows["wbc"].unit == "10^3/µL"
    assert rows["crp"].comparator == "<" and rows["crp"].flag == ""
    assert "Glucosio (Glucose)" in labs.table(report.results)


def test_no_range_on_the_report_means_no_flag_never_an_invented_range():
    report = labs.parse_text("Data: 2024-05-10\nFerritina   250   ng/mL\n", "x.txt")
    row = report.results[0]
    assert row.analyte == "ferritin" and row.low is None and row.high is None and row.flag == "?"
    assert "(none on the report)" in labs.table(report.results)


def test_ranges_and_dates():
    assert labs.parse_range("70 - 110")[:2] == (70, 110)
    assert labs.parse_range("fino a 5")[:2] == (None, 5)
    assert labs.parse_range("> 40")[:2] == (40, None)
    assert labs.parse_range("13,0 - 17,0")[:2] == (13.0, 17.0)
    assert labs.iso_date("03/02/2025") == "2025-02-03" and labs.iso_date("31/02/2025") == ""
    assert labs.compute_flag(5, None, 4) == "H" and labs.compute_flag(3, 4, None) == "L"


def test_csv_table():
    text = "Esame;Valore;Unità;Valori di riferimento;Data\nGlicemia;92;mg/dL;70-100;12/01/2024\nLDL;160;mg/dL;< 115;" \
           "12/01/2024\nnote;;;;\n"
    report = labs.parse_csv(text, "t.csv")
    assert [(r.analyte, r.flag, r.date) for r in report.results] == [("glucose", "", "2024-01-12"),
                                                                     ("cholesterol_ldl", "H", "2024-01-12")]
    with pytest.raises(ValueError, match="analyte column"):
        labs.parse_csv("a;b\n1;2\n")


BUNDLE = {
    "resourceType": "Bundle", "type": "collection", "entry": [
        {"resource": {"resourceType": "Patient", "name": [{"family": "Rossi"}]}},
        {"resource": {"resourceType": "Observation", "code": {"coding": [{"system": "http://loinc.org",
                                                                           "code": "2345-7", "display": "Glucose"}]},
                      "valueQuantity": {"value": 6.1, "unit": "mmol/L"}, "effectiveDateTime": "2023-03-01T08:00:00Z",
                      "referenceRange": [{"low": {"value": 3.9}, "high": {"value": 5.5}}]}},
        {"resource": {"resourceType": "Observation", "code": {"coding": [{"code": "85354-9"}], "text": "BP"},
                      "effectiveDateTime": "2023-03-01T08:05:00Z", "component": [
                          {"code": {"coding": [{"code": "8480-6"}]}, "valueQuantity": {"value": 142, "unit": "mmHg"}},
                          {"code": {"coding": [{"code": "8462-4"}]}, "valueQuantity": {"value": 91, "unit": "mmHg"}}]}},
    ]}


def test_fhir_observations_labs_and_vitals_split(tmp_path):
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(BUNDLE), encoding="utf-8")
    report = labs.read_report(path)
    glucose = [r for r in report.results if r.analyte == "glucose"][0]
    assert (glucose.value, glucose.flag, glucose.date) == (6.1, "H", "2023-03-01")
    only_labs = labs.from_fhir(BUNDLE["entry"] and [BUNDLE], skip_codes=frozenset(devices.vital_codes()))
    assert [r.analyte for r in only_labs.results] == ["glucose"]
    vitals = devices.from_fhir([BUNDLE])
    assert {(m["kind"], m["value"]) for m in vitals} == {("systolic", 142), ("diastolic", 91)}


def test_hl7_obx_results(tmp_path):
    message = ("MSH|^~\\&|LAB|H|CarlEgid|H|202401150830||ORU^R01|1|P|2.5\r"
               "PID|1||123^^^H||Rossi^Mario\r"
               "OBX|1|NM|2160-0^Creatinine^LN||1.4|mg/dL|0.7-1.2|H|||F|||20240115\r"
               "OBX|2|ST|xx^Comment||see notes\r")
    path = tmp_path / "r.hl7"
    path.write_text(message, encoding="utf-8")
    report = labs.read_report(path)
    assert [(r.analyte, r.value, r.unit, r.flag, r.report_flag, r.date) for r in report.results] == \
        [("creatinine", 1.4, "mg/dL", "H", "H", "2024-01-15")]


# --------------------------------------------------------------------------- #
# Devices
# --------------------------------------------------------------------------- #

def test_blood_pressure_csv_omron_style():
    text = ("Date,Time,Systolic (mmHg),Diastolic (mmHg),Pulse (bpm)\n03/02/2025,07:30,128,82,64\n"
            "13/02/2025,21:10,141,90,70\nbad date,07:00,120,80,60\n")
    measures, summary = devices.read_csv_text(text, "omron.csv")
    assert summary["skipped_rows"] == 1 and summary["kinds"] == ["diastolic", "pulse", "systolic"]
    assert {"kind": "systolic", "value": 141, "time": "2025-02-13T21:10", "source": "omron.csv"} in measures


def test_glucose_csv_libre_mmol_converted():
    text = ("Glucose Data,Generated on,01-03-2025\nDevice,Serial Number,Device Timestamp,Record Type,"
            "Historic Glucose mmol/L\nFreeStyle,X,01-03-2025 07:15,0,5.5\nFreeStyle,X,01-03-2025 07:30,0,6\n")
    measures, summary = devices.read_csv_text(text, "libre.csv")
    assert summary["glucose_unit_in_file"] == "mmol/L"
    assert measures[0] == {"kind": "glucose", "value": round(5.5 * 18.0156, 1), "time": "2025-03-01T07:15",
                           "source": "libre.csv"}


def test_scale_in_pounds_and_header_required():
    measures, _ = devices.read_csv_text("Date;Weight (lb)\n2025-01-02;176\n", "scale.csv")
    assert measures[0]["value"] == pytest.approx(176 * 0.45359237, abs=0.01)
    with pytest.raises(devices.DeviceError):
        devices.read_csv_text("a,b\n1,2\n")


APPLE = """<?xml version="1.0" encoding="UTF-8"?>
<HealthData locale="it_IT">
 <Record type="HKQuantityTypeIdentifierBloodPressureSystolic" unit="mmHg" startDate="2024-06-01 08:00:00 +0200" value="130"/>
 <Record type="HKQuantityTypeIdentifierBloodPressureSystolic" unit="mmHg" startDate="2024-06-01 20:00:00 +0200" value="140"/>
 <Record type="HKQuantityTypeIdentifierBloodGlucose" unit="mmol&lt;180.1558800000541&gt;/L" startDate="2024-06-01 08:00:00 +0200" value="5"/>
 <Record type="HKQuantityTypeIdentifierOxygenSaturation" unit="%" startDate="2024-06-02 08:00:00 +0200" value="0.97"/>
 <Record type="HKQuantityTypeIdentifierStepCount" unit="count" startDate="2024-06-02 08:00:00 +0200" value="900"/>
</HealthData>
"""


def test_apple_health_xml_and_zip(tmp_path):
    xml = tmp_path / "export.xml"
    xml.write_text(APPLE, encoding="utf-8")
    measures, summary = devices.read_apple_health(xml)
    by_kind = {m["kind"]: m["value"] for m in measures}
    assert by_kind == {"systolic": 135.0, "glucose": pytest.approx(5 * 18.0156, abs=0.01), "spo2": 97.0}
    archive = tmp_path / "esportazione.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("apple_health_export/export.xml", APPLE)
    assert devices.read_apple_health(archive)[1]["measurements"] == 3
    assert list(tmp_path.iterdir()) and not any(p.name.startswith("carlegid_health") for p in tmp_path.iterdir())


# --------------------------------------------------------------------------- #
# The encrypted record
# --------------------------------------------------------------------------- #

def test_record_encrypted_idempotent_and_keyed(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_HEALTH_KEY", raising=False)
    key = tmp_path / "keys" / "health.key"
    record = HealthRecord(tmp_path / "data", None, str(key))
    rows = [r.as_dict() | {"value": r.value} for r in labs.parse_text(REPORT, "referto.pdf").results]
    assert record.add_labs(rows) == (11, 0)
    assert record.add_labs(rows) == (0, 11)
    assert record.add_measures([{"kind": "weight", "value": 80, "time": "2025-01-01"}] * 2) == (1, 1)
    raw = (tmp_path / "data" / "health" / "owner" / "record.enc").read_bytes()
    assert raw.startswith(b"GRHLT1") and b"Glucosio" not in raw and b"mg/dL" not in raw
    assert oct(key.stat().st_mode & 0o777) == "0o600"
    item = record.add_medicine({"name": "Norvasc", "active_ingredient": "amlodipina", "dose": "5 mg"})
    stopped = record.stop_medicine("norvasc", "2025-06-01")
    assert stopped["id"] == item["id"] and record.active_medicines() == []
    assert len(record.load()["medicines"]) == 1                                  # stopped, never removed
    with pytest.raises(RecordError):
        record.stop_medicine("aspirina", "2025-06-01")
    key.write_text("QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE=", encoding="ascii")   # another 32-byte key
    with pytest.raises(RecordError, match="cannot be decrypted"):
        HealthRecord(tmp_path / "data", None, str(key)).load()


# --------------------------------------------------------------------------- #
# Trends, medicines, calendar, red flags, visit
# --------------------------------------------------------------------------- #

def _record_with_glucose():
    return {"labs": [
        {"analyte": "glucose", "name": "Glicemia", "value": 90, "unit": "mg/dL", "date": "2021-01-10", "flag": "",
         "low": 70, "high": 100},
        {"analyte": "glucose", "name": "Glucose", "value": 5.5, "unit": "mmol/L", "date": "2022-01-10", "flag": ""},
        {"analyte": "glucose", "name": "Glicemia", "value": 110, "unit": "mg/dL", "date": "2023-01-10", "flag": "H",
         "low": 70, "high": 100},
        {"analyte": "glucose", "name": "Glicemia", "value": 3, "unit": "U/L", "date": "2023-02-10", "flag": ""}],
        "measures": [], "medicines": []}


def test_trend_one_unit_slope_and_chart(tmp_path):
    assert trends.lab_series(_record_with_glucose(), "glicemia").unit == "U/L"      # the latest result's unit
    series = trends.lab_series(_record_with_glucose(), "glucose", "mg/dL")
    assert [round(v, 1) for _, v, _ in series.points] == [90.0, 99.1, 110.0]
    assert len(series.excluded) == 1 and "U/L" in series.excluded[0]
    stats = trends.statistics(series)
    days = [0, 365, 730]
    values = [90.0, 5.5 * 18.0156, 110.0]
    mx, my = sum(days) / 3, sum(values) / 3
    slope = sum((x - mx) * (y - my) for x, y in zip(days, values)) / sum((x - mx) ** 2 for x in days) * 365.25
    assert stats["slope_per_year"] == pytest.approx(slope, rel=1e-2) and stats["out_of_range"] == 1
    assert stats["latest_reference_range"] == {"low": 70, "high": 100} and stats["count"] == 3
    target = trends.chart([series], tmp_path / "t.png", "Glucose")
    assert target.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_leaflet_sections_italian():
    text = ("Contenuto di questo foglio:\n1. Che cos'è Tachipirina e a cosa serve\n2. Cosa deve sapere prima di "
            "prendere Tachipirina\n3. Come prendere Tachipirina\n4. Possibili effetti indesiderati\n5. Come "
            "conservare Tachipirina\n6. Contenuto della confezione e altre informazioni\n\n"
            "1. Che cos'è Tachipirina e a cosa serve\nContiene paracetamolo.\n"
            "2. Cosa deve sapere prima di prendere Tachipirina\nNon prenda se allergico.\n"
            "3. Come prendere Tachipirina\nUna compressa.\n4. Possibili effetti indesiderati\nReazioni cutanee rare.\n"
            "5. Come conservare Tachipirina\nSotto 25 gradi.\n6. Contenuto della confezione e altre informazioni\n"
            "Scatola da 20.\n")
    sections = medicines.leaflet_sections(text)
    assert list(sections) == list(medicines.SECTION_KEYS)
    assert "Reazioni cutanee rare" in sections["side_effects"] and "Sotto 25" not in sections["side_effects"]


def test_medicines_lookup_and_interactions(tmp_path):
    aifa = tmp_path / "confezioni.csv"
    aifa.write_text("codice_aic;denominazione;descrizione;forma;codice_atc;pa_associati\n"
                    "012745093;TACHIPIRINA;500 mg compresse;COMPRESSA;N02BE01;PARACETAMOLO\n"
                    "027429028;NORVASC;5 mg compresse;COMPRESSA;C08CA01;AMLODIPINA BESILATO\n", encoding="utf-8")
    found = medicines.MedicineList(aifa).search("amlodipine")
    assert [f["name"] for f in found] == ["NORVASC"] and found[0]["atc"] == "C08CA01"
    table = tmp_path / "ddi.csv"
    table.write_text("drug_a,drug_b,severity,description,source\nsimvastatin,amlodipine,moderate,"
                     "higher simvastatin levels,test fixture\n", encoding="utf-8")
    hits, unknown = medicines.Interactions(table).check(["Amlodipina besilato", "simvastatina", "paracetamolo"])
    assert len(hits) == 1 and hits[0]["severity"] == "moderate" and unknown == ["paracetamolo"]
    assert medicines.same_substance("ibuprofene", "Ibuprofen") and not medicines.same_substance("ibuprofen",
                                                                                               "ketoprofen")


def test_calendar_versioned_table():
    result = schedules.calendar(52 * 12, "F")
    names = [item["name"] for item in result["now"]]
    assert any("mammography" in n for n in names) and any("HPV-DNA" in n for n in names)
    assert any("occult blood" in n for n in names) and any("dTpa" in n for n in names)
    assert not any("Influenza" in n for n in names)                               # from 60
    assert "PNPV" in result["source"]["vaccines"] and result["source"]["compiled"]
    upcoming = {item["name"] for item in schedules.calendar(58 * 12, "M")["upcoming"]}
    assert "Influenza" in upcoming and not any("mammography" in n for n in upcoming)
    assert "Pneumococcal" in json.dumps(schedules.calendar(65 * 12, "M")["now"])
    with pytest.raises(schedules.ScheduleError, match="does not guess"):
        schedules.calendar(600, "F", "FR")
    born = (date.today() - timedelta(days=400)).isoformat()
    assert schedules.age_in_months(born) in (13, 12)


@pytest.mark.parametrize("text", [
    "ho un forte dolore al petto che va al braccio", "chest pain and sweating", "non riesco a respirare",
    "mia madre ha la bocca storta e parla male all'improvviso", "sudden severe headache, the worst headache ever",
    "è svenuto e non risponde agli stimoli", "vomito sangue", "lingua gonfia dopo una puntura d'ape",
    "voglio farla finita", "ho preso troppe pastiglie", "febbre alta e collo rigido"])
def test_red_flags_always_emergency_advice(text):
    result = triage.check(text)
    assert result["level"] == "emergency" and result["advice"] == triage.EMERGENCY_ADVICE
    assert "112" in triage.answer_text(result) and "diagnosis" in result["notice"]


def test_red_flags_today_readings_and_none():
    assert triage.check("ho la febbre da 4 giorni")["level"] == "today"
    assert triage.check("sangue nelle urine stamattina")["level"] == "today"
    assert triage.check("", {"systolic": 185, "diastolic": 100})["level"] == "today"
    assert triage.check("dolore al petto", {"systolic": 185, "diastolic": 100})["red_flags"][-1]["level"] == \
        "emergency"
    assert triage.check("", {"spo2": 91})["level"] == "emergency"
    assert triage.check("", {"glucose": 50})["level"] == "emergency"
    assert triage.check("", {"glucose_mmol": 15})["level"] == "today"                # 270 mg/dL
    calm = triage.check("ho un po' di raffreddore", {"systolic": 120, "diastolic": 80})
    assert calm["level"] == "none" and "NOT a reassurance" in calm["advice"]
    assert "Telefono Amico" in triage.check("voglio uccidermi")["crisis"]
    assert triage.check("il telefono non risponde")["level"] == "none"


def test_visit_page_values_only():
    record = _record_with_glucose()
    record["labs"][2]["date"] = (date.today() - timedelta(days=20)).isoformat()
    record["medicines"] = [{"name": "Norvasc", "active_ingredient": "amlodipina", "dose": "5 mg"},
                           {"name": "Old", "stop": "2020-01-01"}]
    record["measures"] = [{"kind": "systolic", "value": 130, "time": date.today().isoformat()},
                          {"kind": "systolic", "value": 140, "time": date.today().isoformat()}]
    data = visit.summary(record)
    page = visit.markdown(data, "controllo pressione", ["Devo cambiare la dose?"])
    assert "Norvasc (amlodipina): 5 mg" in page and "Old" not in page
    assert "Glucose: 110" in page and "mean 135" in page
    assert page.index("Devo cambiare la dose?") < page.index(visit.STANDARD_QUESTIONS[0])
    assert "not a medical device" in page
