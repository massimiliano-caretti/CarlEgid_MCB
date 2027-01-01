"""
Robot and drone logs summarised WITHOUT ROS installed (standard library only): topics, message types, counts, rates,
start / end and duration. Decoding the messages themselves (to CSV, plots) needs the free libraries named in each
summary (rosbags, mcap, pyulog, pymavlink) through run_python.

  ROS 2 bag folder (metadata.yaml)  rosbag2_bagfile_information: storage, topics, counts, duration
  ROS 2 SQLite bag (.db3)           read-only: topics table, messages per topic, first / last timestamp
  MCAP (.mcap)                      the summary section: schemas, channels, statistics (or a scan of the records)
  ROS 1 bag (.bag, format 2.0)      connection and chunk-info records of the index
  PX4 ULog (.ulg)                   header, formats, subscriptions, message counts, parameters, logged messages
  MAVLink telemetry (.tlog)         timestamped MAVLink v1 / v2 packets: message counts by id, duration, systems

The flight logs are shared with the drone side of the aeronautics work: the same readers serve both.
"""

from __future__ import annotations

import sqlite3
import struct
from pathlib import Path
from typing import Any

from engine.domains.engineering.robotics import RoboticsError

MAX_SCAN = 1024 * 1024 * 1024          # bytes scanned at most in a file without an index
MAX_TOPICS = 300


def _rates(topics: list[dict], duration: float) -> list[dict]:
    for topic in topics:
        if duration > 0 and topic.get("count"):
            topic["rate_hz"] = round(topic["count"] / duration, 3)
    return topics


# --------------------------------------------------------------------------- #
# ROS 2
# --------------------------------------------------------------------------- #

def read_bag_metadata(path: Path) -> dict:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    info = data.get("rosbag2_bagfile_information")
    if not info:
        raise RoboticsError("not a rosbag2 metadata.yaml")
    duration = (info.get("duration") or {}).get("nanoseconds", 0) / 1e9
    start = (info.get("starting_time") or {}).get("nanoseconds_since_epoch", 0) / 1e9
    topics = [{"topic": t["topic_metadata"]["name"], "type": t["topic_metadata"]["type"],
               "count": int(t.get("message_count", 0))} for t in info.get("topics_with_message_count", [])]
    return {"format": f"ROS 2 bag ({info.get('storage_identifier', '?')})", "version": info.get("version"),
            "files": info.get("relative_file_paths", []), "start_s": start, "duration_s": duration,
            "messages": int(info.get("message_count", 0)), "topics": _rates(topics, duration)[:MAX_TOPICS],
            "decode_with": "rosbags (pip install rosbags) — no ROS needed"}


def read_db3(path: Path) -> dict:
    uri = f"{path.resolve().as_uri()}?mode=ro"             # percent-encoded: "#" / "?" in a folder name
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise RoboticsError(f"cannot open the SQLite bag: {exc}") from None
    try:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"topics", "messages"} <= tables:
            raise RoboticsError("not a rosbag2 SQLite file (topics / messages tables missing)")
        rows = connection.execute(
            "SELECT t.name, t.type, t.serialization_format, COUNT(m.id), MIN(m.timestamp), MAX(m.timestamp) "
            "FROM topics t LEFT JOIN messages m ON m.topic_id = t.id GROUP BY t.id ORDER BY t.name").fetchall()
        first, last, total = connection.execute(
            "SELECT MIN(timestamp), MAX(timestamp), COUNT(*) FROM messages").fetchone()
    except sqlite3.DatabaseError as exc:
        raise RoboticsError(f"cannot read the SQLite bag: {exc}") from None
    finally:
        connection.close()
    duration = ((last or 0) - (first or 0)) / 1e9
    topics = [{"topic": name, "type": kind, "serialization": fmt, "count": count,
               "first_s": (start or 0) / 1e9, "last_s": (end or 0) / 1e9}
              for name, kind, fmt, count, start, end in rows]
    return {"format": "ROS 2 bag (sqlite3)", "messages": total, "start_s": (first or 0) / 1e9,
            "duration_s": duration, "topics": _rates(topics, duration)[:MAX_TOPICS],
            "decode_with": "rosbags (pip install rosbags) — no ROS needed",
            "check": {"method": "sum of the per-topic counts = messages", "agrees": sum(t["count"] for t in topics)
                      == total}}


# --------------------------------------------------------------------------- #
# MCAP
# --------------------------------------------------------------------------- #

