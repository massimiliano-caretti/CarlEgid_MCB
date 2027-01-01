"""
hardware_sensors: temperatures of the computer (CPU, GPU, disks, motherboard) and the load of the NVIDIA GPUs.

It runs in the engine, not in the run_shell sandbox: the sandbox hides the GPU devices (nvidia-smi fails there) and
the model often guesses wrong sensor paths. Sources (free, already installed with the system or the driver):

  Linux    /sys/class/hwmon (coretemp, k10temp, amdgpu, nvme, acpitz...), /sys/class/thermal as a fallback
  NVIDIA   nvidia-smi (Linux and Windows: comes with the driver)
  Windows  WMI MSAcpi_ThermalZoneTemperature (often needs administrator rights; LibreHardwareMonitor otherwise)
  macOS    no unprivileged temperature sensor: only the thermal throttling state (pmset -g therm)

Only reads: nothing is changed. The readings themselves live in engine/core/platform/sensors.py (shared with the
self's body); this module formats them for the model.
"""

from __future__ import annotations

import re
import shutil
import sys

from engine.core.platform.sensors import (hwmon_readings, mac_speed_limit, nvidia_readings, thermal_zone_readings,
                                          windows_zone_readings)
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

HOT_MARGIN_C = 5.0                    # "hot" when within this margin of the chip's max / critical limit
DEFAULT_HOT_C = 85.0                  # limit when the chip declares none
_NUMBER = {"type": ["number", "null"]}
# The structured result (MCP structuredContent, AR-8): every reading as a record; the text is what the model reads
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "sensors": {"type": "array", "description": "Temperature sensors (every core listed)", "items": {
            "type": "object",
            "properties": {"kind": {"type": "string", "description": "CPU, GPU, Disk, Other"},
                           "chip": {"type": "string"}, "label": {"type": "string"},
                           "celsius": {"type": "number"}, "limit": _NUMBER, "hot": {"type": "boolean"}},
            "required": ["kind", "chip", "label", "celsius", "hot"]}},
        "gpus": {"type": "array", "description": "NVIDIA GPUs (nvidia-smi)", "items": {
            "type": "object",
            "properties": {"index": {"type": "string"}, "name": {"type": "string"}, "celsius": _NUMBER,
                           "load_percent": _NUMBER, "memory_used_mib": _NUMBER, "memory_total_mib": _NUMBER,
                           "power_w": _NUMBER, "fan_percent": _NUMBER, "hot": {"type": "boolean"}},
            "required": ["index", "name", "hot"]}},
        "notes": {"type": "array", "items": {"type": "string"},
                  "description": "What could not be read and why (macOS: the thermal state)"},
        "hot": {"type": "boolean", "description": "Some sensor or GPU is hot"},
    },
    "required": ["sensors", "gpus", "notes", "hot"],
}


def _hot(value: float, limit: float | None) -> bool:
    return value >= (limit - HOT_MARGIN_C if limit else DEFAULT_HOT_C)


def chip_records(entries: list[dict]) -> list[dict]:
    """The chips' sensors as structured records (one per sensor, cores included)."""
    return [{"kind": str(entry["kind"]), "chip": str(entry["chip"]), "label": str(label), "celsius": float(value),
             "limit": float(limit) if limit else None, "hot": _hot(value, limit)}
            for entry in entries for label, value, limit in entry["sensors"]]


def describe_chip(entry: dict) -> str:
    """One line per chip; many cores are summarised (package / hottest / average) instead of listed."""
    sensors = entry["sensors"]
    cores = [item for item in sensors if re.match(r"(core|tccd|tdie)\s*\d*", item[0], re.I)]
    shown = [item for item in sensors if item not in cores] if len(cores) > 3 else sensors
    parts = [f"{label} {value:.0f} °C{' (HOT)' if _hot(value, limit) else ''}" for label, value, limit in shown]
    if len(cores) > 3:
        hottest = max(cores, key=lambda item: item[1])
        average = sum(item[1] for item in cores) / len(cores)
        parts.append(f"{len(cores)} cores: hottest {hottest[0]} {hottest[1]:.0f} °C"
                     f"{' (HOT)' if _hot(hottest[1], hottest[2]) else ''}, average {average:.0f} °C")
    limits = [limit for _, _, limit in sensors if limit]
    limit_note = f" [limit {min(limits):.0f} °C]" if limits else ""
    return f"{entry['kind']} ({entry['chip']}): " + ", ".join(parts) + limit_note


