"""
Home measurements from devices and apps, read on this computer: blood pressure, glucose, weight, pulse, SpO2,
temperature (engine/formats/health/records.py MEASURES).

  CSV            exports of blood-pressure monitors (Omron Connect, Withings, Beurer...), glucose meters and sensors
                 (FreeStyle Libre / LibreView, Accu-Chek, Contour...), smart scales and generic tables: the header row
                 is found in the first lines and the columns recognised by their names (Italian / English: "Sistolica",
                 "Systolic (mmHg)", "Historic Glucose mg/dL", "Peso (kg)"...); the unit comes from the header
                 (mg/dL or mmol/L, kg or lb) and is converted by code to the stored unit
  Apple Health   export.xml (or the export .zip), STREAMED by engine/domains/everyday/fitness/imports.read_apple_health: daily means of
                 the blood pressure, glucose, weight, resting heart rate, SpO2 and temperature records
  FHIR           vital-sign Observations (LOINC 8480-6 / 8462-4 blood pressure, 8867-4 heart rate, 29463-7 weight,
                 2708-6 / 59408-5 SpO2, 8310-5 temperature, 2339-0 / 15074-8 glucose)

Dates: ISO, or day first (03/02/2025 = 3 February) unless the day cannot be the first number. Nothing is guessed: a
row whose date or value cannot be read is counted and left out.
"""

from __future__ import annotations

import csv
import io
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from engine.formats.health.labs import number

LB_KG = 0.45359237
GLUCOSE_MMOL_TO_MGDL = 18.0156                # glucose molar mass 180.156 g/mol: 1 mmol/L = 18.0156 mg/dL
HEADER_SCAN_LINES = 6
MAX_ZIP_XML_MB = 4096

COLUMN_WORDS = {
    "systolic": ("systolic", "sistolica", "sistolico", "sys", "max pressure", "pressione massima"),
    "diastolic": ("diastolic", "diastolica", "diastolico", "dia", "min pressure", "pressione minima"),
    "pulse": ("pulse", "pulsazioni", "battiti", "heart rate", "frequenza cardiaca", "bpm", "pul"),
    "glucose": ("glucose", "glicemia", "glucosio", "blood sugar", "bg"),
    "weight": ("weight", "peso", "body mass", "massa corporea"),
    "spo2": ("spo2", "saturazione", "oxygen saturation", "sp02", "ossigeno"),
    "temperature": ("temperature", "temperatura", "temp"),
    "date": ("date", "data", "timestamp", "giorno", "day", "time", "ora", "device timestamp", "measurement date"),
}
APPLE_KINDS = {"BloodPressureSystolic": "systolic", "BloodPressureDiastolic": "diastolic", "BloodGlucose": "glucose",
               "BodyMass": "weight", "RestingHeartRate": "pulse", "OxygenSaturation": "spo2",
               "BodyTemperature": "temperature"}
FHIR_KINDS = {"8480-6": "systolic", "8462-4": "diastolic", "8867-4": "pulse", "29463-7": "weight",
              "3141-9": "weight", "2708-6": "spo2", "59408-5": "spo2", "8310-5": "temperature",
              "2339-0": "glucose", "15074-8": "glucose"}


class DeviceError(ValueError):
    pass


def parse_time(text: str) -> str:
    """An ISO date-time ("2025-02-03T07:15" / "2025-02-03") of the usual export spellings ("" when unreadable)."""
    value = str(text or "").strip().replace("T", " ").replace(",", " ")
    value = re.sub(r"\s+", " ", re.sub(r"(?i)\s*(?:z|[+-]\d{2}:?\d{2})$", "", value))
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            return datetime.strptime(value, pattern).isoformat(timespec="minutes").replace("T00:00", "")
        except ValueError:
            continue
    match = re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?: (\d{1,2}):(\d{2})(?::\d{2})?(?: ?([AaPp][Mm]))?)?$",
                     value)
    if not match:
        return ""
    first, second, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    year += 2000 if year < 100 else 0
    day, month = (first, second) if first > 12 or second <= 12 else (second, first)
    hour, minute = int(match.group(4) or 0), int(match.group(5) or 0)
    if match.group(6) and match.group(6).lower() == "pm" and hour < 12:
        hour += 12
    try:
        moment = datetime(year, month, day, hour, minute)
    except ValueError:
        return ""
    return moment.isoformat(timespec="minutes") if match.group(4) else moment.date().isoformat()


def _kind_of(header: str) -> str:
    text = re.sub(r"[_()\[\]]", " ", header.strip().lower())
    for kind, words in COLUMN_WORDS.items():
        if any(re.search(rf"(?:^|\W){re.escape(word)}(?:$|\W)", text) for word in words):
            return kind
    return ""


def _header(rows: list[list[str]]) -> tuple[int, dict[str, int]]:
    """The header row (index) and the column of each kind it names."""
    for index, row in enumerate(rows[:HEADER_SCAN_LINES]):
        columns: dict[str, int] = {}
        for position, cell in enumerate(row):
            kind = _kind_of(cell)
            if kind and kind not in columns:
                columns[kind] = position
        if "date" in columns and len(columns) >= 2:
            # a separate "time" / "ora" column next to the date
            times = [p for p, cell in enumerate(row) if cell.strip().lower() in ("time", "ora", "orario") and
                     p != columns["date"]]
            if times:
                columns["clock"] = times[0]
            return index, columns
    raise DeviceError("no header with a date column and a measurement column (systolic / glucose / weight...)")


def _glucose_unit(header: str, values: list[float]) -> str:
    text = header.lower()
    if "mmol" in text:
        return "mmol/L"
    if "mg" in text:
        return "mg/dL"
    return "mmol/L" if values and max(values) < 35 else "mg/dL"   # no unit written: mmol/L values stay below ~35


