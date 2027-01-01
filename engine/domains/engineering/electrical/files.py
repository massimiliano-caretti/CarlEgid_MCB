"""
Readers of the field's files (read-only, offline):

  read_series     a meter load curve or a Home Assistant history export as (local start time, kWh in the interval)
                  rows. Long tables (date-time + value, or date + time + value; e-distribuzione / supplier
                  exports, the "Download data" of the Home Assistant history) and wide tables (one row per day with
                  24 hourly or 96 quarter-hour columns). Values: energy per interval, cumulative meter readings
                  (differences) or average power (W / kW, integrated over the interval).
  read_weather    hourly irradiance and temperature of an EPW file (EnergyPlus) or a PVGIS TMY CSV / JSON, times in
                  UTC, with the site.
  read_matpower   a MATPOWER case (.m): baseMVA, bus, gen, branch matrices.
  read_qet        a QElectroTech project (.qet, XML): folios, elements by type, labels, conductors.

Decimal commas, the usual separators and ISO or Italian date formats are accepted; anything ambiguous is refused
with what to pass (values=..., column=...).
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from engine.domains.engineering.electrical import ElectricalError

MAX_BYTES = 64 * 1024 * 1024
DATE_FORMATS = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M",
                "%d-%m-%Y", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
                "%Y/%m/%d", "%d/%m/%y %H:%M", "%d/%m/%y", "%Y%m%d:%H%M", "%Y%m%d %H:%M", "%Y%m%d")
VALUE_NAMES = ("kwh", "valore", "value", "consumo", "energia", "energy", "attiva", "active", "prelievo", "state")
VALUE_KINDS = ("auto", "interval_kWh", "interval_Wh", "cumulative_kWh", "power_W", "power_kW")


def _text(path: Path) -> str:
    size = path.stat().st_size
    if size > MAX_BYTES:
        raise ElectricalError(f"{path.name}: file too large ({size / 1e6:.0f} MB)")
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _number(cell: str) -> float | None:
    text = str(cell).strip().replace(" ", "").replace(" ", "")
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if np.isfinite(value) else None


def parse_time(text: str, zone: Any = None) -> datetime | None:
    """A local naive datetime from an ISO / Italian / compact text; aware times are converted to `zone`."""
    value = str(text).strip().strip('"')
    if not value or not re.search(r"\d", value):
        return None
    moment = None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        for pattern in DATE_FORMATS:
            try:
                moment = datetime.strptime(value, pattern)
                break
            except ValueError:
                continue
    if moment is None or not 1900 <= moment.year <= 2200:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(zone).replace(tzinfo=None) if zone else moment.astimezone().replace(tzinfo=None)
    return moment


def _zone(name: str):
    if not name:
        return None
    from zoneinfo import ZoneInfo

    try:
        return ZoneInfo(name)
    except Exception:
        raise ElectricalError(f"unknown time zone {name!r} (use an IANA name such as Europe/Rome)") from None


def utc_to_local(times_utc: np.ndarray, tz: str = "") -> list[datetime]:
    """UTC datetime64 values as naive local times of the zone (default this computer's)."""
    from datetime import timezone

    zone = _zone(tz)
    return [moment.replace(tzinfo=timezone.utc).astimezone(zone).replace(tzinfo=None)
            for moment in times_utc.astype("datetime64[s]").tolist()]


def _rows(text: str) -> list[list[str]]:
    sample = "\n".join(text.splitlines()[:30])
    counts = {sep: sample.count(sep) for sep in (";", "\t", ",")}
    delimiter = max(counts, key=counts.get) if any(counts.values()) else ","
    try:
        return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in row)]
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise ElectricalError(f"unreadable table: {exc}") from None


def _time_of_day(cell: str) -> timedelta | None:
    """'08:15', '08:15-08:30' (start), '8' / '1'..'24' hour numbers (hour n = n-1..n) -> offset from midnight."""
    text = str(cell).strip()
    match = re.match(r"^(\d{1,2})[:.](\d{2})(?::(\d{2}))?", text)
    if match:
        return timedelta(hours=int(match.group(1)), minutes=int(match.group(2)), seconds=int(match.group(3) or 0))
    if re.fullmatch(r"\d{1,2}", text) and 1 <= int(text) <= 25:
        return timedelta(hours=int(text) - 1)
    return None