async def nvidia_lines(records: list[dict] | None = None) -> list[str]:
    """Temperature and load of each NVIDIA GPU, [] without nvidia-smi or a working driver (+ records, if given)."""
    if not shutil.which("nvidia-smi"):
        return []
    readings = await nvidia_readings()
    if readings is None:
        return ["GPU (NVIDIA): nvidia-smi is installed but does not answer (driver not loaded?)"]
    lines = []
    for gpu in readings:
        temp, load, used, total, power, fan = (gpu[key] for key in ("temp", "load", "memory_used", "memory_total",
                                                                    "power", "fan"))
        parts = [f"{temp:.0f} °C{' (HOT)' if temp >= DEFAULT_HOT_C else ''}" if temp is not None
                 else "temperature n/a"]
        if load is not None:
            parts.append(f"load {load:.0f}%")
        if used is not None and total is not None:
            parts.append(f"memory {used:.0f}/{total:.0f} MiB")
        if power is not None:
            parts.append(f"power {power:.0f} W")
        if fan is not None:
            parts.append(f"fan {fan:.0f}%")
        name = gpu["name"]
        label = name if name.upper().startswith("NVIDIA") else f"NVIDIA {name}"
        lines.append(f"GPU {gpu['index']} ({label}): " + ", ".join(parts))
        if records is not None:
            records.append({"index": str(gpu["index"]), "name": label, "celsius": temp, "load_percent": load,
                            "memory_used_mib": used, "memory_total_mib": total, "power_w": power,
                            "fan_percent": fan, "hot": temp is not None and temp >= DEFAULT_HOT_C})
    return lines


async def windows_lines(records: list[dict] | None = None) -> list[str]:
    entries = await windows_zone_readings()
    if records is not None:
        records += chip_records(entries)
    lines = [f"Other ({name}): {value:.0f} °C" for entry in entries for name, value, _ in entry["sensors"]]
    if not lines:
        lines.append("CPU: Windows exposes no temperature without administrator rights; the free LibreHardwareMonitor "
                     "can read it (ask the user before installing anything)")
    return lines


async def mac_lines() -> list[str]:
    limit = await mac_speed_limit()
    note = ("macOS gives no temperature without administrator rights (sudo powermetrics); "
            "ask the user before installing a sensor program")
    if limit is None:
        return [note]
    state = "not throttled" if limit >= 100 else f"THROTTLED to {limit}% (too hot)"
    return [f"CPU: thermal state {state}", note]


class HardwareSensorsTool(Tool):
    name = "hardware_sensors"
    group = "computer"
    read_only = True
    description = (
        "Reads the COMPUTER's temperatures (CPU, GPU, disks) and NVIDIA GPU load, marking HOT sensors (macOS: "
        "throttling only). Not the weather."
    )
    input_schema = {"type": "object", "properties": {}}
    harness_arguments: dict = {}                 # nothing to choose (engine/agents/loop/harness_announced.py)
    output_schema = OUTPUT_SCHEMA
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        found: list[dict] = []
        gpus: list[dict] = []
        if sys.platform.startswith("linux"):
            chips = sorted(hwmon_readings() or thermal_zone_readings(),
                           key=lambda item: ("CPU", "GPU", "Disk", "Other").index(item["kind"]))
            lines = [describe_chip(entry) for entry in chips]
            found = chip_records(chips)
            notes: list[str] = []
        elif sys.platform == "darwin":
            lines = notes = await mac_lines()
        elif sys.platform.startswith("win"):
            lines = await windows_lines(found)
            notes = [] if found else list(lines)
        else:
            lines, notes = [], []
        shown = len(lines)
        lines = lines + await nvidia_lines(gpus)
        if not gpus:
            notes = notes + lines[shown:]                # nvidia-smi installed but not answering
        if not lines:
            return ToolResult.failure("no temperature sensor readable on this computer")
        if any("(HOT)" in line for line in lines):
            lines.append("HOT = within 5 °C of the chip's limit (or above 85 °C): the computer may slow itself down.")
        hot = any(item["hot"] for item in found + gpus)
        return ToolResult("\n".join(lines), structured={"sensors": found, "gpus": gpus, "notes": list(notes),
                                                         "hot": hot})