MCAP_MAGIC = b"\x89MCAP0\r\n"
OP_FOOTER, OP_SCHEMA, OP_CHANNEL, OP_MESSAGE, OP_CHUNK, OP_STATISTICS = 0x02, 0x03, 0x04, 0x05, 0x06, 0x0B


class _Reader:
    def __init__(self, data: bytes, offset: int = 0):
        self.data, self.offset = data, offset

    def take(self, fmt: str) -> Any:
        values = struct.unpack_from("<" + fmt, self.data, self.offset)
        self.offset += struct.calcsize("<" + fmt)
        return values[0] if len(values) == 1 else values

    def string(self) -> str:
        length = self.take("I")
        text = self.data[self.offset:self.offset + length].decode("utf-8", "replace")
        self.offset += length
        return text

    def skip_block(self, size_fmt: str = "I") -> None:
        self.offset += self.take(size_fmt)


def _mcap_records(data: bytes, start: int, end: int):
    offset = start
    while offset + 9 <= end:
        opcode, length = struct.unpack_from("<BQ", data, offset)
        body = offset + 9
        if body + length > end:
            break
        yield opcode, body, length
        offset = body + length


def read_mcap(path: Path) -> dict:
    size = path.stat().st_size
    with path.open("rb") as handle:
        data = handle.read(min(size, MAX_SCAN))
    if not data.startswith(MCAP_MAGIC):
        raise RoboticsError("not an MCAP file (magic missing)")
    schemas: dict[int, str] = {}
    channels: dict[int, dict] = {}
    stats: dict[str, Any] = {}
    counts: dict[int, int] = {}
    truncated = size > len(data)
    summary_start = 0
    if not truncated and data.endswith(MCAP_MAGIC) and len(data) >= 8 + 29 + 8:
        footer = len(data) - 8 - 29
        opcode = data[footer]
        if opcode == OP_FOOTER:
            summary_start = struct.unpack_from("<Q", data, footer + 9)[0]
    if summary_start:
        region = _mcap_records(data, summary_start, len(data) - 8 - 29)
        source = "summary section"
    else:
        region = _mcap_records(data, len(MCAP_MAGIC), len(data))
        source = "scan of the records (no summary section)"
    times: list[int] = []
    for opcode, body, _length in region:
        reader = _Reader(data, body)
        if opcode == OP_SCHEMA:
            schema_id = reader.take("H")
            schemas[schema_id] = reader.string()
        elif opcode == OP_CHANNEL:
            channel_id, schema_id = reader.take("HH")
            topic = reader.string()
            encoding = reader.string()
            channels[channel_id] = {"topic": topic, "schema_id": schema_id, "encoding": encoding}
        elif opcode == OP_STATISTICS:
            message_count, _schemas, _channels, _attachments, _metadata, chunks = reader.take("QHIIII")
            start_time, end_time = reader.take("QQ")
            map_end = reader.offset + 4 + reader.take("I")
            while reader.offset < map_end:
                channel_id, count = reader.take("HQ")
                counts[channel_id] = count
            stats = {"messages": message_count, "chunks": chunks, "start_ns": start_time, "end_ns": end_time}
        elif opcode == OP_MESSAGE and not summary_start:
            channel_id, _sequence, log_time = reader.take("HIQ")
            counts[channel_id] = counts.get(channel_id, 0) + 1
            times.append(log_time)
        elif opcode == OP_CHUNK and not summary_start:
            stats["compressed_chunks"] = stats.get("compressed_chunks", 0) + 1
    if not stats and times:
        stats = {"messages": len(times), "start_ns": min(times), "end_ns": max(times)}
    duration = (stats.get("end_ns", 0) - stats.get("start_ns", 0)) / 1e9 if stats else 0.0
    topics = [{"topic": c["topic"], "type": schemas.get(c["schema_id"], ""), "encoding": c["encoding"],
               "count": counts.get(cid, 0)} for cid, c in sorted(channels.items())]
    result = {"format": "MCAP", "source": source, "messages": stats.get("messages"), "duration_s": duration,
              "start_s": stats.get("start_ns", 0) / 1e9, "topics": _rates(topics, duration)[:MAX_TOPICS],
              "decode_with": "mcap / mcap-ros2-support (pip) or rosbags — no ROS needed"}
    if stats.get("compressed_chunks"):
        result["note"] = ("messages are inside compressed chunks and there is no summary section: counts need the "
                          "mcap library (mcap info)")
    if truncated:
        result["note"] = f"only the first {MAX_SCAN // 2**20} MiB were scanned"
    return result