def _convert(times: list[datetime], values: list[float], kind: str, notes: list[str]) -> list[tuple[datetime, float]]:
    order = np.argsort(np.array(times, dtype="datetime64[s]"))
    times = [times[i] for i in order]
    values = [values[i] for i in order]
    if kind in ("interval_kWh", "interval_Wh"):
        factor = 1e-3 if kind == "interval_Wh" else 1.0
        return [(t, v * factor) for t, v in zip(times, values)]
    if kind == "cumulative_kWh":
        out = []
        resets = 0
        for (t0, v0), (_t1, v1) in zip(zip(times, values), list(zip(times, values))[1:]):
            step = v1 - v0
            if step < 0:
                resets += 1
                continue
            out.append((t0, step))
        if resets:
            notes.append(f"{resets} meter resets skipped (a cumulative reading went down)")
        return out
    if kind in ("power_W", "power_kW"):
        factor = 1e-3 if kind == "power_W" else 1.0
        out = []
        for (t0, v0), t1 in zip(zip(times, values), times[1:]):
            hours = (t1 - t0).total_seconds() / 3600
            if hours > 0:
                out.append((t0, v0 * factor * hours))
        notes.append("average power integrated as a step function until the next sample")
        return out
    raise ElectricalError(f"values: one of {', '.join(VALUE_KINDS)}")


