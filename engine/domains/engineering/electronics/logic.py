"""
Logic captures and protocol decoding, offline:

  read_vcd   Value Change Dump (.vcd: sigrok / PulseView exports, Verilog simulators): 1-bit signals as transitions
  read_sr    sigrok session files (.sr: a zip with "metadata" and "logic-1-N" sample chunks) -> transitions
  decode_uart / decode_i2c / decode_spi
             the bytes on the wire, from the transitions (UART 8N1 with the baud rate given or measured from the
             shortest pulse; I2C start / address / R/W / ACK / data / stop; SPI modes 0-3 with optional chip select)

A capture is {"channels": {name: [(time_s, level), ...]}, "duration_s", "samplerate"}: each list starts with the
level at time 0 and holds only the changes. sigrok-cli (when installed) decodes many more protocols; these built-in
decoders cover the three every Arduino project uses.
"""

from __future__ import annotations

import bisect
import configparser
import re
import zipfile
from pathlib import Path

import numpy as np

from engine.domains.engineering.electronics import ElectronicsError
from engine.domains.engineering.electronics.values import parse_value
from engine.formats.common.budget import check_size

MAX_CAPTURE_BYTES = 256 * 1024 * 1024
MAX_EVENTS = 2000
TIMESCALE = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}
STANDARD_BAUDS = (300, 1200, 2400, 4800, 9600, 14400, 19200, 31250, 38400, 57600, 74880, 115200, 230400, 250000,
                  460800, 500000, 921600, 1000000, 2000000)


def read_vcd(path: Path) -> dict:
    check_size(path, MAX_CAPTURE_BYTES, ElectronicsError, "capture too large (over 256 MB)")
    text = path.read_text(encoding="utf-8", errors="replace")
    scale = 1e-9
    match = re.search(r"\$timescale\s+(\d+)\s*([munpf]?s)\s+\$end", text)
    if match:
        scale = int(match.group(1)) * TIMESCALE[match.group(2)]
    names: dict[str, str] = {}
    for ident, name in re.findall(r"\$var\s+\w+\s+1\s+(\S+)\s+(\S+)(?:\s+\[\d+\])?\s+\$end", text):
        names[ident] = name
    if not names:
        raise ElectronicsError(f"{path.name}: no 1-bit signals in the VCD")
    body = text.split("$enddefinitions", 1)[-1]
    body = body.split("$end", 1)[1] if "$end" in body else body
    channels: dict[str, list] = {name: [] for name in names.values()}
    now = 0.0
    for token in body.split():
        if token.startswith("#"):
            try:
                now = int(token[1:]) * scale
            except ValueError:
                continue
        elif token[0] in "01xXzZ" and token[1:] in names:
            level = 1 if token[0] == "1" else 0
            series = channels[names[token[1:]]]
            if not series or series[-1][1] != level:
                series.append((now, level))
    for series in channels.values():
        if series and series[0][0] > 0:
            series.insert(0, (0.0, series[0][1]))
    duration = max((s[-1][0] for s in channels.values() if s), default=0.0)
    return {"format": "VCD", "channels": channels, "duration_s": duration, "samplerate": 1 / scale}