# --------------------------------------------------------------------------- #
# ROS 1 bag 2.0
# --------------------------------------------------------------------------- #

def _ros1_header(data: bytes, offset: int) -> tuple[dict[str, bytes], int]:
    length = struct.unpack_from("<I", data, offset)[0]
    fields: dict[str, bytes] = {}
    position, end = offset + 4, offset + 4 + length
    while position < end:
        size = struct.unpack_from("<I", data, position)[0]
        name, _, value = data[position + 4:position + 4 + size].partition(b"=")
        fields[name.decode("ascii", "replace")] = value
        position += 4 + size
    return fields, end


def read_ros1_bag(path: Path) -> dict:
    with path.open("rb") as handle:
        data = handle.read(MAX_SCAN)
    if not data.startswith(b"#ROSBAG V2.0\n"):
        raise RoboticsError("not a ROS 1 bag (version 2.0 header missing)")
    header, end = _ros1_header(data, 13)
    if header.get("op") != b"\x03":
        raise RoboticsError("the bag header record is missing")
    index_pos = struct.unpack("<Q", header["index_pos"])[0]
    if not index_pos or index_pos >= len(data):
        raise RoboticsError("the bag has no index (not closed properly): reindex it with rosbags or rosbag reindex")
    connections: dict[int, dict] = {}
    counts: dict[int, int] = {}
    start, finish = None, None
    offset = index_pos
    while offset + 8 < len(data):
        fields, data_start = _ros1_header(data, offset)
        data_len = struct.unpack_from("<I", data, data_start)[0]
        body = data_start + 4
        op = fields.get("op")
        if op == b"\x07":
            conn = struct.unpack("<I", fields["conn"])[0]
            details = _ros1_fields(data[body:body + data_len])
            connections[conn] = {"topic": fields.get("topic", b"").decode("utf-8", "replace"),
                                 "type": details.get("type", b"").decode("utf-8", "replace")}
        elif op == b"\x06":
            t0 = struct.unpack("<II", fields["start_time"])
            t1 = struct.unpack("<II", fields["end_time"])
            t0s, t1s = t0[0] + t0[1] / 1e9, t1[0] + t1[1] / 1e9
            start = t0s if start is None else min(start, t0s)
            finish = t1s if finish is None else max(finish, t1s)
            for k in range(struct.unpack("<I", fields["count"])[0]):
                conn, count = struct.unpack_from("<II", data, body + 8 * k)
                counts[conn] = counts.get(conn, 0) + count
        offset = body + data_len
    duration = (finish - start) if start is not None else 0.0
    topics = [{"topic": c["topic"], "type": c["type"], "count": counts.get(cid, 0)}
              for cid, c in sorted(connections.items())]
    return {"format": "ROS 1 bag (2.0)", "messages": sum(counts.values()), "start_s": start or 0.0,
            "duration_s": duration, "chunks": struct.unpack("<I", header.get("chunk_count", b"\0\0\0\0"))[0],
            "topics": _rates(topics, duration)[:MAX_TOPICS],
            "decode_with": "rosbags (pip install rosbags) — reads ROS 1 bags without ROS, converts to ROS 2"}


def _ros1_fields(block: bytes) -> dict[str, bytes]:
    fields: dict[str, bytes] = {}
    position = 0
    while position + 4 <= len(block):
        size = struct.unpack_from("<I", block, position)[0]
        name, _, value = block[position + 4:position + 4 + size].partition(b"=")
        fields[name.decode("ascii", "replace")] = value
        position += 4 + size
    return fields


# --------------------------------------------------------------------------- #
# PX4 ULog
# --------------------------------------------------------------------------- #

ULOG_MAGIC = b"ULog\x01\x12\x35"
ULOG_TYPES = {"int8_t": "b", "uint8_t": "B", "int16_t": "h", "uint16_t": "H", "int32_t": "i", "uint32_t": "I",
              "int64_t": "q", "uint64_t": "Q", "float": "f", "double": "d", "bool": "?", "char": "c"}
LOG_LEVELS = {ord("0"): "EMERGENCY", ord("1"): "ALERT", ord("2"): "CRITICAL", ord("3"): "ERROR",
              ord("4"): "WARNING", ord("5"): "NOTICE", ord("6"): "INFO", ord("7"): "DEBUG"}


