"""
OBD logs and trips.

CSV logs: the wide exports of Torque (trackLog-*.csv), OBD Fusion and the agent's own live logs (one column per
parameter, a time column), and the long exports of Car Scanner (one row per value: time, PID name, value, unit) —
delimiter, decimal comma and units (°F, mph) recognised. Columns are matched to the standard parameters (pids.py) by
their names; unknown columns are listed, never guessed.

analyse(): per parameter count / min / max / mean and the share of samples outside the typical range, and the checks a
mechanic does first, all computed: total fuel trim per bank (lean / rich correction), coolant warm-up (thermostat),
charging voltage with the engine running, upstream O2 sensor switching, idle speed.

GPX trips: engine/formats/geodata (the Geography reader) gives distance, time and climbs; trip cost is calc.trip_cost.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from statistics import mean, median
from typing import Any

from engine.domains.engineering.vehicles import VehicleError, pids
from engine.formats.common.budget import check_size

MAX_BYTES = 64 * 1024 * 1024
COLUMNS: tuple[tuple[str, str], ...] = (
    ("stft_b1", r"short.?term.*(?:bank ?1|b1)|(?:bank ?1|b1).*short.?term|\bstft ?(?:b)?1\b|\bstft\b(?!.*2)"),
    ("ltft_b1", r"long.?term.*(?:bank ?1|b1)|(?:bank ?1|b1).*long.?term|\bltft ?(?:b)?1\b|\bltft\b(?!.*2)"),
    ("stft_b2", r"short.?term.*(?:bank ?2|b2)|(?:bank ?2|b2).*short.?term|\bstft ?(?:b)?2\b"),
    ("ltft_b2", r"long.?term.*(?:bank ?2|b2)|(?:bank ?2|b2).*long.?term|\bltft ?(?:b)?2\b"),
    ("o2_b1s1_voltage", r"(?:o2|oxygen|lambda).*(?:bank ?1|b1).*(?:sensor ?1|s1)|\bo2 ?b1 ?s1\b"),
    ("o2_b1s2_voltage", r"(?:o2|oxygen|lambda).*(?:bank ?1|b1).*(?:sensor ?2|s2)|\bo2 ?b1 ?s2\b"),
    ("o2_b2s1_voltage", r"(?:o2|oxygen|lambda).*(?:bank ?2|b2).*(?:sensor ?1|s1)|\bo2 ?b2 ?s1\b"),
    ("coolant_temp", r"coolant"),
    ("oil_temp", r"oil temp"),
    ("intake_temp", r"intake air temp|\biat\b"),
    ("ambient_temp", r"ambient"),
    ("timing_advance", r"timing advance"),
    ("rpm", r"engine rpm|\brpm\b|engine speed"),
    ("maf", r"mass air ?flow|\bmaf\b"),
    ("intake_pressure", r"intake manifold|manifold (?:absolute )?pressure|\bmap\b"),
    ("module_voltage", r"control module|module voltage|ecu voltage|battery voltage|voltage \(obd|\bvoltage\b"),
    ("engine_load", r"engine load|calculated load|\bload\b"),
    ("throttle", r"throttle"),
    ("fuel_rate", r"fuel (?:flow )?rate|fuel flow"),
    ("fuel_level", r"fuel level"),
    ("speed", r"vehicle speed|speed \(obd|\bspeed\b"),
)
TIME = re.compile(r"^\s*(?:time|seconds|secs?|device time|gps time|timestamp|t)\b", re.IGNORECASE)


def canonical(header: str) -> str:
    """The standard parameter a column name stands for ("" = unknown)."""
    text = header.lower()
    if "gps" in text:                                  # GPS speed / altitude: not the car's own values
        return ""
    for name, pattern in COLUMNS:
        if re.search(pattern, text):
            return name
    return ""


def _number(text: str, decimal_comma: bool) -> float | None:
    value = str(text or "").strip()
    if not value or value in ("-", "∞", "NaN", "nan"):
        return None
    if decimal_comma:
        value = value.replace(".", "").replace(",", ".") if re.fullmatch(r"-?[\d.]+,\d+", value) else \
            value.replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return None


def _seconds(text: str, decimal_comma: bool) -> float | None:
    number = _number(text, decimal_comma)
    if number is not None:
        return number
    match = re.search(r"(\d{1,2}):(\d{2}):(\d{2}(?:[.,]\d+)?)", str(text or ""))
    if match:
        return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3).replace(",", "."))
    return None


def _convert(name: str, header: str, value: float) -> float:
    lower = header.lower()
    if name.endswith("_temp") and ("°f" in lower or "(f)" in lower or "fahrenheit" in lower):
        return (value - 32) * 5 / 9
    if name == "speed" and "mph" in lower:
        return value * 1.609344
    return value


def read_log(path: Path) -> dict:
    """{format, rows [{t, name: value}], columns {header: name}, unknown [headers]}."""
    check_size(path, MAX_BYTES, VehicleError, "{name} is larger than {mb} MB")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_log(text)


def parse_log(text: str) -> dict:
    sample = text[:8192]
    delimiter = ";" if sample.count(";") > sample.count(",") else ("\t" if sample.count("\t") > sample.count(",")
                                                                   else ",")
    decimal_comma = delimiter != "," and bool(re.search(r"\d,\d", sample))
    try:
        rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in row)]
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise VehicleError(f"unreadable log: {exc}") from None
    if len(rows) < 2:
        raise VehicleError("the log has no data rows")
    header = [cell.strip() for cell in rows[0]]
    lower = [cell.lower() for cell in header]
    if any("pid" == c or c.startswith("pid") for c in lower) and any(c.startswith("value") for c in lower):
        return _long(header, rows[1:], decimal_comma)
    times = [i for i, cell in enumerate(header) if TIME.match(cell)]
    time_index = next((i for i in times if "gps" not in header[i].lower()), times[0] if times else None)
    columns, unknown = {}, []
    for index, cell in enumerate(header):
        if index == time_index:
            continue
        name = canonical(cell)
        if name and name not in columns.values():
            columns[index] = name
        elif cell:
            unknown.append(cell)
    if not columns:
        raise VehicleError("no OBD parameter recognised in the columns: " + ", ".join(header[:20]))
    out_rows, start = [], None
    for number, row in enumerate(rows[1:]):
        t = _seconds(row[time_index], decimal_comma) if time_index is not None and time_index < len(row) else None
        if t is None:
            t = float(number)
        start = t if start is None else start
        values = {"t": round(t - start, 3)}
        for index, name in columns.items():
            if index < len(row):
                value = _number(row[index], decimal_comma)
                if value is not None:
                    values[name] = _convert(name, header[index], value)
        if len(values) > 1:
            out_rows.append(values)
    return {"format": "wide CSV (Torque / OBD Fusion / CarlEgid)", "rows": out_rows,
            "columns": {header[i]: n for i, n in columns.items()}, "unknown": unknown,
            "time_column": header[time_index] if time_index is not None else "row number (no time column)"}


def _long(header: list[str], rows: list[list[str]], decimal_comma: bool) -> dict:
    lower = [c.lower() for c in header]
    pid_i = next(i for i, c in enumerate(lower) if c.startswith("pid"))
    value_i = next(i for i, c in enumerate(lower) if c.startswith("value"))
    time_i = next((i for i, c in enumerate(header) if TIME.match(c)), None)
    unit_i = next((i for i, c in enumerate(lower) if c.startswith("unit")), None)
    by_time: dict[float, dict] = {}
    columns, unknown = {}, set()
    for number, row in enumerate(rows):
        if max(pid_i, value_i) >= len(row):
            continue
        label = row[pid_i].strip()
        unit = row[unit_i] if unit_i is not None and unit_i < len(row) else ""
        name = canonical(label)
        if not name:
            unknown.add(label)
            continue
        value = _number(row[value_i], decimal_comma)
        t = _seconds(row[time_i], decimal_comma) if time_i is not None and time_i < len(row) else float(number)
        if value is None or t is None:
            continue
        columns[label] = name
        by_time.setdefault(round(t, 1), {"t": round(t, 1)})[name] = _convert(name, f"{label} ({unit})", value)
    if not columns:
        raise VehicleError("no OBD parameter recognised in the PID column")
    out_rows = [by_time[t] for t in sorted(by_time)]
    start = out_rows[0]["t"] if out_rows else 0
    for row in out_rows:
        row["t"] = round(row["t"] - start, 3)
    return {"format": "long CSV (Car Scanner: one value per row)", "rows": out_rows, "columns": columns,
            "unknown": sorted(unknown), "time_column": header[time_i] if time_i is not None else "row number"}


def _series(rows: list[dict], name: str) -> list[tuple[float, float]]:
    return [(row["t"], float(row[name])) for row in rows if name in row]


def analyse(log: dict) -> dict:
    rows = log["rows"]
    names = sorted({k for row in rows for k in row if k != "t"})
    stats: dict[str, Any] = {}
    for name in names:
        values = [v for _, v in _series(rows, name)]
        if not values:
            continue
        entry: dict[str, Any] = {"count": len(values), "min": round(min(values), 3), "max": round(max(values), 3),
                                 "mean": round(mean(values), 3), "median": round(median(values), 3)}
        spec = pids.BY_NAME.get(name)
        if spec is not None:
            entry["unit"] = spec.unit
            if spec.typical is not None and name not in ("rpm", "engine_load", "intake_pressure", "timing_advance"):
                low, high = spec.typical
                entry["typical"] = [low, high]
                entry["outside_typical_percent"] = round(100 * sum(not low <= v <= high for v in values) / len(values),
                                                         1)
        stats[name] = entry
    duration = rows[-1]["t"] - rows[0]["t"] if rows else 0
    return {"samples": len(rows), "duration_s": round(duration, 1), "parameters": stats, "checks": checks(rows),
            "note": "typical ranges are a guide for a healthy warm engine, not the manufacturer's specification"}


def checks(rows: list[dict]) -> list[dict]:
    """The first checks of a diagnosis, each computed from the samples; only those the log allows."""
    out = []
    running = [r for r in rows if r.get("rpm", 0) > 400]
    warm = [r for r in running if r.get("coolant_temp", 0) >= 70] or running
    for bank in (1, 2):
        pairs = [r[f"stft_b{bank}"] + r[f"ltft_b{bank}"] for r in warm if f"stft_b{bank}" in r and f"ltft_b{bank}" in r]
        if len(pairs) >= 5:
            total = mean(pairs)
            verdict = ("ok" if abs(total) <= 10 else ("lean: the ECU adds fuel (air leak after the MAF, weak "
                       "fuel pressure, dirty MAF...)" if total > 0 else "rich: the ECU removes fuel (leaking "
                       "injector, high fuel pressure, purge valve stuck open...)"))
            out.append({"check": f"total fuel trim bank {bank}", "value_percent": round(total, 1),
                        "limit": "±10 % (beyond ±25 % the ECU usually stores P0171-P0175)", "result": verdict})
    coolant = _series(rows, "coolant_temp")
    if len(coolant) >= 5:
        reached = next((t for t, v in coolant if v >= 80), None)
        span = coolant[-1][0] - coolant[0][0]
        result = "ok" if reached is not None else (
            "never reached 80 °C in a long run: thermostat possibly stuck open (P0128)" if span >= 900 else
            "the log is too short to judge the warm-up")
        out.append({"check": "coolant warm-up", "max_c": round(max(v for _, v in coolant), 1),
                    "seconds_to_80c": reached, "result": result})
    volts = [r["module_voltage"] for r in running if "module_voltage" in r]
    if len(volts) >= 5:
        average = mean(volts)
        out.append({"check": "charging voltage (engine running)", "mean_v": round(average, 2), "limit": "13.2-14.8 V",
                    "result": "ok" if 13.2 <= average <= 14.8 else ("low: alternator / regulator or belt"
                                                                    if average < 13.2 else "high: regulator")})
    o2 = [(r["t"], r["o2_b1s1_voltage"]) for r in warm if "o2_b1s1_voltage" in r]
    if len(o2) >= 20:
        crossings = sum(1 for (_, a), (_, b) in zip(o2, o2[1:]) if (a - 0.45) * (b - 0.45) < 0)
        span = max(o2[-1][0] - o2[0][0], 1e-9)
        result = ("stuck: no switching around 0.45 V (sensor, or open loop / a big mixture fault)" if crossings == 0
                  else "switching")
        out.append({"check": "upstream O2 sensor switching (bank 1)", "crossings": crossings,
                    "per_10_s": round(crossings / span * 10, 2), "result": result,
                    "note": "a sparse log under-counts the switching; a healthy sensor switches several times a "
                            "second at 2000 rpm"})
    idle = [r["rpm"] for r in rows if r.get("speed", 1) == 0 and 300 < r.get("rpm", 0) < 1500
            and r.get("coolant_temp", 90) >= 70]
    if len(idle) >= 5:
        average = mean(idle)
        out.append({"check": "warm idle speed", "mean_rpm": round(average), "typical": "600-1000 rpm",
                    "result": "ok" if 600 <= average <= 1000 else ("low" if average < 600 else "high")})
    return out


CHART_GROUPS = (("speed_rpm", "Engine speed and vehicle speed", ("rpm", "speed")),
                ("temperatures", "Temperatures (°C)", ("coolant_temp", "oil_temp", "intake_temp")),
                ("fuel_trims", "Fuel trims (%)", ("stft_b1", "ltft_b1", "stft_b2", "ltft_b2")),
                ("o2", "O2 sensor voltages (V)", ("o2_b1s1_voltage", "o2_b1s2_voltage", "o2_b2s1_voltage")),
                ("voltage", "Control module voltage (V)", ("module_voltage",)),
                ("air", "Air flow and load", ("maf", "engine_load", "intake_pressure", "throttle")))


def charts(rows: list[dict], folder: Path, stem: str) -> list[Path]:
    """PNG charts per group (new files only), with the typical range as dashed bounds where one exists."""
    from engine.domains.science.chemistry.plots import chart

    files = []
    for key, title, names in CHART_GROUPS:
        series = []
        for name in names:
            points = _series(rows, name)
            if len(points) >= 2:
                series.append({"x": [t for t, _ in points], "y": [v for _, v in points], "label": name})
        if not series:
            continue
        if len(series) == 1 or key in ("fuel_trims", "voltage"):
            spec = pids.BY_NAME.get(series[0]["label"])
            if spec is not None and spec.typical is not None:
                x = [series[0]["x"][0], series[0]["x"][-1]]
                series += [{"x": x, "y": [spec.typical[0]] * 2, "label": "typical low"},
                           {"x": x, "y": [spec.typical[1]] * 2, "label": "typical high"}]
        files.append(chart(series, folder, f"{stem}_{key}", title, "time (s)", ""))
    return files


def write_live_log(rows: list[dict], target: Path) -> Path:
    """The agent's own live log: CSV with a time column and one column per parameter (readable by read_log)."""
    names = sorted({k for row in rows for k in row if k != "t"})
    with target.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time (s)"] + [f"{n} ({pids.BY_NAME[n].unit})" if n in pids.BY_NAME else n for n in names])
        for row in rows:
            writer.writerow([row["t"]] + [row.get(n, "") for n in names])
    return target


def trip(path: Path) -> dict:
    """Distance, durations, climbs and speeds of a GPX trip (engine/formats/geodata, the Geography reader)."""
    from engine.formats.geodata.gpx import read_gpx
    from engine.formats.geodata.measure import track_stats

    data = read_gpx(path.read_bytes())
    if not data.tracks:
        raise VehicleError(f"{path.name} has no track")
    length = duration = moving = gain = 0.0
    top = 0.0
    for track in data.tracks:
        stats = track_stats(track)
        length += stats.length_m
        duration += stats.duration_s or 0
        moving += stats.moving_s or 0
        gain += stats.gain_m or 0
        top = max(top, stats.max_speed or 0)
    out = {"distance_km": round(length / 1000, 2), "duration_min": round(duration / 60, 1),
           "moving_min": round(moving / 60, 1), "climb_m": round(gain)}
    if moving > 0:
        out["average_moving_speed_km_h"] = round(length / moving * 3.6, 1)
    if top:
        out["max_speed_km_h"] = round(top * 3.6, 1)
        out["note"] = "the maximum speed comes from GPS points: one bad fix can inflate it"
    return out