def read_sr(path: Path) -> dict:
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ElectronicsError(f"{path.name} is not a sigrok session (.sr is a zip)") from exc
    with archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_CAPTURE_BYTES:
            raise ElectronicsError("capture too large (over 256 MB)")
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(archive.read("metadata").decode("utf-8", "replace"))
        device = next((s for s in parser.sections() if s.startswith("device")), None)
        if device is None:
            raise ElectronicsError("sigrok metadata without a device section")
        section = parser[device]
        rate = parse_value(section.get("samplerate", "1 MHz").replace("Hz", "").strip())
        unit = int(section.get("unitsize", "1"))
        probes = {int(k[5:]): v for k, v in section.items() if k.startswith("probe") and k[5:].isdigit()}
        prefix = section.get("capturefile", "logic-1")
        chunks = sorted((n for n in archive.namelist() if n == prefix or n.startswith(prefix + "-")),
                        key=lambda n: int(n.rsplit("-", 1)[-1]) if n != prefix else 0)
        pieces, total = [], 0
        for name in chunks:                                  # declared sizes can lie: every read is capped
            with archive.open(name) as member:
                piece = member.read(MAX_CAPTURE_BYTES + 1 - total)
            total += len(piece)
            if total > MAX_CAPTURE_BYTES:
                raise ElectronicsError("capture too large (over 256 MB)")
            pieces.append(piece)
        data = b"".join(pieces)
    if not 1 <= unit <= 8:
        raise ElectronicsError(f"sigrok unitsize {unit}: 1 to 8 bytes per sample are read")
    samples = len(data) // unit
    # samples as little-endian integers (padded to 8 bytes), every probe's transitions found with numpy
    raw = np.frombuffer(data[:samples * unit], dtype=np.uint8).reshape(samples, unit)
    words = np.zeros((samples, 8), dtype=np.uint8)
    words[:, :unit] = raw
    values = words.view("<u8").ravel()
    channels: dict[str, list] = {}
    for bit, name in probes.items():
        levels = ((values >> np.uint64(bit - 1)) & np.uint64(1)).astype(np.int8)
        if not levels.size:
            channels[name] = []
            continue
        changes = np.flatnonzero(np.diff(levels)) + 1
        indices = np.concatenate([[0], changes])
        channels[name] = [(int(i) / rate, int(levels[i])) for i in indices]
    return {"format": "sigrok session", "channels": channels, "duration_s": samples / rate, "samplerate": rate}


def read_capture(path: Path) -> dict:
    suffix = path.suffix.lower()
    if suffix == ".vcd":
        return read_vcd(path)
    if suffix == ".sr":
        return read_sr(path)
    raise ElectronicsError("captures: .vcd or .sr (other formats: export them from PulseView as VCD)")


def summary(capture: dict) -> dict:
    rows = {}
    for name, series in capture["channels"].items():
        edges = max(len(series) - 1, 0)
        widths = [b[0] - a[0] for a, b in zip(series, series[1:])]
        rows[name] = {"transitions": edges, "first_level": series[0][1] if series else None,
                      "shortest_pulse_s": min(widths) if widths else None}
    return {"format": capture["format"], "duration_s": capture["duration_s"], "samplerate_hz": capture["samplerate"],
            "channels": rows}


def _channel(capture: dict, name: str) -> list:
    if not name:
        raise ElectronicsError("which channel? " + ", ".join(capture["channels"]))
    for key, series in capture["channels"].items():
        if key.lower() == str(name).lower():
            if not series:
                raise ElectronicsError(f"channel {name} has no data")
            return series
    raise ElectronicsError(f"no channel {name!r}: " + ", ".join(capture["channels"]))


def _level_at(series: list, times: list, t: float) -> int:
    index = bisect.bisect_right(times, t) - 1
    return series[max(index, 0)][1]


def decode_uart(capture: dict, rx: str, baud: float | None = None, bits: int = 8, parity: str = "none",
                inverted: bool = False) -> dict:
    series = _channel(capture, rx)
    times = [t for t, _ in series]
    measured = None
    widths = [b[0] - a[0] for a, b in zip(series, series[1:]) if b[0] > a[0]]
    if widths:
        measured = 1 / min(widths)
    if not baud:
        if measured is None:
            raise ElectronicsError("no transitions: the baud rate cannot be measured")
        baud = min(STANDARD_BAUDS, key=lambda b: abs(b - measured) / b)
    bit = 1 / baud
    idle = 0 if inverted else 1
    frames, errors = [], 0
    t = 0.0
    end = capture["duration_s"]
    starts = [s for s, level in series if level != idle]
    position = 0
    while position < len(starts) and len(frames) < MAX_EVENTS:
        t = starts[position]
        value = 0
        for i in range(bits):
            level = _level_at(series, times, t + bit * (1.5 + i))
            level = 1 - level if inverted else level
            value |= level << i
        stop_time = t + bit * (1.5 + bits + (0 if parity == "none" else 1))
        if stop_time > end + bit:
            break
        stop = _level_at(series, times, stop_time)
        ok = (stop if not inverted else 1 - stop) == 1
        errors += 0 if ok else 1
        frames.append({"time_s": round(t, 9), "byte": value, "char": chr(value) if 32 <= value < 127 else "",
                       "framing_error": not ok})
        next_free = stop_time + bit * 0.5
        position = bisect.bisect_left(starts, next_free, lo=position + 1)
    text = "".join(f["char"] or ("\n" if f["byte"] == 10 else "") for f in frames)
    return {"protocol": "UART", "baud": baud, "measured_baud_from_shortest_pulse": round(measured) if measured else None,
            "frames": frames[:400], "count": len(frames), "framing_errors": errors, "text": text[:4000]}