def read_series(path: Path, values: str = "auto", column: str | None = None, timestamps: str = "start",
                tz: str = "") -> dict:
    """(local start time, kWh) rows of a meter / Home Assistant CSV, with the detected layout and notes."""
    if values not in VALUE_KINDS:
        raise ElectricalError(f"values: one of {', '.join(VALUE_KINDS)}")
    zone = _zone(tz)
    rows = _rows(_text(Path(path)))
    if not rows:
        raise ElectricalError("empty file")
    notes: list[str] = []
    header_index = next((i for i, row in enumerate(rows[:15])
                         if any(re.search(r"[A-Za-z]", c) and parse_time(c) is None for c in row)), None)
    header = [c.strip().lower() for c in rows[header_index]] if header_index is not None else []
    data = rows[header_index + 1:] if header_index is not None else rows
    times: list[datetime] = []
    numbers: list[float] = []
    layout = ""
    if "state" in header and ("last_changed" in header or "last_updated" in header):
        layout = "Home Assistant history export"
        t_col = header.index("last_changed" if "last_changed" in header else "last_updated")
        v_col = header.index("state")
        for row in data:
            if len(row) > max(t_col, v_col):
                moment, number = parse_time(row[t_col], zone), _number(row[v_col])
                if moment is not None and number is not None:
                    times.append(moment)
                    numbers.append(number)
        if values == "auto":
            if len(numbers) > 2 and all(b >= a for a, b in zip(numbers, numbers[1:])):
                values = "cumulative_kWh"
                notes.append("non-decreasing values read as a cumulative energy meter in kWh (say values=... "
                             "otherwise)")
            else:
                raise ElectricalError("Home Assistant export: say what the state is — values=power_W, power_kW, "
                                      "interval_kWh or cumulative_kWh")
    else:
        wide = [row for row in data if row and parse_time(row[0]) is not None and
                sum(_number(c) is not None for c in row[1:]) >= 23]
        if len(wide) >= max(1, len(data) // 2) and len(wide[0]) >= 24:
            layout = "one row per day"
            irregular = False
            for row in wide:
                day = parse_time(row[0])
                cells = [n for n in (_number(c) for c in row[1:]) if n is not None]
                count = len(cells)
                step = 60 if count <= 25 else (15 if count <= 100 else 1440 / count)
                irregular = irregular or count not in (24, 96)
                for i, value in enumerate(cells):
                    times.append(day.replace(hour=0, minute=0, second=0) + timedelta(minutes=step * i))
                    numbers.append(value)
            if irregular:
                notes.append("days with 23 / 25 hours (daylight saving): values placed in sequence from midnight, "
                             "the second part of those days is shifted by one hour")
        else:
            layout = "date-time and value columns"
            if column is not None:
                if column.lower() not in header:
                    raise ElectricalError(f"column {column!r} not found; columns: {', '.join(header)}")
                v_col = header.index(column.lower())
            else:
                named = [i for i, h in enumerate(header) if any(n in h for n in VALUE_NAMES)]
                sample = data[min(len(data) - 1, 1)] if data else []
                numeric = [i for i, c in enumerate(sample) if _number(c) is not None and _time_of_day(c) is None
                           and parse_time(c) is None]
                candidates = [i for i in named if i in numeric] or numeric
                if not candidates:
                    raise ElectricalError("no numeric value column found: give column=<name>")
                v_col = candidates[-1] if not named else candidates[0]
            for row in data:
                if len(row) <= v_col:
                    continue
                number = _number(row[v_col])
                moment = None
                for i, cell in enumerate(row):
                    if i == v_col:
                        continue
                    moment = parse_time(cell, zone)
                    if moment is not None:
                        if moment.hour == moment.minute == 0 and i + 1 < len(row) and i + 1 != v_col:
                            offset = _time_of_day(row[i + 1])
                            if offset is not None:
                                moment = moment + offset
                        break
                if moment is not None and number is not None:
                    times.append(moment)
                    numbers.append(number)
            if header and v_col < len(header):
                notes.append(f"values from column {header[v_col]!r}")
        if values == "auto":
            values = "interval_kWh"
            notes.append("values read as kWh per interval (say values=interval_Wh, cumulative_kWh, power_W or "
                         "power_kW otherwise)")
    if len(times) < 2:
        raise ElectricalError("fewer than two dated values found: check the file or give column=...")
    series = _convert(times, numbers, values, notes)
    if timestamps == "end" and len(series) > 1:
        step = series[1][0] - series[0][0]
        series = [(t - step, v) for t, v in series]
        notes.append("times marked the END of each interval: moved to the start")
    return {"series": series, "layout": layout, "values": values, "rows": len(series), "notes": notes}


# --------------------------------------------------------------------------- #
# Weather files
# --------------------------------------------------------------------------- #

def _epw(text: str) -> dict:
    lines = text.splitlines()
    location = next(csv.reader([lines[0]]))
    latitude, longitude, tz = float(location[6]), float(location[7]), float(location[8])
    times, ghi, dni, dhi, temp = [], [], [], [], []
    for row in csv.reader(lines[8:]):
        if len(row) < 16:
            continue
        year, month, day, hour = (int(float(x)) for x in row[:4])
        local = datetime(year, month, day) + timedelta(hours=hour - 0.5)          # hour h = h-1..h, midpoint
        times.append(local - timedelta(hours=tz))
        temp.append(float(row[6]))
        ghi.append(float(row[13]))
        dni.append(float(row[14]))
        dhi.append(float(row[15]))
    return {"source": f"EPW {location[1]} ({location[3]}), {location[4]}", "latitude": latitude,
            "longitude": longitude, "timezone_hours": tz, "times_utc": np.array(times, dtype="datetime64[s]"),
            "ghi": np.array(ghi), "dni": np.array(dni), "dhi": np.array(dhi), "temperature": np.array(temp)}


def _pvgis_csv(text: str) -> dict:
    lines = text.splitlines()
    meta = {}
    start = None
    for i, line in enumerate(lines):
        if line.lower().startswith("time(utc)") or line.lower().startswith("time,"):
            start = i
            break
        match = re.match(r"^\s*(Latitude|Longitude)[^:]*:\s*[,;\t ]*\s*(-?[\d.]+)", line, re.I)
        if match:
            meta[match.group(1).lower()] = float(match.group(2))
    if start is None or "latitude" not in meta or "longitude" not in meta:
        raise ElectricalError("not a PVGIS TMY CSV (no Latitude / Longitude lines or no time(UTC) header)")
    header = [h.strip() for h in lines[start].split(",")]
    index = {name: header.index(name) for name in ("G(h)", "Gb(n)", "Gd(h)", "T2m") if name in header}
    if len(index) < 3:
        raise ElectricalError("PVGIS CSV without the G(h), Gb(n), Gd(h) columns")
    times, ghi, dni, dhi, temp = [], [], [], [], []
    for line in lines[start + 1:]:
        cells = line.split(",")
        moment = parse_time(cells[0]) if cells else None
        if moment is None or len(cells) < len(header):
            if times:
                break
            continue
        times.append(moment)
        ghi.append(float(cells[index["G(h)"]]))
        dni.append(float(cells[index["Gb(n)"]]))
        dhi.append(float(cells[index["Gd(h)"]]))
        temp.append(float(cells[index["T2m"]]) if "T2m" in index else 20.0)
    return {"source": "PVGIS TMY (EU JRC)", "latitude": meta["latitude"], "longitude": meta["longitude"],
            "timezone_hours": 0.0, "times_utc": np.array(times, dtype="datetime64[s]"), "ghi": np.array(ghi),
            "dni": np.array(dni), "dhi": np.array(dhi), "temperature": np.array(temp)}


def _pvgis_json(data: dict) -> dict:
    location = data["inputs"]["location"]
    hourly = data["outputs"]["tmy_hourly"]
    return {"source": "PVGIS TMY (EU JRC)", "latitude": float(location["latitude"]),
            "longitude": float(location["longitude"]), "timezone_hours": 0.0,
            "times_utc": np.array([parse_time(h["time(UTC)"]) for h in hourly], dtype="datetime64[s]"),
            "ghi": np.array([h["G(h)"] for h in hourly], dtype=float),
            "dni": np.array([h["Gb(n)"] for h in hourly], dtype=float),
            "dhi": np.array([h["Gd(h)"] for h in hourly], dtype=float),
            "temperature": np.array([h["T2m"] for h in hourly], dtype=float)}


def read_weather(path: Path) -> dict:
    """Hourly weather of an EPW, PVGIS TMY CSV or PVGIS TMY JSON file."""
    path = Path(path)
    text = _text(path)
    if path.suffix.lower() == ".epw" or text.startswith("LOCATION,"):
        data = _epw(text)
    elif text.lstrip().startswith("{"):
        try:
            data = _pvgis_json(json.loads(text))
        except (KeyError, ValueError, TypeError) as exc:
            raise ElectricalError(f"not a PVGIS TMY JSON: {exc}") from None
    else:
        data = _pvgis_csv(text)
    if data["times_utc"].size < 24:
        raise ElectricalError("fewer than 24 hourly rows")
    data["summary"] = {"hours": int(data["times_utc"].size), "GHI_kWh_m2": float(data["ghi"].sum() / 1000),
                       "DNI_kWh_m2": float(data["dni"].sum() / 1000), "DHI_kWh_m2": float(data["dhi"].sum() / 1000),
                       "mean_temperature_C": float(np.mean(data["temperature"])),
                       "latitude": data["latitude"], "longitude": data["longitude"], "source": data["source"]}
    return data


# --------------------------------------------------------------------------- #
# MATPOWER, QElectroTech
# --------------------------------------------------------------------------- #

def read_matpower(path: Path) -> dict:
    """baseMVA and the bus / gen / branch matrices of a MATPOWER case file."""
    text = re.sub(r"%[^\n]*", "", _text(Path(path)))
    case: dict[str, Any] = {}
    base = re.search(r"mpc\.baseMVA\s*=\s*([\d.eE+-]+)", text)
    case["baseMVA"] = float(base.group(1)) if base else 100.0
    for name in ("bus", "gen", "branch", "gencost"):
        match = re.search(rf"mpc\.{name}\s*=\s*\[(.*?)\]\s*;", text, re.S)
        if not match:
            continue
        rows = []
        for line in re.split(r"[;\n]", match.group(1)):
            # Inf stays a value ("no limit", e.g. a generator's Qmax): dropping it would shift the later columns
            numbers = [float(x.replace("Inf", "inf"))
                       for x in re.findall(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|-?Inf", line)] \
                if line.strip() else []
            if numbers:
                rows.append(numbers)
        case[name] = rows
    if not case.get("bus") or not case.get("branch"):
        raise ElectricalError("not a MATPOWER case: mpc.bus and mpc.branch not found")
    return case


def read_qet(path: Path) -> dict:
    """Summary of a QElectroTech project: title, folios with their element and conductor counts, element types."""
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(Path(path).read_bytes())
    except UnsafeDocument as exc:
        raise ElectricalError(str(exc)) from None
    except Exception as exc:
        raise ElectricalError(f"not a readable .qet project: {exc}") from None
    if root.tag != "project":
        raise ElectricalError("not a QElectroTech project (root element is not <project>)")
    names: dict[str, str] = {}
    for element in root.iter("element"):
        definition = element.find("definition")
        if definition is not None and element.get("name"):
            label = None
            for name in definition.iter("name"):
                if name.get("lang") in ("en", "it") and name.text:
                    label = name.text
                    if name.get("lang") == "en":
                        break
            names[element.get("name")] = label or element.get("name")
    folios = []
    types: dict[str, int] = {}
    labels = []
    for diagram in root.iter("diagram"):
        elements = [e for e in diagram.iter("element") if e.get("type")]
        conductors = list(diagram.iter("conductor"))
        for element in elements:
            kind = element.get("type", "").rsplit("/", 1)[-1]
            title = names.get(kind, kind.replace(".elmt", ""))
            types[title] = types.get(title, 0) + 1
            for info in element.iter("elementInformation"):
                if info.get("name") == "label" and info.text:
                    labels.append(info.text.strip())
        folios.append({"title": diagram.get("title", ""), "folio": diagram.get("folio", ""),
                       "elements": len(elements), "conductors": len(conductors)})
    return {"title": root.get("title", ""), "version": root.get("version", ""), "folios": folios,
            "element_types": dict(sorted(types.items(), key=lambda kv: -kv[1])), "labels": labels[:200],
            "total_elements": sum(f["elements"] for f in folios),
            "total_conductors": sum(f["conductors"] for f in folios)}

