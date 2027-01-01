"""
OBD-II parameters (SAE J1979 mode 01 / 02): the bytes of an answer decoded by the standard's formulas, with the
TYPICAL range of a healthy, warm petrol or diesel engine at idle / cruise (a guide for spotting anomalies, not the
manufacturer's specification: the answer says so), and the readiness monitors of PID 01.

Each PID: (name, label, unit, number of data bytes, decoder, typical range or None).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Sequence

from engine.domains.engineering.vehicles import VehicleError


@dataclass(frozen=True)
class Pid:
    pid: int
    name: str
    label: str
    unit: str
    size: int
    decode: Callable[[Sequence[int]], float]
    typical: tuple[float, float] | None = None
    note: str = ""


def _u16(d: Sequence[int]) -> int:
    return 256 * d[0] + d[1]


def _o2(pid: int, bank: int, sensor: int) -> Pid:
    return Pid(pid, f"o2_b{bank}s{sensor}_voltage", f"O2 sensor voltage bank {bank} sensor {sensor}", "V", 2,
               lambda d: d[0] / 200, (0.1, 0.9) if sensor == 1 else (0.45, 0.9),
               "upstream (sensor 1) switches between ~0.1 and ~0.9 V several times a second in closed loop; "
               "downstream (sensor 2) stays steady near 0.6-0.7 V when the catalyst works" if sensor <= 2 else "")


PIDS: dict[int, Pid] = {p.pid: p for p in (
    Pid(0x04, "engine_load", "Calculated engine load", "%", 1, lambda d: d[0] * 100 / 255, (15, 40),
        "idle; higher under load"),
    Pid(0x05, "coolant_temp", "Engine coolant temperature", "°C", 1, lambda d: d[0] - 40, (80, 105),
        "warm engine; below ~75 °C after a long drive suggests a thermostat stuck open"),
    Pid(0x06, "stft_b1", "Short term fuel trim bank 1", "%", 1, lambda d: (d[0] - 128) * 100 / 128, (-10, 10)),
    Pid(0x07, "ltft_b1", "Long term fuel trim bank 1", "%", 1, lambda d: (d[0] - 128) * 100 / 128, (-10, 10),
        "short + long beyond ±10 % (worse beyond ±25 %) means the ECU corrects a lean (+) or rich (-) mixture"),
    Pid(0x08, "stft_b2", "Short term fuel trim bank 2", "%", 1, lambda d: (d[0] - 128) * 100 / 128, (-10, 10)),
    Pid(0x09, "ltft_b2", "Long term fuel trim bank 2", "%", 1, lambda d: (d[0] - 128) * 100 / 128, (-10, 10)),
    Pid(0x0A, "fuel_pressure", "Fuel pressure (gauge)", "kPa", 1, lambda d: d[0] * 3, None),
    Pid(0x0B, "intake_pressure", "Intake manifold absolute pressure", "kPa", 1, lambda d: d[0], (25, 45),
        "petrol engine at idle; near the barometric pressure with the throttle wide open or on turbo diesels"),
    Pid(0x0C, "rpm", "Engine speed", "rpm", 2, lambda d: _u16(d) / 4, (600, 1000), "idle, warm engine"),
    Pid(0x0D, "speed", "Vehicle speed", "km/h", 1, lambda d: d[0], None),
    Pid(0x0E, "timing_advance", "Timing advance", "° before TDC", 1, lambda d: d[0] / 2 - 64, (5, 20), "idle"),
    Pid(0x0F, "intake_temp", "Intake air temperature", "°C", 1, lambda d: d[0] - 40, None,
        "a few degrees above the outside air when driving"),
    Pid(0x10, "maf", "Mass air flow", "g/s", 2, lambda d: _u16(d) / 100, None,
        "at idle roughly 0.8-1.2 g/s per litre of displacement on a petrol engine"),
    Pid(0x11, "throttle", "Throttle position", "%", 1, lambda d: d[0] * 100 / 255, None),
    _o2(0x14, 1, 1), _o2(0x15, 1, 2), _o2(0x16, 1, 3), _o2(0x17, 1, 4),
    _o2(0x18, 2, 1), _o2(0x19, 2, 2), _o2(0x1A, 2, 3), _o2(0x1B, 2, 4),
    Pid(0x1F, "run_time", "Run time since engine start", "s", 2, _u16, None),
    Pid(0x21, "distance_with_mil", "Distance travelled with the MIL on", "km", 2, _u16, (0, 0)),
    Pid(0x2C, "commanded_egr", "Commanded EGR", "%", 1, lambda d: d[0] * 100 / 255, None),
    Pid(0x2E, "evap_purge", "Commanded evaporative purge", "%", 1, lambda d: d[0] * 100 / 255, None),
    Pid(0x2F, "fuel_level", "Fuel tank level", "%", 1, lambda d: d[0] * 100 / 255, None),
    Pid(0x30, "warmups_since_clear", "Warm-ups since codes cleared", "count", 1, lambda d: d[0], None),
    Pid(0x31, "distance_since_clear", "Distance since codes cleared", "km", 2, _u16, None,
        "a small value right before an inspection shows the codes were cleared recently"),
    Pid(0x33, "barometric", "Barometric pressure", "kPa", 1, lambda d: d[0], (80, 105)),
    Pid(0x3C, "catalyst_temp_b1s1", "Catalyst temperature bank 1 sensor 1", "°C", 2, lambda d: _u16(d) / 10 - 40,
        (300, 800)),
    Pid(0x42, "module_voltage", "Control module voltage", "V", 2, lambda d: _u16(d) / 1000, (13.2, 14.8),
        "engine running (the alternator charges); 12.2-12.8 V with the engine off"),
    Pid(0x43, "absolute_load", "Absolute load", "%", 2, lambda d: _u16(d) * 100 / 255, None),
    Pid(0x44, "commanded_lambda", "Commanded air-fuel equivalence ratio", "lambda", 2, lambda d: _u16(d) * 2 / 65536,
        None),
    Pid(0x45, "relative_throttle", "Relative throttle position", "%", 1, lambda d: d[0] * 100 / 255, None),
    Pid(0x46, "ambient_temp", "Ambient air temperature", "°C", 1, lambda d: d[0] - 40, None),
    Pid(0x49, "pedal_d", "Accelerator pedal position D", "%", 1, lambda d: d[0] * 100 / 255, None),
    Pid(0x4D, "time_with_mil", "Time run with the MIL on", "min", 2, _u16, (0, 0)),
    Pid(0x4E, "time_since_clear", "Time since codes cleared", "min", 2, _u16, None),
    Pid(0x5A, "relative_pedal", "Relative accelerator pedal position", "%", 1, lambda d: d[0] * 100 / 255, None),
    Pid(0x5B, "hybrid_battery_life", "Hybrid battery pack remaining life", "%", 1, lambda d: d[0] * 100 / 255, None),
    Pid(0x5C, "oil_temp", "Engine oil temperature", "°C", 1, lambda d: d[0] - 40, (90, 120), "warm engine"),
    Pid(0x5E, "fuel_rate", "Engine fuel rate", "L/h", 2, lambda d: _u16(d) / 20, None),
)}

BY_NAME = {p.name: p for p in PIDS.values()}
# what a "live" read samples when the user names nothing (the classic health check)
DEFAULT_LIVE = ("rpm", "coolant_temp", "stft_b1", "ltft_b1", "o2_b1s1_voltage", "o2_b1s2_voltage", "maf",
                "intake_pressure", "module_voltage", "engine_load", "speed", "intake_temp")
FREEZE_FRAME = ("engine_load", "coolant_temp", "stft_b1", "ltft_b1", "intake_pressure", "rpm", "speed",
                "timing_advance", "intake_temp", "maf", "throttle", "module_voltage")


def lookup(name_or_pid: str | int) -> Pid:
    if isinstance(name_or_pid, int):
        if name_or_pid in PIDS:
            return PIDS[name_or_pid]
    else:
        text = str(name_or_pid).strip().lower()
        if text in BY_NAME:
            return BY_NAME[text]
        text = text.removeprefix("0x")
        if len(text) == 4 and text.startswith("01"):              # "010C": mode 01, PID 0C
            text = text[2:]
        if re.fullmatch(r"[0-9a-f]{2}", text) and int(text, 16) in PIDS:
            return PIDS[int(text, 16)]
    raise VehicleError(f"unknown parameter {name_or_pid!r}: one of {', '.join(sorted(BY_NAME))}")


def decode(pid: int, data: Sequence[int]) -> dict:
    """{name, label, value, unit, typical, outside} from the data bytes of one PID."""
    spec = PIDS.get(pid)
    if spec is None:
        raise VehicleError(f"PID {pid:02X} is not decoded by CarlEgid")
    if len(data) < spec.size:
        raise VehicleError(f"PID {pid:02X} needs {spec.size} data bytes, got {len(data)}")
    value = round(float(spec.decode(list(data[:spec.size]))), 3)
    out = {"name": spec.name, "label": spec.label, "value": value, "unit": spec.unit}
    if spec.typical is not None:
        out["typical"] = list(spec.typical)
        out["outside_typical"] = not (spec.typical[0] <= value <= spec.typical[1])
    if spec.note:
        out["note"] = spec.note
    return out


def supported(bitmask: Sequence[int], base: int) -> list[int]:
    """PIDs announced by a "supported PIDs" answer (PID 00 / 20 / 40...): 4 bytes, bit 7 of byte 0 = base + 1."""
    out = []
    for index, byte in enumerate(bitmask[:4]):
        for bit in range(8):
            if byte & (0x80 >> bit):
                out.append(base + index * 8 + bit + 1)
    return out


SPARK_MONITORS = ("catalyst", "heated catalyst", "evaporative system", "secondary air system",
                  "A/C refrigerant (obsolete)", "oxygen sensor", "oxygen sensor heater", "EGR / VVT system")
COMPRESSION_MONITORS = ("NMHC catalyst", "NOx / SCR aftertreatment", "reserved", "boost pressure", "reserved",
                        "exhaust gas sensor", "particulate filter", "EGR / VVT system")
CONTINUOUS = ("misfire", "fuel system", "comprehensive components")


def readiness(data: Sequence[int]) -> dict:
    """
    PID 01 (monitor status since the codes were cleared): MIL, number of stored codes, engine type, and each
    supported monitor complete or not. Incomplete monitors after a battery change or a clear: drive cycles are needed
    before an emissions inspection (in Italy the revisione reads the MIL and the OBD state).
    """
    if len(data) < 4:
        raise VehicleError("PID 01 needs 4 data bytes")
    a, b, c, d = (int(x) for x in data[:4])
    compression = bool(b & 0x08)
    monitors = []
    for bit, name in enumerate(CONTINUOUS):
        if b & (1 << bit):
            monitors.append({"monitor": name, "complete": not b & (1 << (bit + 4)), "continuous": True})
    names = COMPRESSION_MONITORS if compression else SPARK_MONITORS
    for bit, name in enumerate(names):
        if c & (1 << bit) and name != "reserved":
            monitors.append({"monitor": name, "complete": not d & (1 << bit), "continuous": False})
    incomplete = [m["monitor"] for m in monitors if not m["complete"]]
    return {"mil_on": bool(a & 0x80), "stored_codes": a & 0x7F,
            "engine": "compression (diesel)" if compression else "spark (petrol / LPG / CNG)",
            "monitors": monitors, "incomplete": incomplete, "ready": not incomplete}