def decode_i2c(capture: dict, sda: str, scl: str) -> dict:
    d, c = _channel(capture, sda), _channel(capture, scl)
    events = sorted([(t, "sda", v) for t, v in d[1:]] + [(t, "scl", v) for t, v in c[1:]],
                    key=lambda e: (e[0], e[1] == "sda"))
    level = {"sda": d[0][1], "scl": c[0][1]}
    transactions: list[dict] = []
    current: dict | None = None
    bits: list[int] = []
    for t, line, value in events:
        before = level[line]
        level[line] = value
        if line == "sda" and level["scl"] == 1 and before != value:
            if value == 0:                                    # START (or repeated start)
                if current is not None and current["bytes"]:
                    current["repeated_start_follows"] = True
                    transactions.append(current)
                current = {"time_s": round(t, 9), "address": None, "read": None, "bytes": [], "acks": []}
                bits = []
            elif current is not None:                          # STOP
                transactions.append(current)
                current = None
            continue
        if line == "scl" and value == 1 and before == 0 and current is not None:
            bits.append(level["sda"])
            if len(bits) == 9:
                byte = int("".join(map(str, bits[:8])), 2)
                ack = bits[8] == 0
                if current["address"] is None:
                    current["address"] = f"0x{byte >> 1:02x}"
                    current["read"] = bool(byte & 1)
                    current["address_ack"] = ack
                else:
                    current["bytes"].append(f"0x{byte:02x}")
                    current["acks"].append(ack)
                bits = []
        if len(transactions) >= MAX_EVENTS:
            break
    if current is not None:
        current["unfinished"] = True
        transactions.append(current)
    addresses = sorted({t["address"] for t in transactions if t["address"]})
    nacked = sorted({t["address"] for t in transactions if t.get("address_ack") is False})
    return {"protocol": "I2C", "transactions": transactions[:300], "count": len(transactions),
            "addresses": addresses, "not_acknowledged": nacked,
            "hint": "an address without ACK means no device answered there: check wiring, pull-ups, the address"
            if nacked else ""}


def decode_spi(capture: dict, sck: str, mosi: str = "", miso: str = "", cs: str = "", mode: int = 0) -> dict:
    clock = _channel(capture, sck)
    lines = {name: _channel(capture, name) for name in (mosi, miso) if name}
    times = {name: [t for t, _ in series] for name, series in lines.items()}
    select = _channel(capture, cs) if cs else None
    select_times = [t for t, _ in select] if select else []
    cpol, cpha = mode >> 1, mode & 1
    sample_rising = (cpol == 0 and cpha == 0) or (cpol == 1 and cpha == 1)
    edges = [t for (t, v), (_pt, pv) in zip(clock[1:], clock) if (v == 1 if sample_rising else v == 0) and v != pv]
    words = {name: [] for name in lines}
    buffers = {name: [] for name in lines}
    last_selected = None
    for t in edges:
        if select is not None:
            active = _level_at(select, select_times, t) == 0
            if not active:
                buffers = {name: [] for name in lines}
                continue
            frame = bisect.bisect_right(select_times, t)
            if frame != last_selected:
                buffers = {name: [] for name in lines}
                last_selected = frame
        for name, series in lines.items():
            buffers[name].append(_level_at(series, times[name], t))
            if len(buffers[name]) == 8:
                words[name].append(f"0x{int(''.join(map(str, buffers[name])), 2):02x}")
                buffers[name] = []
        if sum(len(w) for w in words.values()) > MAX_EVENTS:
            break
    return {"protocol": "SPI", "mode": mode, "clock_edges": len(edges),
            "bytes": {name: values[:1000] for name, values in words.items()},
            "count": {name: len(values) for name, values in words.items()}}