def read_csv_text(text: str, source: str = "") -> tuple[list[dict], dict]:
    """(measurements, summary) of a device CSV export."""
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample.split("\n", HEADER_SCAN_LINES)[-1][:4096] or sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = list(csv.reader(io.StringIO(text), dialect))
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise DeviceError(f"unreadable CSV: {exc}") from None
    start, columns = _header(rows)
    header = rows[start]
    data = rows[start + 1:]
    kinds = [k for k in columns if k not in ("date", "clock")]
    glucose_unit = ""
    if "glucose" in columns:
        values = [number(r[columns["glucose"]]) for r in data if columns["glucose"] < len(r)]
        glucose_unit = _glucose_unit(header[columns["glucose"]], [v for v in values if v is not None])
    weight_lb = "weight" in columns and re.search(r"\blbs?\b|pound|libbre", header[columns["weight"]].lower())
    measures, skipped = [], 0
    for row in data:
        if not any(cell.strip() for cell in row):
            continue
        raw_time = row[columns["date"]] if columns["date"] < len(row) else ""
        if "clock" in columns and columns["clock"] < len(row):
            raw_time = f"{raw_time} {row[columns['clock']]}"
        moment = parse_time(raw_time)
        if not moment:
            skipped += 1
            continue
        found = False
        for kind in kinds:
            value = number(row[columns[kind]]) if columns[kind] < len(row) else None
            if value is None:
                continue
            if kind == "glucose" and glucose_unit == "mmol/L":
                value = round(value * GLUCOSE_MMOL_TO_MGDL, 1)
            if kind == "weight" and weight_lb:
                value = round(value * LB_KG, 2)
            measures.append({"kind": kind, "value": value, "time": moment, "source": source})
            found = True
        skipped += 0 if found else 1
    summary = {"rows": len(data), "measurements": len(measures), "skipped_rows": skipped,
               "kinds": sorted({m["kind"] for m in measures})}
    if glucose_unit:
        summary["glucose_unit_in_file"] = glucose_unit
    return measures, summary


def _apple_xml(path: Path, folder: str) -> Path:
    """export.xml itself, or extracted from the export .zip into `folder` (streamed, size-bounded)."""
    if path.suffix.lower() != ".zip":
        return path
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, EOFError) as exc:
        raise DeviceError(f"{path.name} is not a readable zip ({exc})") from None
    with archive:
        member = next((i for i in archive.infolist() if i.filename.endswith("export.xml") and
                       "export_cda" not in i.filename), None)
        if member is None:
            raise DeviceError("the zip holds no Apple Health export.xml")
        if member.file_size > MAX_ZIP_XML_MB * 1024 * 1024:
            raise DeviceError("export.xml is larger than the limit")
        target = Path(folder) / "export.xml"
        with archive.open(member) as source, open(target, "wb") as handle:
            shutil.copyfileobj(source, handle, 1024 * 1024)
        return target


def read_apple_health(path: Path, start: str = "", end: str = "") -> tuple[list[dict], dict]:
    """Daily values of the health measurements of an Apple Health export (export.xml or the .zip)."""
    from engine.domains.everyday.fitness.imports import ImportFailure, read_apple_health as stream

    with tempfile.TemporaryDirectory(prefix="carlegid_health_apple_") as folder:
        try:
            data = stream(_apple_xml(Path(path), folder), tuple(APPLE_KINDS), start, end)
        except ImportFailure as exc:
            raise DeviceError(str(exc)) from exc
    measures = []
    for apple, days in data["daily"].items():
        kind = APPLE_KINDS.get(apple)
        unit = str(data["units"].get(apple, ""))
        for day, value in days.items():
            if kind == "glucose" and unit.lower().startswith("mmol"):       # "mmol<180.15588...>/L"
                value = value * GLUCOSE_MMOL_TO_MGDL
            elif kind == "weight" and unit.lower() in ("lb", "lbs"):
                value = value * LB_KG
            elif kind == "spo2" and value <= 1.0:
                value = value * 100
            elif kind == "temperature" and unit.lower() in ("degf", "°f"):
                value = (value - 32) * 5 / 9
            measures.append({"kind": kind, "value": round(value, 2), "time": day, "source": "Apple Health (daily mean)"})
    return measures, {"records": data["records"], "measurements": len(measures),
                      "kinds": sorted({m["kind"] for m in measures})}


def from_fhir(resources: list[dict], source: str = "FHIR") -> list[dict]:
    """The vital-sign Observations of FHIR resources as measurements (the other Observations are lab results)."""
    from engine.formats.health.labs import _observations

    measures = []
    for observation in _observations(resources):
        codes = [c.get("code") for c in (observation.get("code") or {}).get("coding") or [] if isinstance(c, dict)]
        kind = next((FHIR_KINDS[c] for c in codes if c in FHIR_KINDS), "")
        quantity = observation.get("valueQuantity") or {}
        value = number(quantity.get("value")) if isinstance(quantity, dict) else None
        when = parse_time(str(observation.get("effectiveDateTime") or "")[:16])
        if not kind or value is None or not when:
            continue
        unit = str(quantity.get("unit") or quantity.get("code") or "").lower()
        if kind == "glucose" and "mmol" in unit:
            value = round(value * GLUCOSE_MMOL_TO_MGDL, 1)
        elif kind == "weight" and unit in ("lb", "[lb_av]"):
            value = round(value * LB_KG, 2)
        elif kind == "temperature" and unit in ("[degf]", "degf", "°f"):
            value = round((value - 32) * 5 / 9, 2)
        measures.append({"kind": kind, "value": value, "time": when, "source": source})
    return measures


def vital_codes() -> set[str]:
    return set(FHIR_KINDS)