def _ulog_value(kind: str, raw: bytes) -> Any:
    base = kind.split("[")[0]
    if "[" in kind:
        if base == "char":
            return raw.split(b"\0")[0].decode("utf-8", "replace")
        return f"<{kind}>"
    code = ULOG_TYPES.get(base)
    if not code or struct.calcsize("<" + code) != len(raw):
        return f"<{kind}>"
    value = struct.unpack("<" + code, raw)[0]
    return value.decode("ascii", "replace") if isinstance(value, bytes) else value


def read_ulog(path: Path) -> dict:
    with path.open("rb") as handle:
        data = handle.read(MAX_SCAN)
    if not data.startswith(ULOG_MAGIC):
        raise RoboticsError("not a PX4 ULog file (magic missing)")
    version = data[7]
    start_us = struct.unpack_from("<Q", data, 8)[0]
    offset = 16
    formats: set[str] = set()
    subscriptions: dict[int, dict] = {}
    info: dict[str, Any] = {}
    params: dict[str, Any] = {}
    changed_params = 0
    logged: list[dict] = []
    first_us, last_us = None, None
    dropouts = 0
    while offset + 3 <= len(data):
        size, kind = struct.unpack_from("<HB", data, offset)
        body = data[offset + 3:offset + 3 + size]
        if len(body) < size:
            break
        tag = chr(kind)
        if tag == "F":
            formats.add(body.split(b":")[0].decode("ascii", "replace"))
        elif tag in ("I", "M"):
            start = 1 if tag == "I" else 2
            key_len = body[start - 1]
            key = body[start:start + key_len].decode("ascii", "replace")
            kind_name, _, name = key.partition(" ")
            if tag == "I" and len(info) < 60:
                info[name] = _ulog_value(kind_name, body[start + key_len:])
        elif tag == "P":
            key_len = body[0]
            key = body[1:1 + key_len].decode("ascii", "replace")
            kind_name, _, name = key.partition(" ")
            if name in params:
                changed_params += 1
            params[name] = _ulog_value(kind_name, body[1 + key_len:])
        elif tag == "A":
            multi_id, msg_id = struct.unpack_from("<BH", body, 0)
            subscriptions[msg_id] = {"topic": body[3:].decode("ascii", "replace"), "instance": multi_id, "count": 0}
        elif tag == "D" and size >= 10:
            msg_id, stamp = struct.unpack_from("<HQ", body, 0)
            if msg_id in subscriptions:
                subscriptions[msg_id]["count"] += 1
            if 0 < stamp < 2 ** 62:
                first_us = stamp if first_us is None else min(first_us, stamp)
                last_us = stamp if last_us is None else max(last_us, stamp)
        elif tag in ("L", "C") and len(logged) < 200:
            level = body[0]
            text_start = 9 if tag == "L" else 11
            stamp = struct.unpack_from("<Q", body, 1 if tag == "L" else 3)[0]
            logged.append({"level": LOG_LEVELS.get(level, str(level)), "t_s": stamp / 1e6,
                           "text": body[text_start:].decode("utf-8", "replace")})
        elif tag == "O":
            dropouts += 1
        offset += 3 + size
    duration = ((last_us or 0) - (first_us or 0)) / 1e6
    topics = [{"topic": s["topic"] + (f"[{s['instance']}]" if s["instance"] else ""), "count": s["count"]}
              for s in subscriptions.values()]
    problems = [m for m in logged if m["level"] in ("EMERGENCY", "ALERT", "CRITICAL", "ERROR", "WARNING")]
    return {"format": "PX4 ULog", "version": version, "start_us": start_us, "duration_s": duration,
            "system": {k: info[k] for k in ("sys_name", "ver_hw", "ver_sw", "sys_os_name", "sys_uuid",
                                               "sys_toolchain") if k in info},
            "formats": len(formats), "topics": sorted(_rates(topics, duration), key=lambda t: -t["count"])[:MAX_TOPICS],
            "parameters": len(params), "parameters_changed_in_flight": changed_params,
            "selected_parameters": {k: params[k] for k in sorted(params) if k.startswith(
                ("MPC_XY_VEL_MAX", "MPC_Z_VEL_MAX", "MIS_", "RTL_", "GF_", "COM_", "BAT_"))} if params else {},
            "logged_messages": logged[:60], "warnings_and_errors": problems[:40], "dropouts": dropouts,
            "decode_with": "pyulog (pip install pyulog: ulog2csv, ulog_info) or PlotJuggler / Flight Review"}


