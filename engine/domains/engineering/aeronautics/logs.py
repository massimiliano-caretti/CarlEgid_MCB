"""
Drone flight logs read without extra libraries (pyulog / pymavlink stay the agent's libraries for run_python).

  PX4 ULog (.ulg)              the documented binary format: definitions ('F'), info and parameters ('I', 'M',
                               'P'), subscriptions ('A'), data ('D', nested types and arrays flattened as
                               "name.field" / "name[i]"), logged messages ('L', 'C'), dropouts ('O')
  ArduPilot DataFlash (.bin)   self-describing FMT messages (0xA3 0x95 header), scaled types (c, C, e, E, L)

read_log() returns a FlightLog: topics with their field names and rows, plus info, parameters and messages;
summary() gives the duration, the messages / errors, battery, altitude, speed, GPS and vibration figures computed
from the rows; table() a topic's columns (for CSV); track() the GPS track (for KML).
MAVLink telemetry logs (.tlog) need pymavlink: the tool says how to install it.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from engine.domains.engineering.aeronautics import AeroError

ULOG_MAGIC = b"ULog\x01\x12\x35"
DF_HEAD = b"\xa3\x95"
ULOG_TYPES = {"int8_t": ("b", 1), "uint8_t": ("B", 1), "int16_t": ("h", 2), "uint16_t": ("H", 2),
              "int32_t": ("i", 4), "uint32_t": ("I", 4), "int64_t": ("q", 8), "uint64_t": ("Q", 8),
              "float": ("f", 4), "double": ("d", 8), "bool": ("?", 1), "char": ("c", 1)}
LEVELS = {"0": "EMERGENCY", "1": "ALERT", "2": "CRITICAL", "3": "ERROR", "4": "WARNING", "5": "NOTICE", "6": "INFO",
          "7": "DEBUG"}
# DataFlash format characters: (struct code, scale)
DF_TYPES = {"a": ("32h", None), "b": ("b", None), "B": ("B", None), "h": ("h", None), "H": ("H", None),
            "i": ("i", None), "I": ("I", None), "f": ("f", None), "d": ("d", None), "n": ("4s", None),
            "N": ("16s", None), "Z": ("64s", None), "c": ("h", 0.01), "C": ("H", 0.01), "e": ("i", 0.01),
            "E": ("I", 0.01), "L": ("i", 1e-7), "M": ("B", None), "q": ("q", None), "Q": ("Q", None),
            "g": ("e", None)}                     # g: IEEE half-precision float (newer ArduPilot firmware)


@dataclass
class Topic:
    name: str
    fields: list[str]
    rows: list[tuple] = field(default_factory=list)
    truncated: bool = False

    def column(self, name: str) -> list:
        index = self.fields.index(name)
        return [row[index] for row in self.rows]


@dataclass
class FlightLog:
    kind: str                                      # "PX4 ULog" | "ArduPilot DataFlash"
    topics: dict[str, Topic] = field(default_factory=dict)
    info: dict[str, Any] = field(default_factory=dict)
    parameters: dict[str, Any] = field(default_factory=dict)
    messages: list[dict] = field(default_factory=list)
    dropouts_ms: list[int] = field(default_factory=list)
    time_field: str = "timestamp"                  # microseconds
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# ULog
# --------------------------------------------------------------------------- #

def _ulog_layout(formats: dict[str, list[tuple[str, str, int]]], name: str, prefix: str = "",
                 depth: int = 0) -> list[tuple[str, str]]:
    """Flattened (field name, struct code) of a ULog format, nested types expanded."""
    if depth > 8 or name not in formats:
        raise AeroError(f"ULog: unknown or recursive type {name!r}")
    out: list[tuple[str, str]] = []
    for type_name, field_name, count in formats[name]:
        label = prefix + field_name
        if type_name in ULOG_TYPES:
            code = ULOG_TYPES[type_name][0]
            if type_name == "char" and count > 1:
                out.append((label, f"{count}s"))
            elif count > 1:
                out += [(f"{label}[{i}]", code) for i in range(count)]
            else:
                out.append((label, code))
        else:
            for i in range(count):
                inner = f"{label}[{i}]." if count > 1 else f"{label}."
                out += _ulog_layout(formats, type_name, inner, depth + 1)
    return out


def _ulog_value(type_text: str, raw: bytes) -> Any:
    base = type_text.split("[")[0]
    if base == "char":
        return raw.split(b"\0")[0].decode("utf-8", "replace")
    if base in ULOG_TYPES:
        code, size = ULOG_TYPES[base]
        if len(raw) >= size:
            return struct.unpack("<" + code, raw[:size])[0]
    return raw.hex()


def read_ulog(data: bytes, max_rows: int = 200_000) -> FlightLog:
    if not data.startswith(ULOG_MAGIC):
        raise AeroError("not a ULog file (magic bytes missing)")
    log = FlightLog("PX4 ULog")
    log.info["file_version"] = data[7]
    log.info["start_timestamp_us"] = struct.unpack_from("<Q", data, 8)[0]
    formats: dict[str, list[tuple[str, str, int]]] = {}
    subscriptions: dict[int, tuple[str, list[tuple[str, str]], struct.Struct]] = {}
    pos, total, stored = 16, len(data), 0
    while pos + 3 <= total:
        size, kind = struct.unpack_from("<HB", data, pos)
        body = data[pos + 3:pos + 3 + size]
        pos += 3 + size
        if len(body) < size:
            log.notes.append("the file ends in the middle of a message (truncated log)")
            break
        tag = chr(kind)
        if tag == "F":
            text = body.decode("utf-8", "replace")
            name, _, fields = text.partition(":")
            parsed = []
            for item in filter(None, fields.split(";")):
                type_text, _, field_name = item.strip().partition(" ")
                count = 1
                if "[" in type_text:
                    type_text, count_text = type_text.split("[", 1)
                    count = int(count_text.rstrip("]"))
                parsed.append((type_text, field_name, count))
            formats[name] = parsed
        elif tag in ("I", "P", "M", "Q"):
            offset = 1 if tag in ("M", "Q") else 0
            key_len = body[offset]
            key = body[offset + 1:offset + 1 + key_len].decode("utf-8", "replace")
            type_text, _, key_name = key.partition(" ")
            value = _ulog_value(type_text, body[offset + 1 + key_len:])
            if tag == "P":
                log.parameters[key_name] = value
            elif tag == "I" or tag == "M":
                if tag == "M" and key_name in log.info and isinstance(value, str):
                    log.info[key_name] += value
                else:
                    log.info[key_name] = value
        elif tag == "A":
            multi_id, msg_id = struct.unpack_from("<BH", body, 0)
            name = body[3:].decode("utf-8", "replace")
            layout = [(f, c) for f, c in _ulog_layout(formats, name)]
            packer = struct.Struct("<" + "".join(c for _, c in layout))
            topic_name = name if multi_id == 0 else f"{name}_{multi_id}"
            subscriptions[msg_id] = (topic_name, layout, packer)
            log.topics.setdefault(topic_name, Topic(topic_name, [f for f, _ in layout]))
        elif tag == "D":
            msg_id = struct.unpack_from("<H", body, 0)[0]
            sub = subscriptions.get(msg_id)
            if sub is None:
                continue
            topic_name, layout, packer = sub
            topic = log.topics[topic_name]
            if stored >= max_rows:
                topic.truncated = True
                continue
            payload = body[2:2 + packer.size]
            if len(payload) < packer.size:                       # trailing padding is not logged
                payload = payload + b"\0" * (packer.size - len(payload))
            values = tuple(v.split(b"\0")[0].decode("utf-8", "replace") if isinstance(v, bytes) else v
                           for v in packer.unpack(payload))
            topic.rows.append(values)
            stored += 1
        elif tag in ("L", "C"):
            level = chr(body[0]) if body[0] >= 48 else str(body[0])
            offset = 3 if tag == "C" else 1
            stamp = struct.unpack_from("<Q", body, offset)[0]
            text = body[offset + 8:].split(b"\0")[0].decode("utf-8", "replace")
            log.messages.append({"time_us": stamp, "level": LEVELS.get(level, level), "text": text})
        elif tag == "O":
            log.dropouts_ms.append(struct.unpack_from("<H", body, 0)[0])
    if stored >= max_rows:
        log.notes.append(f"only the first {max_rows} data rows were read (agent setting max_log_rows)")
    return log


# --------------------------------------------------------------------------- #
# DataFlash
# --------------------------------------------------------------------------- #

def read_dataflash(data: bytes, max_rows: int = 200_000) -> FlightLog:
    if not data.startswith(DF_HEAD):
        raise AeroError("not an ArduPilot DataFlash .bin log (0xA3 0x95 header missing)")
    log = FlightLog("ArduPilot DataFlash", time_field="TimeUS")
    fmts: dict[int, tuple[str, int, list[str], list[tuple[str, float | None]], struct.Struct]] = {}
    fmt_struct = struct.Struct("<BB4s16s64s")
    unreadable: dict[int, int] = {}                # message types with an unknown format character -> length
    pos, total, stored, skipped = 0, len(data), 0, 0
    while pos + 3 <= total:
        if data[pos:pos + 2] != DF_HEAD:
            pos += 1
            skipped += 1
            continue
        msg_type = data[pos + 2]
        if msg_type == 128:
            if pos + 3 + fmt_struct.size > total:
                break
            type_id, length, name, fmt, columns = fmt_struct.unpack_from(data, pos + 3)
            name_s = name.split(b"\0")[0].decode("ascii", "replace")
            fmt_s = fmt.split(b"\0")[0].decode("ascii", "replace")
            cols = columns.split(b"\0")[0].decode("ascii", "replace").split(",")
            codes = []
            for char in fmt_s:
                if char not in DF_TYPES:
                    codes = []
                    break
                codes.append(DF_TYPES[char])
            if codes and len(cols) == len(codes):
                packer = struct.Struct("<" + "".join(c for c, _ in codes))
                fmts[type_id] = (name_s, length, cols, codes, packer)
                if name_s not in ("FMT",):
                    log.topics.setdefault(name_s, Topic(name_s, cols))
            elif length > 3:
                unreadable[type_id] = length
            pos += 3 + fmt_struct.size
            continue
        definition = fmts.get(msg_type)
        if definition is None and msg_type in unreadable:
            pos += unreadable[msg_type]                   # declared length: jump over it instead of re-synchronising
            continue
        if definition is None:
            pos += 1
            skipped += 1
            continue
        name_s, length, cols, codes, packer = definition
        if pos + 3 + packer.size > total:
            log.notes.append("the file ends in the middle of a message (truncated log)")
            break
        raw = packer.unpack_from(data, pos + 3)
        pos += max(length, 3 + packer.size)
        values: list[Any] = []
        index = 0
        for code, scale in codes:
            if code == "32h":
                values.append(list(raw[index:index + 32]))
                index += 32
                continue
            value = raw[index]
            index += 1
            if isinstance(value, bytes):
                value = value.split(b"\0")[0].decode("ascii", "replace")
            elif scale is not None:
                value = value * scale
            values.append(value)
        if name_s == "PARM" and "Name" in cols and "Value" in cols:
            log.parameters[values[cols.index("Name")]] = values[cols.index("Value")]
        elif name_s == "MSG" and "Message" in cols:
            log.messages.append({"time_us": values[cols.index("TimeUS")] if "TimeUS" in cols else None,
                                 "level": "INFO", "text": values[cols.index("Message")]})
        topic = log.topics.get(name_s)
        if topic is None:
            continue
        if stored >= max_rows:
            topic.truncated = True
            continue
        topic.rows.append(tuple(values))
        stored += 1
    if skipped:
        log.notes.append(f"{skipped} bytes skipped while re-synchronising (corrupt or unknown messages)")
    if unreadable:
        log.notes.append(f"{len(unreadable)} message type(s) with an unknown format character were skipped")
    if stored >= max_rows:
        log.notes.append(f"only the first {max_rows} data rows were read (agent setting max_log_rows)")
    return log


def read_log(path: Path, max_rows: int = 200_000, max_bytes: int = 512 * 1024 * 1024) -> FlightLog:
    size = path.stat().st_size
    if size > max_bytes:
        raise AeroError(f"{path.name} is {size / 1e6:.0f} MB: above the limit of {max_bytes / 1e6:.0f} MB")
    data = path.read_bytes()
    if data.startswith(ULOG_MAGIC):
        try:
            return read_ulog(data, max_rows)
        except (struct.error, IndexError) as exc:            # truncated inside a message
            raise AeroError(f"{path.name}: truncated or damaged ULog ({exc})") from None
    if data.startswith(DF_HEAD):
        return read_dataflash(data, max_rows)
    if path.suffix.lower() == ".tlog":
        raise AeroError("MAVLink .tlog telemetry logs need pymavlink (run_python with mavutil)")
    raise AeroError(f"{path.name}: neither a PX4 ULog nor an ArduPilot DataFlash log")


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #

def _stats(values: Iterable) -> dict | None:
    numbers = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)
               and math.isfinite(float(v))]
    if not numbers:
        return None
    return {"min": min(numbers), "max": max(numbers), "mean": sum(numbers) / len(numbers), "count": len(numbers)}


def _first(log: FlightLog, names: Sequence[str]) -> Topic | None:
    for name in names:
        topic = log.topics.get(name)
        if topic and topic.rows:
            return topic
    return None


def _time_span(log: FlightLog) -> tuple[float, float] | None:
    first, last = None, None
    for topic in log.topics.values():
        if log.time_field in topic.fields and topic.rows:
            column = topic.column(log.time_field)
            low, high = min(column), max(column)
            first = low if first is None else min(first, low)
            last = high if last is None else max(last, high)
    return (first, last) if first is not None else None


def track(log: FlightLog, limit: int = 20_000) -> list[dict]:
    """GPS fixes [{lat, lon, alt, time_s}] of a log (PX4: sensor_gps / vehicle_gps_position /
    vehicle_global_position; ArduPilot: GPS / POS)."""
    points: list[dict] = []
    if log.kind.startswith("PX4"):
        topic = _first(log, ("vehicle_global_position", "sensor_gps", "vehicle_gps_position"))
        if topic is None:
            return []
        f = topic.fields
        for row in topic.rows:
            if "lat" in f and isinstance(row[f.index("lat")], float):
                lat, lon = row[f.index("lat")], row[f.index("lon")]
                alt = row[f.index("alt")] if "alt" in f else None
            elif "latitude_deg" in f:
                lat, lon = row[f.index("latitude_deg")], row[f.index("longitude_deg")]
                alt = row[f.index("altitude_msl_m")] if "altitude_msl_m" in f else None
            elif "lat" in f:
                lat, lon = row[f.index("lat")] * 1e-7, row[f.index("lon")] * 1e-7
                alt = row[f.index("alt")] / 1000 if "alt" in f else None
            else:
                return []
            if lat == 0 and lon == 0:
                continue
            points.append({"lat": lat, "lon": lon, "alt": alt, "time_s": row[f.index("timestamp")] / 1e6})
    else:
        topic = _first(log, ("GPS", "POS"))
        if topic is None:
            return []
        f = topic.fields
        if "Lat" not in f or "Lng" not in f:
            return []
        for row in topic.rows:
            if "Status" in f and row[f.index("Status")] < 3:
                continue
            lat, lon = row[f.index("Lat")], row[f.index("Lng")]
            if lat == 0 and lon == 0:
                continue
            points.append({"lat": lat, "lon": lon, "alt": row[f.index("Alt")] if "Alt" in f else None,
                           "time_s": row[f.index("TimeUS")] / 1e6 if "TimeUS" in f else None})
    step = max(1, len(points) // limit)
    return points[::step]


def summary(log: FlightLog) -> dict:
    from engine.domains.humanities.geography.coords import great_circle_m

    out: dict[str, Any] = {"kind": log.kind}
    span = _time_span(log)
    if span:
        out["duration_s"] = (span[1] - span[0]) / 1e6
    info_keys = ("sys_name", "ver_hw", "ver_sw", "ver_sw_release", "sys_os_name", "sys_uuid")
    out["info"] = {k: v for k, v in log.info.items() if k in info_keys or k == "file_version"}
    out["parameters"] = len(log.parameters)
    out["topics"] = {name: {"rows": len(t.rows), "fields": len(t.fields), "truncated": t.truncated}
                     for name, t in sorted(log.topics.items()) if t.rows}
    problems = [m for m in log.messages if m["level"] in ("EMERGENCY", "ALERT", "CRITICAL", "ERROR", "WARNING")
                or any(word in str(m["text"]).lower() for word in ("fail", "error", "crash", "lost", "emergency"))]
    out["messages"] = len(log.messages)
    out["problem_messages"] = problems[:40]
    if log.dropouts_ms:
        out["dropouts"] = {"count": len(log.dropouts_ms), "total_ms": sum(log.dropouts_ms)}
    figures: dict[str, Any] = {}
    if log.kind.startswith("PX4"):
        battery = _first(log, ("battery_status",))
        if battery:
            for name in ("voltage_v", "current_a", "discharged_mah", "remaining"):
                if name in battery.fields:
                    figures[f"battery_{name}"] = _stats(battery.column(name))
        local = _first(log, ("vehicle_local_position",))
        if local and "z" in local.fields:
            zs = _stats(local.column("z"))
            if zs:
                figures["max_height_above_home_m"] = -zs["min"]
            if "vx" in local.fields and "vy" in local.fields:
                figures["max_horizontal_speed_m_s"] = max(math.hypot(r[local.fields.index("vx")],
                                                                     r[local.fields.index("vy")])
                                                          for r in local.rows)
        status = _first(log, ("vehicle_status",))
        if status and "nav_state" in status.fields:
            states = status.column("nav_state")
            figures["navigation_states"] = sorted(set(states))
        vibration = _first(log, ("vehicle_imu_status",))
        if vibration and "accel_vibration_metric" in vibration.fields:
            figures["accel_vibration_metric"] = _stats(vibration.column("accel_vibration_metric"))
    else:
        battery = _first(log, ("BAT", "CURR"))
        if battery:
            for name in ("Volt", "Curr", "CurrTot"):
                if name in battery.fields:
                    figures[f"battery_{name}"] = _stats(battery.column(name))
        for topic_name, column, label in (("BARO", "Alt", "baro_altitude_m"), ("CTUN", "Alt", "control_altitude_m"),
                                          ("GPS", "Spd", "gps_speed_m_s")):
            topic = _first(log, (topic_name,))
            if topic and column in topic.fields:
                figures[label] = _stats(topic.column(column))
        modes = _first(log, ("MODE",))
        if modes and "Mode" in modes.fields:
            figures["flight_modes"] = [row[modes.fields.index("Mode")] for row in modes.rows][:50]
        errors = _first(log, ("ERR",))
        if errors:
            figures["error_events"] = [dict(zip(errors.fields, row)) for row in errors.rows][:40]
        vibe = _first(log, ("VIBE",))
        if vibe:
            worst = max((max(abs(r[vibe.fields.index(a)]) for a in ("VibeX", "VibeY", "VibeZ") if a in vibe.fields)
                         for r in vibe.rows), default=0.0)
            figures["max_vibration_m_s2"] = worst
            if worst > 60:
                out["warning"] = "vibration above 60 m/s²: likely position / altitude problems (ArduPilot guidance)"
            elif worst > 30:
                out["note"] = "vibration above 30 m/s²: worth checking the mounting and the propellers"
            if "Clip0" in vibe.fields or "Clip" in vibe.fields:
                clip_name = "Clip0" if "Clip0" in vibe.fields else "Clip"
                figures["accelerometer_clipping"] = max(vibe.column(clip_name))
    points = track(log)
    if len(points) > 1:
        distance = sum(great_circle_m(a["lat"], a["lon"], b["lat"], b["lon"]) for a, b in zip(points, points[1:]))
        alts = [p["alt"] for p in points if p["alt"] is not None]
        figures["gps_track"] = {"points": len(points), "distance_m": distance,
                                "start": [points[0]["lat"], points[0]["lon"]],
                                "max_altitude_m": max(alts) if alts else None,
                                "max_distance_from_start_m": max(great_circle_m(points[0]["lat"], points[0]["lon"],
                                                                                p["lat"], p["lon"]) for p in points)}
    out["figures"] = {k: v for k, v in figures.items() if v is not None}
    if log.notes:
        out["notes"] = log.notes
    return out


def table(log: FlightLog, topic_name: str, fields: Sequence[str] | None = None, limit: int = 100_000) -> dict:
    topic = log.topics.get(topic_name)
    if topic is None:
        raise AeroError(f"no topic {topic_name!r}; topics: {', '.join(sorted(log.topics)[:60])}")
    wanted = list(fields) if fields else topic.fields
    missing = [f for f in wanted if f not in topic.fields]
    if missing:
        raise AeroError(f"unknown fields {missing}; {topic_name} has {', '.join(topic.fields[:80])}")
    if log.time_field in topic.fields and log.time_field not in wanted:
        wanted = [log.time_field] + wanted
    indexes = [topic.fields.index(f) for f in wanted]
    step = max(1, len(topic.rows) // limit)
    rows = [[row[i] for i in indexes] for row in topic.rows[::step]]
    return {"topic": topic_name, "columns": wanted, "rows": rows, "decimated_every": step,
            "stats": {f: _stats(row[k] for row in rows) for k, f in enumerate(wanted)}}