# --------------------------------------------------------------------------- #
# MAVLink telemetry log
# --------------------------------------------------------------------------- #

MAVLINK_NAMES = {0: "HEARTBEAT", 1: "SYS_STATUS", 2: "SYSTEM_TIME", 4: "PING", 22: "PARAM_VALUE",
                 24: "GPS_RAW_INT", 27: "RAW_IMU", 29: "SCALED_PRESSURE", 30: "ATTITUDE", 32: "LOCAL_POSITION_NED",
                 33: "GLOBAL_POSITION_INT", 35: "RC_CHANNELS_RAW", 36: "SERVO_OUTPUT_RAW", 39: "MISSION_ITEM",
                 42: "MISSION_CURRENT", 44: "MISSION_COUNT", 46: "MISSION_ITEM_REACHED", 62: "NAV_CONTROLLER_OUTPUT",
                 65: "RC_CHANNELS", 73: "MISSION_ITEM_INT", 74: "VFR_HUD", 76: "COMMAND_LONG", 77: "COMMAND_ACK",
                 87: "POSITION_TARGET_GLOBAL_INT", 105: "HIGHRES_IMU", 111: "TIMESYNC", 125: "POWER_STATUS",
                 147: "BATTERY_STATUS", 148: "AUTOPILOT_VERSION", 230: "ESTIMATOR_STATUS", 241: "VIBRATION",
                 242: "HOME_POSITION", 245: "EXTENDED_SYS_STATE", 253: "STATUSTEXT"}


def read_tlog(path: Path) -> dict:
    with path.open("rb") as handle:
        data = handle.read(MAX_SCAN)
    offset = 0
    counts: dict[int, int] = {}
    systems: set[int] = set()
    first, last = None, None
    versions = {1: 0, 2: 0}
    skipped = 0
    while offset + 8 + 8 <= len(data):
        magic = data[offset + 8]
        if magic == 0xFE:
            length = data[offset + 9]
            sysid, msgid = data[offset + 11], data[offset + 13]
            total = 8 + 6 + length + 2
            versions[1] += 1
        elif magic == 0xFD:
            length, incompat = data[offset + 9], data[offset + 10]
            sysid = data[offset + 13]
            msgid = data[offset + 15] | data[offset + 16] << 8 | data[offset + 17] << 16
            total = 8 + 10 + length + 2 + (13 if incompat & 1 else 0)
            versions[2] += 1
        else:
            offset += 1                                 # resynchronise on the next packet
            skipped += 1
            continue
        stamp = struct.unpack_from(">Q", data, offset)[0] / 1e6
        if 0 < stamp < 1e10:
            first = stamp if first is None else min(first, stamp)
            last = stamp if last is None else max(last, stamp)
        counts[msgid] = counts.get(msgid, 0) + 1
        systems.add(sysid)
        offset += total
    if not counts:
        raise RoboticsError("no MAVLink packets found (not a .tlog telemetry log)")
    duration = (last - first) if first is not None else 0.0
    messages = [{"id": k, "name": MAVLINK_NAMES.get(k, ""), "count": v} for k, v in
                sorted(counts.items(), key=lambda kv: -kv[1])]
    return {"format": "MAVLink telemetry log", "packets": sum(counts.values()), "mavlink_v1": versions[1],
            "mavlink_v2": versions[2], "systems": sorted(systems), "start_s": first, "duration_s": duration,
            "messages": _rates(messages, duration)[:MAX_TOPICS], "bytes_skipped": skipped,
            "decode_with": "pymavlink (pip install pymavlink: mavlogdump.py) or MAVExplorer"}


def read_log(path: Path) -> dict:
    if path.is_dir():
        meta = path / "metadata.yaml"
        if not meta.exists():
            raise RoboticsError("a bag folder has a metadata.yaml")
        return read_bag_metadata(meta)
    suffix = path.suffix.lower()
    if path.name == "metadata.yaml":
        return read_bag_metadata(path)
    readers = {".db3": read_db3, ".mcap": read_mcap, ".bag": read_ros1_bag, ".ulg": read_ulog, ".tlog": read_tlog}
    if suffix not in readers:
        raise RoboticsError("logs: rosbag2 folder / metadata.yaml, .db3, .mcap, .bag, .ulg, .tlog")
    return readers[suffix](path)
